"""Stage 4: cliente da interface para o LangGraph Agent Server (ui/agent_server.py) contra um servidor simulado."""

import json
import sys

import httpx
import pytest

from app.config import PROJECT_ROOT

sys.path.insert(0, str(PROJECT_ROOT / "ui"))
import agent_server as ui  # noqa: E402
from backend import Backend, BackendError  # noqa: E402

SID = "01a2811c-e358-77e3-bf5a-2b2ce0dd35d8"
PENDING = {"review_id": "turn-1:r0", "allowed_actions": ["approve", "reject"], "proposed_answer": "proposta"}
VALUES = {
    "messages": [{"type": "human", "content": "Preço do BTC?"}, {"type": "ai", "content": "US$ 43.968"}],
    "final_response": "US$ 43.968", "protocol": [{"message": "route"}],
    "execution_metadata": {"status": "complete", "route": "delegate", "escalation": ["risco"],
                           "human_review": {"required": True, "action": "approve", "reviewer_id": "revisor"}},
    "verification": {"supported": [{"text": "BTC a 43.968"}], "contradicted": [{"text": "subiu 90%"}]},
    "research": {"evidence": [{"ok": True, "tool": "get_market_data", "source": {"provider": "CoinPaprika"}},
                              {"ok": False, "tool": "get_market_data"}]},
}


class Server:
    def __init__(self, pending=None, stream=None, run_status=200):
        self.pending, self.run_status, self.requests, self.title = pending, run_status, [], None
        self.stream = stream or (b'event: metadata\ndata: {"run_id":"r"}\n\n: heartbeat\n\n'
                                 b'event: custom\nid: 5\ndata: {"type":"progress","agent":"research","data":{}}\n\n'
                                 b'event: end\ndata: null\n\n')

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, body = request.url.path, json.loads(request.content or b"null")
        self.requests.append((request.method, path, body, request.headers.get("authorization")))
        thread = {"thread_id": SID, "created_at": "2026-12-16T23:08:03+00:00", "updated_at": "2026-12-16T23:09:03+00:00",
                  "metadata": {"owner": "user:cliente", "title": self.title}}
        if request.headers.get("authorization") not in ("Bearer user", "Bearer rev"):
            return httpx.Response(401, json={"detail": "token não autorizado"})
        if path == "/assistants/search":
            return httpx.Response(200, json=[{"name": n, "assistant_id": f"id-{n}", "config": {"configurable": {"routing": r}}}
                                             for n, r in (("supervisor-on-risk", "auto"), ("single-agent", "direct"),
                                                          ("pausado", "delegate"))])
        if path == "/threads/search":
            return httpx.Response(200, json=[thread])
        if path == "/threads":
            return httpx.Response(200, json=thread)
        if path == f"/threads/{SID}":
            if request.method == "PATCH":
                self.title = body["metadata"]["title"]
            return httpx.Response(200, json=thread)
        if path == f"/threads/{SID}/state":
            tasks = [{"interrupts": [{"value": self.pending}]}] if self.pending else []
            return httpx.Response(200, json={"values": VALUES, "tasks": tasks,
                                             "metadata": {"assistant_id": "id-pausado"}})
        if path == f"/threads/{SID}/runs/stream":
            if self.run_status != 200:
                return httpx.Response(self.run_status, json={"detail": "x"})
            if "command" in body:
                self.pending = None
            return httpx.Response(200, content=self.stream)
        return httpx.Response(422, json={"detail": "Invalid thread ID: must be a UUID"})

    def runs(self):
        return [r for r in self.requests if r[1].endswith("/runs/stream")]


def client(server, **kwargs):
    options = {"user_token": "user", "reviewer_token": "rev", "assistant": "supervisor-on-risk"} | kwargs
    return ui.AgentServerBackend("http://agent.test", transport=httpx.MockTransport(server), **options)


def test_question_streams_public_events_and_ends_with_the_report():
    server = Server()
    events = list(client(server).stream_multi_agent(SID, "Preço do BTC?"))
    assert [e["event"] for e in events] == ["progress", "final"] and events[0]["id"] == "5"
    report = events[1]["data"]["report"]
    assert report["answer"] == "US$ 43.968" and report["key_points"] == ["BTC a 43.968"]
    assert report["uncertainties"] == ["contradita pela evidência: subiu 90%", "escalonamento: risco"]
    assert [s["provider"] for s in report["data_sources"]] == ["CoinPaprika"]
    assert "revisão humana: approve por revisor" in report["decision_summary"]
    ((_, _, body, auth),) = server.runs()
    assert body["assistant_id"] == "id-supervisor-on-risk" and body["multitask_strategy"] == "reject"
    assert body["stream_mode"] == ["custom"] and auth == "Bearer user"
    assert server.title == "Preço do BTC?"


def test_rejected_turn_carries_no_analysis_in_the_report():
    values = {**VALUES, "final_response": "rejeitada",
              "execution_metadata": {**VALUES["execution_metadata"], "status": "rejected"}}
    report = ui.final_event(values, 1.0)["data"]["report"]
    assert report["status"] == "unavailable" and report["key_points"] == []
    assert report["uncertainties"] == ["escalonamento: risco"]  # motivo fica; afirmações não
    assert [s["provider"] for s in report["data_sources"]] == ["CoinPaprika"]  # proveniência fica


def test_single_agent_mode_uses_its_assistant_and_keeps_the_title():
    server = Server()
    server.title = "Título existente"
    list(client(server).stream_single_agent(SID, "E o ETH?"))
    assert server.runs()[0][2]["assistant_id"] == "id-single-agent" and server.title == "Título existente"


