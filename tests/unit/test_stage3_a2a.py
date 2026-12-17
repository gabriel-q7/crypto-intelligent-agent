"""Projeto 2, Stage 3: interoperabilidade A2A entre Supervisor e Research Agent (SDK oficial a2a-sdk 1.4).

O servidor A2A real (``create_app``) roda em processo, atrás de ``httpx.ASGITransport``: o cliente do supervisor
faz as mesmas chamadas HTTP (Agent Card, JSON-RPC ``SendMessage``/``GetTask``/``CancelTask``) que faz contra o
serviço ``research-agent`` do Compose. A troca real entre processos está em docs/evidence/langgraph/.
"""

import asyncio
import json
import time

import httpx
import pytest
from a2a.client import ClientConfig, ClientFactory
from a2a.client import A2ACardResolver
from a2a.types.a2a_pb2 import Message, Part, Role, SendMessageConfiguration, SendMessageRequest
from fastapi.testclient import TestClient

from app.a2a.client import A2AResearchRunner
from app.a2a.messages import (
    RESULT_SCHEMA,
    TASK_SCHEMA,
    InvalidA2AMessage,
    ResearchResultEnvelope,
    ResearchTaskEnvelope,
    decode_result,
    encode,
)
from app.a2a.server import create_app
from app.config import GovernanceSettings
from app.governance.audit import AuditLog
from app.graph import open_checkpointer, thread_id_for
from app.graph.checkpointer import close_checkpointer
from app.graph.multi_agent import build_supervisor_graph, multi_agent_config, run_multi_agent
from app.graph.multi_agent.contracts import ResearchResult, ResearchTask, ToolUse
from app.graph.multi_agent.delegation import DelegationContext, ResearchDelegationError
from app.graph.multi_agent.research import build_research_graph, run_research
from tests.unit.phase5_fakes import OBS_BTC, ScriptedVerifier, scripted, tool_call
from tests.unit.test_graph_tools_evidence import tools
from tests.unit.test_multi_agent import NOW, RIGHT, verified

URL = "http://research.test"
SECRET = "segredo-a2a-de-teste"
AUTH = {"Authorization": f"Bearer {SECRET}"}
FAST = GovernanceSettings(a2a_auth_token=SECRET, a2a_poll_interval_s=0.01, a2a_task_timeout_s=5)
TASK = ResearchTask(query="Qual é o preço do BTC?", objective="o", assets=["BTC"], expected_sources=["api"])


def ok_result(task: ResearchTask) -> ResearchResult:
    return ResearchResult(attempt=task.attempt, summary=RIGHT, evidence=[OBS_BTC],
                          tools_used=[ToolUse(tool="get_market_data", category="api", ok=True)])


def server(tmp_path, runner, settings=FAST):
    audit = AuditLog(tmp_path / "audit.sqlite3")
    return create_app(runner=runner, settings=settings, audit=audit, public_url=URL + "/"), audit


def client_for(app, settings=FAST) -> A2AResearchRunner:
    return A2AResearchRunner(URL, settings, http_client_factory=lambda: httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=URL))


def delegate(runner: A2AResearchRunner, task=TASK, thread="sess:multi_agent"):
    statuses: list[dict] = []
    ctx = DelegationContext(thread_id=thread, execution_id="exec-1", on_status=statuses.append)
    return runner(task, ctx), ctx, statuses


# --------------------------------------------------------------------------- Agent Card


