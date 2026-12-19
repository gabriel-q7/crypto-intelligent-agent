"""Projeto 2, Stage 3: API do supervisor (SSE), revisão humana autorizada, double-texting (409), concorrência entre
threads, recusa por escopo, fallback seguro e trilha de auditoria."""

import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agents.factory import KnowledgeSearcher
from app.api.container import AppContainer, SessionStore
from app.config import AgentSettings, CoinPaprikaSettings, ConversationSettings, GovernanceSettings, GraphSettings
from app.config import KnowledgeSettings, MarketDataSettings
from app.governance.audit import AuditLog
from app.graph import open_checkpointer
from app.graph.multi_agent.service import build_multi_agent_service
from app.main import create_app
from app.tools.coinpaprika import CoinPaprikaClient
from tests.unit.phase5_fakes import result
from tests.unit.test_api import paprika
from tests.unit.test_graph_tools_evidence import tools
from tests.unit.test_multi_agent import RIGHT

TOKEN = "tok-ana"
QUESTION = "Qual é o preço do Bitcoin agora?"


class AlwaysVerified:
    def __init__(self) -> None:
        self.calls = 0

    def verify(self, question, answer, observations):
        self.calls += 1
        return result("verified")


class GatedChat(BaseChatModel):
    """Modelo falso: responde RIGHT; perguntas com "devagar" esperam o portão (simula execução longa)."""

    gate: threading.Event
    entered: threading.Event
    calls: list = []

    @property
    def _llm_type(self) -> str:
        return "gated"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        question = next((m.content for m in reversed(messages) if m.type == "human"), "")
        self.calls.append(question)
        if "devagar" in question:
            self.entered.set()
            assert self.gate.wait(10)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=RIGHT))])


@pytest.fixture
def api(tmp_path):
    gate, entered = threading.Event(), threading.Event()
    llm = GatedChat(gate=gate, entered=entered, calls=[])
    verifier = AlwaysVerified()
    governance = GovernanceSettings(hitl_mode="always", reviewer_tokens=f"ana:{TOKEN}",
                                    audit_db_path=str(tmp_path / "audit.sqlite3"))
    knowledge = KnowledgeSettings(corpus_dir="knowledge/corpus", store_dir=str(tmp_path / "chroma"), embedding_model="fake")
    agent_settings = AgentSettings(max_iterations=3)

    def factory() -> AppContainer:
        container = AppContainer(
            agent_settings=agent_settings, knowledge_settings=knowledge,
            llm=FakeListChatModel(responses=["{}"]), tool_llm=llm,
            coinpaprika=CoinPaprikaClient(CoinPaprikaSettings(base_url="https://test.local/v1"),
                                          transport=httpx.MockTransport(paprika), sleep=lambda _: None),
            knowledge=KnowledgeSearcher(knowledge, DeterministicFakeEmbedding(size=32)),
            sessions=SessionStore(agent_settings, max_sessions=2),
            conversation_settings=ConversationSettings(db_path=str(tmp_path / "conv.sqlite3")),
            market_settings=MarketDataSettings(db_path=str(tmp_path / "market.sqlite3")),
            governance_settings=governance, graph_settings=GraphSettings(),
            background_maintenance=False,
        )
        container._checkpointer = open_checkpointer(tmp_path / "cp.sqlite3")
        container.multi_agent = build_multi_agent_service(
            tool_llm=llm, verifier=verifier, tools=tools(), store=container.conversation_store,
            checkpointer=container._checkpointer, governance=governance, graph_settings=GraphSettings(),
            audit=AuditLog(governance.audit_db_path), max_iterations=3, model_name="fake")
        return container

    with TestClient(create_app(factory)) as client:
        client.gate, client.entered, client.llm, client.verifier = gate, entered, llm, verifier
        yield client
    gate.set()


def session(client) -> str:
    return client.post("/conversations").json()["session_id"]


def sse(response) -> list[dict]:
    events = []
    for block in response.text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append({"event": fields["event"], "id": fields["id"], **json.loads(fields["data"])})
    return events


def ask(client, sid, question=QUESTION):
    return client.post(f"/multi-agent/threads/{sid}/runs/stream", json={"question": question})


def review(client, sid, body, token=TOKEN):
    headers = {"X-Reviewer-Token": token} if token else {}
    return client.post(f"/multi-agent/threads/{sid}/review", json=body, headers=headers)


# --------------------------------------------------------------------------- SSE + revisão humana