def test_each_run_sends_the_assistant_config_so_the_thread_does_not_keep_the_first_one():
    server = Server()
    c = client(server)
    list(c.stream_single_agent(SID, "a"))
    list(c.stream_multi_agent(SID, "b"))
    assert [r[2]["config"]["configurable"]["routing"] for r in server.runs()] == ["direct", "auto"]


def test_pending_review_blocks_new_questions():
    server = Server(pending=PENDING)
    ui_client = client(server)
    assert ui_client.pending_review(SID) == PENDING
    with pytest.raises(BackendError, match="revisão humana pendente") as exc:
        list(ui_client.stream_multi_agent(SID, "outra"))
    assert exc.value.status == 409 and not server.runs()


def test_pause_is_reported_as_human_review():
    server = Server()
    events = client(server).stream_multi_agent(SID, "Preço?")
    assert next(events)["event"] == "progress"
    server.pending = PENDING
    (last,) = events
    assert last["event"] == "human_review_required" and last["data"] == PENDING


def test_review_resumes_the_paused_assistant_with_the_reviewer_token():
    server = Server(pending=PENDING)
    assert list(client(server).submit_review(SID, "turn-1:r0", "approve"))[-1]["event"] == "final"
    ((_, _, body, auth),) = server.runs()
    assert auth == "Bearer rev" and body["assistant_id"] == "id-pausado"
    assert body["config"] == {"configurable": {"routing": "delegate"}}
    assert body["command"]["resume"]["action"] == "approve"
    assert all(r[3] == "Bearer user" for r in server.requests if r not in server.runs())


QUESTION_PENDING = {**PENDING, "allowed_actions": ["approve", "reject", "retry"], "review_question": {
    "kind": "stale", "title": "Os dados usados podem estar desatualizados. Usar assim?", "details": [], "also": [],
    "allow_instruction": True,
    "options": [{"id": "retry", "action": "retry", "label": "Buscar dados atualizados", "recommended": True},
                {"id": "deliver", "action": "approve", "label": "Entregar", "recommended": False}]}}


def test_review_by_option_sends_the_option_and_the_instruction():
    server = Server(pending=QUESTION_PENDING)
    list(client(server).submit_review(SID, "turn-1:r0", option_id="instruction", instruction="use o banco local"))
    ((_, _, body, _),) = server.runs()
    resume = body["command"]["resume"]
    assert resume["option_id"] == "instruction" and resume["instruction"] == "use o banco local"
    assert resume["action"] is None and resume["edited_answer"] is None


@pytest.mark.parametrize("pending, option_id", [(QUESTION_PENDING, "discard"), (PENDING, "retry"),
                                                ({**QUESTION_PENDING, "allowed_actions": ["approve"]}, "retry")])
def test_options_that_do_not_exist_or_are_not_allowed_never_reach_the_run(pending, option_id):
    server = Server(pending=pending)
    with pytest.raises(BackendError, match="A revisão mudou"):
        list(client(server).submit_review(SID, "turn-1:r0", option_id=option_id))
    assert not server.runs()


def test_old_pauses_without_a_question_get_a_generic_one():
    from backend import review_question

    question = review_question(PENDING)
    assert [o["id"] for o in question["options"]] == ["deliver", "discard"]
    assert question["allow_instruction"] is False
    assert review_question(QUESTION_PENDING)["kind"] == "stale"


@pytest.mark.parametrize("pending, review_id, action, kwargs, message", [
    (None, "turn-1:r0", "approve", {}, "Não há revisão pendente"),
    (PENDING, "turn-0:r0", "approve", {}, "A revisão mudou"),
    (PENDING, "turn-1:r0", "edit", {}, "A revisão mudou"),
    (PENDING, "turn-1:r0", "approve", {"reviewer_token": ""}, "REVIEWER_TOKEN"),
])
def test_invalid_reviews_never_reach_the_run(pending, review_id, action, kwargs, message):
    server = Server(pending=pending)
    with pytest.raises(BackendError, match=message):
        list(client(server, **kwargs).submit_review(SID, review_id, action))
    assert not server.runs()


def test_errors_are_clear():
    with pytest.raises(BackendError, match="PLATFORM_USER_TOKEN"):
        client(Server(), user_token="").list_conversations()
    with pytest.raises(BackendError, match="execução em andamento"):
        list(client(Server(run_status=409)).stream_multi_agent(SID, "x"))
    with pytest.raises(BackendError, match="REVIEWER_TOKEN"):
        list(client(Server(pending=PENDING, run_status=403)).submit_review(SID, "turn-1:r0", "approve"))
    with pytest.raises(BackendError, match="Conversa não encontrada"):
        client(Server()).get_conversation("sqlite")
    with pytest.raises(BackendError, match="platform-setup"):
        client(Server(), assistant="inexistente").health_label()
    failed = Server(stream=b'event: error\ndata: {"error":"X","message":"modelo fora"}\n\n')
    with pytest.raises(BackendError, match="modelo fora"):
        list(client(failed).stream_multi_agent(SID, "x"))


def test_conversations_and_history():
    c = client(Server())
    (info,) = c.list_conversations()
    assert info["session_id"] == SID == c.create_conversation()["session_id"] and info["message_count"] is None
    assert c.history(SID) == [{"role": "user", "content": "Preço do BTC?"},
                              {"role": "assistant", "content": "US$ 43.968"}]


def test_backend_kind_selects_the_client(monkeypatch):
    monkeypatch.delenv("BACKEND_KIND", raising=False)
    assert isinstance(ui.make_backend(), Backend)
    assert isinstance(ui.make_backend("platform"), ui.AgentServerBackend)
    with pytest.raises(ValueError, match="BACKEND_KIND"):
        ui.make_backend("outro")