def test_agent_card_describes_identity_capabilities_and_skill(tmp_path):
    app, _ = server(tmp_path, lambda task, on_step: ok_result(task))
    card = TestClient(app).get("/.well-known/agent-card.json").json()
    assert card["name"] == "Crypto Research Agent" and card["version"] == "1.0.0"
    assert card["supportedInterfaces"][0] == {"url": URL + "/", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
    assert card["capabilities"] == {"streaming": True, "pushNotifications": False}
    (skill,) = card["skills"]
    assert skill["id"] == "crypto-market-research" and "read-only" in skill["tags"]
    assert skill["inputModes"] == skill["outputModes"] == ["application/json"]
    assert "Não acessa carteiras" in card["description"]
    assert TestClient(app).get("/health").json()["skills"] == ["crypto-market-research"]


# --------------------------------------------------------------------------- troca de tarefas


def test_task_is_submitted_executed_asynchronously_and_returns_a_structured_artifact(tmp_path):
    def runner(task, on_step):
        on_step("researcher")
        time.sleep(0.05)  # a resposta do send_message chega antes do fim (return_immediately)
        on_step("tools")
        time.sleep(0.05)  # polling só vê o estado mais recente: cada passo precisa durar mais que um intervalo
        return ok_result(task)

    app, audit = server(tmp_path, runner)
    result, ctx, statuses = delegate(client_for(app))
    assert result == ok_result(TASK)
    states = [s["state"] for s in statuses]
    assert states[0] == "submitted" and states[-1] == "completed" and "working" in states
    assert {s["message"] for s in statuses} >= {"modelo decidindo", "ferramentas executadas"}
    assert ctx.task_id and ctx.context_id == "sess:multi_agent" and ctx.transport == "a2a"
    events = audit.list(thread_id="sess:multi_agent")
    assert [e.event_type for e in events] == ["a2a_task_accepted", "a2a_task_completed"]
    assert {e.task_id for e in events} == {ctx.task_id} and events[0].details["skill"] == "crypto-market-research"


def test_invalid_task_payload_is_rejected_by_the_server(tmp_path):
    app, audit = server(tmp_path, lambda task, on_step: ok_result(task))

    async def send(parts):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=URL, headers=AUTH) as http:
            card = await A2ACardResolver(http, URL).get_agent_card()
            client = ClientFactory(ClientConfig(streaming=False, polling=False, httpx_client=http)).create(card)
            message = Message(role=Role.ROLE_USER, message_id="m1", context_id="t1", parts=parts)
            async for response in client.send_message(SendMessageRequest(message=message)):
                return response.task

    extra = json.dumps({"schema": TASK_SCHEMA, "execution_id": "e", "thread_id": "t1",
                        "task": {**TASK.model_dump(), "tool_override": "send_transaction"}})
    for parts in ([Part(text="oi")], [Part(text=extra, media_type="application/json")]):
        task = asyncio.run(send(parts))
        assert task.status.state == 7  # TASK_STATE_REJECTED
    assert [e.event_type for e in audit.list(context_id="t1")] == ["monitor:invalid_message", "a2a_task_rejected"] * 2
    assert app.state.executor.monitor.snapshot()["counts"]["invalid_message"] == 2


def test_failed_remote_task_raises_a_typed_delegation_error(tmp_path):
    def boom(task, on_step):
        raise RuntimeError("Ollama fora do ar")

    app, _ = server(tmp_path, boom)
    with pytest.raises(ResearchDelegationError) as err:
        delegate(client_for(app))
    assert err.value.kind == "failed" and "RuntimeError" in str(err.value) and err.value.task_id


def test_server_side_timeout_fails_the_task(tmp_path):
    def slow(task, on_step):
        time.sleep(0.5)
        return ok_result(task)

    app, _ = server(tmp_path, slow, GovernanceSettings(a2a_auth_token=SECRET, a2a_task_timeout_s=0.1))
    with pytest.raises(ResearchDelegationError) as err:
        delegate(client_for(app))
    assert err.value.kind == "failed" and "timeout" in str(err.value)


def test_client_side_timeout_cancels_the_task(tmp_path):
    def slow(task, on_step):
        time.sleep(0.6)
        return ok_result(task)

    app, _ = server(tmp_path, slow)
    with pytest.raises(ResearchDelegationError) as err:
        delegate(client_for(app, GovernanceSettings(a2a_auth_token=SECRET, a2a_poll_interval_s=0.01,
                                                    a2a_task_timeout_s=0.1)))
    assert err.value.kind == "timeout"