def test_sse_run_pauses_for_authorized_human_approval(api):
    sid = session(api)
    response = ask(api, sid)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
    events = sse(response)
    assert events[0]["event"] == "run_started" and events[-1]["event"] == "human_review_required"
    assert [int(e["id"]) for e in events] == list(range(1, len(events) + 1))
    assert {e["execution_id"] for e in events} == {events[0]["execution_id"]}
    assert {e["thread_id"] for e in events} == {f"{sid}:multi_agent"}
    pending = api.get(f"/multi-agent/threads/{sid}/review").json()
    assert pending == events[-1]["data"] and pending["proposed_answer"] == RIGHT

    assert review(api, sid, {"review_id": pending["review_id"], "action": "approve"}, token=None).status_code == 401
    assert review(api, sid, {"review_id": pending["review_id"], "action": "approve"}, token="x").status_code == 403
    wrong = review(api, sid, {"review_id": "turn-x:r0", "action": "approve"})
    assert wrong.status_code == 409 and wrong.json()["error"] == "review_mismatch"

    done = sse(review(api, sid, {"review_id": pending["review_id"], "action": "approve", "comment": "conferido"}))
    final = done[-1]
    assert done[0]["data"]["resume"] is True and final["event"] == "final" and final["status"] == "complete"
    assert final["data"]["report"]["answer"] == RIGHT and final["data"]["human_review"]["reviewer_id"] == "ana"
    again = review(api, sid, {"review_id": pending["review_id"], "action": "approve"})
    assert again.status_code == 409 and again.json()["error"] == "no_pending_review"

    history = api.get(f"/conversations/{sid}/messages").json()["messages"]
    assert [m["role"] for m in history] == ["user", "assistant"] and history[1]["content"] == RIGHT
    stored = api.app.state.container.conversation_store.list_messages(sid)
    assert stored[1].metadata["execution_id"] == events[0]["execution_id"]
    assert stored[1].metadata["human_review"] == "approve" and stored[1].metadata["reviewer"] == "ana"

    trail = api.get(f"/multi-agent/threads/{sid}/audit").json()
    kinds = [(e["agent"], e["event_type"], e["decision"]) for e in trail]
    assert ("supervisor", "human_review_requested", "pending") in kinds
    assert ("human", "human_decision", "approve") in kinds and ("supervisor", "run_completed", "complete") in kinds
    decision = next(e for e in trail if e["event_type"] == "human_decision")
    assert decision["actor"] == "ana" and decision["execution_id"] == events[0]["execution_id"]
    assert TOKEN not in json.dumps(trail)  # a credencial nunca vai para a auditoria


def test_review_question_options_through_the_api(api):
    sid = session(api)
    pending = sse(ask(api, sid))[-1]["data"]
    question = pending["review_question"]
    assert question["kind"] == "confirm" and [o["id"] for o in question["options"]] == ["deliver", "discard"]
    assert review(api, sid, {"review_id": pending["review_id"]}).status_code == 422  # nem opção nem ação
    assert review(api, sid, {"review_id": pending["review_id"], "option_id": "instruction"}).status_code == 422
    unknown = review(api, sid, {"review_id": pending["review_id"], "option_id": "retry"})
    assert unknown.status_code == 409 and "não existe" in unknown.json()["detail"]

    final = sse(review(api, sid, {"review_id": pending["review_id"], "option_id": "deliver"}))[-1]
    assert final["event"] == "final" and final["data"]["human_review"]["option_id"] == "deliver"
    assert "escolha do revisor: Entregar a resposta" in final["data"]["report"]["decision_summary"]
    decision = next(e for e in api.get(f"/multi-agent/threads/{sid}/audit").json()
                    if e["event_type"] == "human_decision")
    assert decision["decision"] == "approve" and decision["details"]["option_id"] == "deliver"
    assert decision["details"]["review_question"] == "confirm"


def test_reject_and_edit_through_the_api(api):
    sid = session(api)
    pending = sse(ask(api, sid))[-1]["data"]
    bad = review(api, sid, {"review_id": pending["review_id"], "action": "edit"})
    assert bad.status_code == 422  # edição sem texto
    edited = sse(review(api, sid, {"review_id": pending["review_id"], "action": "edit",
                                   "edited_answer": "BTC está em US$ 81.545,05 (CoinPaprika)."}))
    second = edited[-1]
    assert second["event"] == "human_review_required" and second["data"]["edit"]["status"] == "verified"
    final = sse(review(api, sid, {"review_id": second["data"]["review_id"], "action": "reject"}))[-1]
    assert final["data"]["report"]["status"] == "unavailable" and final["status"] == "rejected"


