"""Projeto 2, Stage 3: cliente da interface (ui/backend.py) no modo multiagente: SSE, revisão e conflitos."""

import importlib.util
import json

import httpx
import pytest

from app.config import PROJECT_ROOT

spec = importlib.util.spec_from_file_location("ui_backend_stage3", PROJECT_ROOT / "ui" / "backend.py")
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)

SID = "b" * 32


def sse(*events: dict) -> bytes:
    return b"".join(f"event: {e['type']}\nid: {e['seq']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)


EVENTS = [{"seq": 1, "type": "run_started", "agent": "supervisor"},
          {"seq": 2, "type": "progress", "agent": "research", "status": "working", "data": {"task_id": "t1"}},
          {"seq": 3, "type": "human_review_required", "agent": "human", "data": {"review_id": "turn-1:r0"}}]


def handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == f"/multi-agent/threads/{SID}/runs/stream":
        question = json.loads(request.content)["question"]
        if question == "ocupada":
            return httpx.Response(409, json={"detail": "x", "error": "thread_busy"})
        if question == "pendente":
            return httpx.Response(409, json={"detail": "x", "error": "pending_human_review"})
        return httpx.Response(200, content=sse(*EVENTS), headers={"content-type": "text/event-stream"})
    if path == f"/multi-agent/threads/{SID}/review" and request.method == "GET":
        return httpx.Response(200, json={"review_id": "turn-1:r0"})
    if path == f"/multi-agent/threads/{SID}/review":
        if request.headers.get("x-reviewer-token") != "tok":
            return httpx.Response(403, json={"detail": "revisor não autorizado", "error": "reviewer_forbidden"})
        assert json.loads(request.content)["action"] == "approve"
        return httpx.Response(200, content=sse({"seq": 1, "type": "final", "agent": "supervisor",
                                                "data": {"report": {"answer": "ok"}}}))
    return httpx.Response(404, json={"detail": "nenhuma revisão pendente"})


@pytest.fixture
def client():
    return ui.Backend("http://api.test", transport=httpx.MockTransport(handler))


def test_stream_yields_events_in_order(client):
    events = list(client.stream_multi_agent(SID, "Preço do BTC?"))
    assert [e["event"] for e in events] == ["run_started", "progress", "human_review_required"]
    assert events[1]["data"]["task_id"] == "t1" and events[2]["id"] == "3"


def test_conflicts_become_clear_messages(client):
    with pytest.raises(ui.BackendError) as busy:
        list(client.stream_multi_agent(SID, "ocupada"))
    with pytest.raises(ui.BackendError) as pending:
        list(client.stream_multi_agent(SID, "pendente"))
    assert busy.value.status == 409 and "execução em andamento" in str(busy.value)
    assert "revisão humana pendente" in str(pending.value)


def test_review_flow_sends_the_token_only_on_decisions(client):
    assert client.pending_review(SID) == {"review_id": "turn-1:r0"}
    assert client.pending_review("c" * 32) is None
    with pytest.raises(ui.BackendError) as denied:
        list(client.submit_review(SID, "turn-1:r0", "approve", token="errado"))
    assert denied.value.status == 403 and "REVIEWER_TOKEN" in str(denied.value)
    (final,) = client.submit_review(SID, "turn-1:r0", "approve", token="tok")
    assert final["data"]["report"]["answer"] == "ok"


def test_parse_sse_handles_comments_and_multiline_data():
    lines = [": keep-alive", "event: progress", "data: {\"a\":", "data: 1}", "id: 7", "", "event: final",
             "data: {}"]
    assert list(ui.parse_sse(lines)) == [{"event": "progress", "id": "7", "a": 1}, {"event": "final", "id": None}]