def test_capacity_limit_rejects_concurrent_tasks(tmp_path):
    def slow(task, on_step):
        time.sleep(0.3)
        return ok_result(task)

    settings = GovernanceSettings(a2a_auth_token=SECRET, a2a_poll_interval_s=0.01, a2a_max_concurrent_tasks=1)
    app, _ = server(tmp_path, slow, settings)
    runner = client_for(app, settings)

    async def both():
        ctx = [DelegationContext(thread_id=f"t{i}", execution_id=f"e{i}") for i in range(2)]
        return await asyncio.gather(*(runner._run(TASK, c) for c in ctx), return_exceptions=True)

    outcomes = asyncio.run(both())
    assert sum(isinstance(o, ResearchResult) for o in outcomes) == 1
    (error,) = [o for o in outcomes if isinstance(o, ResearchDelegationError)]
    assert error.kind == "rejected" and "capacidade" in str(error)


def test_unreachable_agent_is_a_typed_failure():
    runner = A2AResearchRunner("http://127.0.0.1:9", GovernanceSettings(a2a_auth_token=SECRET, a2a_task_timeout_s=1))
    with pytest.raises(ResearchDelegationError) as err:
        delegate(runner)
    assert err.value.kind == "unreachable"


def test_artifact_schema_is_validated(tmp_path):
    good = ResearchResultEnvelope(schema=RESULT_SCHEMA, execution_id="e", result=ok_result(TASK))
    assert decode_result([Part(text=encode(good), media_type="application/json")]) == good
    bad_tools = ok_result(TASK).model_copy(update={"tools_used": [ToolUse(tool="send_transaction", category="x",
                                                                          ok=True)]})
    with pytest.raises(ValueError):
        ResearchResultEnvelope(schema=RESULT_SCHEMA, execution_id="e", result=bad_tools)
    with pytest.raises(InvalidA2AMessage):
        decode_result([Part(text='{"schema": "outro"}', media_type="application/json")])
    with pytest.raises(InvalidA2AMessage):
        decode_result([])
    with pytest.raises(ValueError):  # limites do pedido
        ResearchTaskEnvelope(schema=TASK_SCHEMA, execution_id="e", thread_id="t",
                             task=TASK.model_copy(update={"conversation_context": "x" * 3000}))

    # o próprio agente devolvendo ferramenta fora da allowlist → tarefa falha, artefato não sai
    app, _ = server(tmp_path, lambda task, on_step: bad_tools)
    with pytest.raises(ResearchDelegationError) as err:
        delegate(client_for(app))
    assert err.value.kind == "failed" and "fora do esquema" in str(err.value)


def test_numbers_survive_the_a2a_round_trip(tmp_path):
    # JSON vai como texto: o rank 1 não vira 1.0 (a evidência que a verificação compara fica idêntica)
    app, _ = server(tmp_path, lambda task, on_step: ok_result(task))
    result, _, _ = delegate(client_for(app))
    assert result.evidence[0]["data"]["rank"] == 1 and isinstance(result.evidence[0]["data"]["rank"], int)


# --------------------------------------------------------------------------- supervisor ↔ research via A2A


def test_supervisor_delegates_to_the_research_agent_over_a2a(tmp_path):
    calls: list = []
    research_graph = build_research_graph(scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), RIGHT),
                                          tools(calls))

    def remote(task, on_step):  # o Research Agent remoto roda o subgrafo real do Stage 2
        return run_research(research_graph, task, 3, on_step=on_step)

    app, audit = server(tmp_path, remote)
    saver = open_checkpointer(tmp_path / "cp.sqlite3")
    try:
        graph = build_supervisor_graph(scripted(), tools(), verifier=ScriptedVerifier(verified()), routing="delegate",
                                       max_revisions=0, checkpointer=saver, verification_clock=lambda: NOW,
                                       research_runner=client_for(app), audit=audit)
        thread = thread_id_for("sessao-a2a", "multi_agent")
        run = run_multi_agent(graph, "Qual é o preço do BTC?", config=multi_agent_config(thread), session_id="sessao-a2a")
    finally:
        close_checkpointer(saver)
    assert run.answer == RIGHT and run.status == "complete" and calls == [("get_market_data", "BTC")]
    assert [e["message"] for e in run.protocol] == ["route", "research_task", "a2a_task_submitted", "a2a_artifact",
                                                    "research_result", "verification_task", "verification_report",
                                                    "final_response"]
    delegation = run.metadata["delegation"]
    assert delegation["transport"] == "a2a" and delegation["context_id"] == thread and delegation["task_id"]
    trail = audit.list(thread_id=thread)
    assert [(e.agent, e.event_type) for e in trail] == [("research", "a2a_task_accepted"),
                                                        ("research", "a2a_task_completed"),
                                                        ("supervisor", "research_delegated")]
    assert len({e.task_id for e in trail}) == 1