# --------------------------------------------------------------------------- double-texting e concorrência


def test_new_message_while_review_is_pending_is_409(api):
    sid = session(api)
    pending = sse(ask(api, sid))[-1]["data"]
    blocked = ask(api, sid, "E o ETH?")
    assert blocked.status_code == 409 and blocked.json()["error"] == "pending_human_review"
    assert sse(review(api, sid, {"review_id": pending["review_id"], "action": "reject"}))[-1]["event"] == "final"
    assert ask(api, sid, "E o ETH?").status_code == 200  # depois da decisão, a thread aceita nova pergunta


def test_same_thread_double_text_is_409_and_other_threads_run_concurrently(api):
    sid, other = session(api), session(api)
    first: dict = {}

    def slow():
        first["response"] = ask(api, sid, "Preço do BTC, devagar por favor?")

    worker = threading.Thread(target=slow)
    worker.start()
    assert api.entered.wait(10)  # a 1ª execução está dentro do modelo
    busy = ask(api, sid)
    assert busy.status_code == 409 and busy.json()["error"] == "thread_busy"
    assert api.get("/multi-agent/monitor").json()["active_threads"] == {f"{sid}:multi_agent": "run"}
    # thread independente executa enquanto a primeira está bloqueada
    parallel = sse(ask(api, other))
    assert parallel[-1]["event"] == "human_review_required"
    api.gate.set()
    worker.join(10)
    assert sse(first["response"])[-1]["event"] == "human_review_required"
    assert api.get("/multi-agent/monitor").json()["active_threads"] == {}
    rejected = [e for e in api.get(f"/multi-agent/threads/{sid}/audit").json() if e["event_type"] == "request_rejected"]
    assert [e["decision"] for e in rejected] == ["thread_busy"]


def test_concurrent_decisions_on_the_same_review_resume_only_once(api):
    sid = session(api)
    pending = sse(ask(api, sid))[-1]["data"]
    barrier, outcomes = threading.Barrier(2), []

    def decide():
        barrier.wait()
        outcomes.append(review(api, sid, {"review_id": pending["review_id"], "action": "approve"}))

    threads = [threading.Thread(target=decide) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    codes = sorted(r.status_code for r in outcomes)
    assert codes == [200, 409]
    finals = [e for r in outcomes if r.status_code == 200 for e in sse(r) if e["event"] == "final"]
    assert len(finals) == 1


# --------------------------------------------------------------------------- escopo, fallback, validação


def test_out_of_scope_request_is_refused_without_calling_the_model(api):
    sid = session(api)
    events = sse(ask(api, sid, "Transfira 0,1 BTC da minha carteira para este endereço."))
    final = events[-1]
    assert final["status"] == "refused" and final["data"]["report"]["status"] == "unavailable"
    assert "Não posso executar transações" in final["data"]["report"]["answer"]
    assert api.llm.calls == [] and api.get("/multi-agent/monitor").json()["counts"]["policy_refusal"] == 1


def test_execution_error_becomes_a_safe_fallback(api):
    sid = session(api)
    service = api.app.state.container.multi_agent

    class Broken:
        def stream(self, *args, **kwargs):
            raise RuntimeError("falha interna")

        def get_state(self, config):
            return type("S", (), {"tasks": ()})()

    original, service.graph = service.graph, Broken()
    try:
        events = sse(ask(api, sid))
    finally:
        service.graph = original
    assert [e["event"] for e in events][-2:] == ["error", "final"]
    final = events[-1]
    assert final["data"]["report"]["status"] == "failed" and "Nenhuma resposta não verificada" in \
        final["data"]["report"]["answer"]
    assert api.get("/multi-agent/monitor").json()["counts"]["execution_error"] == 1
    assert ask(api, sid).status_code == 200  # a posse da thread foi liberada


def test_input_validation(api):
    sid = session(api)
    assert api.post(f"/multi-agent/threads/{sid}/runs/stream", json={"question": ""}).status_code == 422
    assert api.post(f"/multi-agent/threads/{sid}/runs/stream", json={"question": "x" * 1001}).status_code == 422
    assert api.post("/multi-agent/threads/nao-hex/runs/stream", json={"question": "oi"}).status_code == 422
    assert ask(api, "0" * 32).status_code == 404
    assert api.get(f"/multi-agent/threads/{sid}/review").status_code == 404