def test_long_revision_instructions_from_the_verifier_reach_the_agent(tmp_path):
    # Regressão (2026-12-05): na 2ª tentativa, uma instrução da verificação com mais de 300 caracteres derrubava a
    # execução inteira com ValidationError no envelope. O cliente ajusta a tarefa aos limites do protocolo.
    seen: list[ResearchTask] = []

    def runner(task, on_step):
        seen.append(task)
        return ok_result(task)

    app, _ = server(tmp_path, runner)
    revision = TASK.model_copy(update={"attempt": 2, "revision_instructions": ["corrija: " + "x" * 600,
                                                                               "y" * 5000],
                                       "previous_summary": "z" * 20000})
    result, _, _ = delegate(client_for(app), task=revision)
    assert result.attempt == 2
    (sent,) = seen
    assert sent.revision_instructions[0] == "corrija: " + "x" * 600  # cabe no limite: chega inteira
    assert len(sent.revision_instructions[1]) <= 1000 and len(sent.previous_summary) <= 8000


def test_unexpected_client_errors_become_typed_delegation_failures():
    def broken_http():
        raise RuntimeError("falha inesperada no cliente")

    with pytest.raises(ResearchDelegationError) as err:
        delegate(A2AResearchRunner(URL, FAST, http_client_factory=broken_http))
    assert err.value.kind == "error" and "RuntimeError" in str(err.value)


# --------------------------------------------------------------------------- autenticação (segredo compartilhado)


def test_server_refuses_to_start_without_a2a_token(tmp_path):
    with pytest.raises(RuntimeError, match="A2A_AUTH_TOKEN"):
        server(tmp_path, lambda task, on_step: ok_result(task), GovernanceSettings())


def test_jsonrpc_requires_the_shared_token_but_card_and_health_are_public(tmp_path):
    app, audit = server(tmp_path, lambda task, on_step: ok_result(task))
    http = TestClient(app)
    card = http.get("/.well-known/agent-card.json")
    assert card.status_code == 200 and "bearer" in card.json()["securitySchemes"]
    assert http.get("/health").status_code == 200
    body = {"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {"id": "qualquer"}}
    for headers in ({}, {"Authorization": "Bearer errado"}, {"Authorization": SECRET}):
        response = http.post("/", json=body, headers=headers)
        assert response.status_code == 401 and response.headers["www-authenticate"] == "Bearer"
    assert http.post("/", json=body, headers=AUTH).status_code != 401
    assert audit.list() == []  # pedido recusado não chega ao executor nem à auditoria


def test_client_with_wrong_token_gets_a_typed_failure(tmp_path):
    app, audit = server(tmp_path, lambda task, on_step: ok_result(task))
    wrong = GovernanceSettings(a2a_auth_token="outro-segredo", a2a_poll_interval_s=0.01, a2a_task_timeout_s=5)
    with pytest.raises(ResearchDelegationError) as err:
        delegate(client_for(app, wrong))
    assert err.value.kind == "unreachable" and "401" in str(err.value)
    assert audit.list() == []


def test_card_pointing_elsewhere_is_rejected_before_sending_the_token(tmp_path):
    # card falso/comprometido anunciando outro host: o cliente não envia a tarefa (nem o Authorization) para lá
    audit = AuditLog(tmp_path / "audit.sqlite3")
    app = create_app(runner=lambda task, on_step: ok_result(task), settings=FAST, audit=audit,
                     public_url="http://atacante.example/")
    with pytest.raises(ResearchDelegationError) as err:
        delegate(client_for(app))
    assert err.value.kind == "invalid_card" and "atacante.example" in str(err.value)
    assert audit.list() == []
