"""Projeto 2, Stage 4 (Etapa 22): convenções de rastreamento no LangSmith, tracing distribuído pelo A2A e feedback
da revisão humana. Tudo offline: nenhum dado sai para o LangSmith (cliente falso / tracing desligado pelo conftest).
"""

import uuid

import pytest
from a2a.types.a2a_pb2 import Message, Part, Role
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from langsmith.run_helpers import tracing_context
from langsmith.run_trees import RunTree

from app.a2a.server import trace_parent
from app.graph.multi_agent import human_review as human_review_module
from app.graph.multi_agent.service import MultiAgentService
from app.observability import tracing
from app.platform import graphs
from tests.unit.test_multi_agent import RIGHT
from tests.unit.test_stage4_platform import QUESTION, ask, parts, runtime_config  # noqa: F401 (fixture)

TRACE = "20261206T012452158082Z01a248f4-2f3e-7d57-80c0-0366f8a4a56e"
CHILD = TRACE + ".20261206T012453000001Z01a248f4-2f3e-7d57-80c0-0366f8a4a56f"


# --------------------------------------------------------------------------- headers (valor não confiável)


def test_valid_headers_keep_trace_and_drop_the_callers_project():
    headers = tracing.parse_trace_headers({"langsmith-trace": CHILD,
                                           "baggage": "langsmith-project=outro,langsmith-tags=multi_agent"})
    assert headers == {"langsmith-trace": CHILD, "baggage": "langsmith-tags=multi_agent"}


@pytest.mark.parametrize("raw", [
    None, "texto", {}, {"langsmith-trace": 123}, {"langsmith-trace": "abc"},
    {"langsmith-trace": TRACE + "; drop table"}, {"langsmith-trace": ".".join([TRACE] * 70)},
])
def test_malformed_trace_context_is_ignored(raw):
    assert tracing.parse_trace_headers(raw) is None


def test_suspicious_baggage_is_discarded_but_the_trace_survives():
    headers = tracing.parse_trace_headers({"langsmith-trace": TRACE, "baggage": "langsmith-tags=a,x-evil=<script>"})
    assert headers == {"langsmith-trace": TRACE}


def test_headers_come_from_the_current_run_only_when_tracing():
    assert tracing.trace_headers() is None  # conftest desliga o tracing
    run = RunTree(name="multi_agent_supervisor")
    with tracing_context(parent=run, enabled=True):
        headers = tracing.trace_headers()
    assert headers["langsmith-trace"] == run.dotted_order


def test_research_agent_reads_the_trace_context_from_the_a2a_message():
    message = Message(role=Role.ROLE_USER, message_id="m1", parts=[Part(text="{}")])
    assert trace_parent(message) == (None, False)
    message.metadata.update({tracing.A2A_TRACE_KEY: {"langsmith-trace": TRACE}})
    assert trace_parent(message) == ({"langsmith-trace": TRACE}, False)
    forged = Message(role=Role.ROLE_USER, message_id="m2", parts=[Part(text="{}")])
    forged.metadata.update({tracing.A2A_TRACE_KEY: {"langsmith-trace": "x" * 10}})
    assert trace_parent(forged) == (None, True)  # inválido: registrado no monitor, tarefa segue sem aninhar


# --------------------------------------------------------------------------- run_id e metadados


def test_execution_id_maps_to_the_root_run_id():
    execution_id = tracing.new_execution_id()
    assert tracing.run_id_for(execution_id) == uuid.UUID(execution_id.removeprefix("exec-"))
    assert tracing.run_id_for("exec-" + uuid.uuid4().hex) is not None  # formato antigo (hex) também vale
    assert tracing.run_id_for("read") is None and tracing.run_id_for(None) is None


def test_new_turns_carry_run_id_and_hashed_session():
    execution_id = tracing.new_execution_id()
    config = MultiAgentService._config(None, "thread-1", execution_id, "sessao-secreta", new_run=True)
    assert config["run_id"] == tracing.run_id_for(execution_id)
    assert config["metadata"]["execution_id"] == execution_id
    assert config["metadata"]["session"] == tracing.session_tag("sessao-secreta") != "sessao-secreta"
    resumed = MultiAgentService._config(None, "thread-1", execution_id, "sessao-secreta")
    assert "run_id" not in resumed  # retomada: run novo, mesmo execution_id


def test_compiled_graph_carries_the_observability_convention(parts, monkeypatch):  # noqa: F811
    monkeypatch.setenv("DEPLOYMENT_ENVIRONMENT", "production")
    parts(RIGHT)
    graph = graphs.make_supervisor({"configurable": {"human_review": "on_risk"}})
    meta = graph.config["metadata"]
    assert set(tracing.TRACE_TAGS) <= set(graph.config["tags"])
    assert meta["environment"] == "production" and meta["hitl_mode"] == "on_risk"
    assert meta["runtime"] == "agent_server" and meta["model"] == "fake" and meta["research_transport"] == "local"


def test_invalid_environment_is_rejected(monkeypatch):
    from app.config import get_observability_settings

    monkeypatch.setenv("DEPLOYMENT_ENVIRONMENT", "prod")
    with pytest.raises(ValueError):
        get_observability_settings()


# --------------------------------------------------------------------------- feedback humano


class FakeClient:
    def __init__(self):
        self.calls = []

    def create_feedback(self, **kwargs):
        self.calls.append(kwargs)


def test_review_decision_becomes_feedback_on_the_turn_run():
    client, execution_id = FakeClient(), tracing.new_execution_id()
    assert tracing.review_feedback(execution_id, "approve", "ana", "ok", ["stale_data"], client=client,
                                   enabled=True, wait=True)
    (call,) = client.calls
    assert call["run_id"] == tracing.run_id_for(execution_id) and call["key"] == "human_review"
    assert call["score"] == 1.0 and call["value"] == "approve"
    assert call["source_info"]["reviewer"] == tracing.session_tag("ana")  # nunca o nome do revisor
    assert not tracing.review_feedback(execution_id, "approve", "ana", client=client)  # tracing desligado
    assert not tracing.review_feedback("sem-uuid", "approve", "ana", client=client, enabled=True)


def test_feedback_failures_never_break_the_turn():
    class Broken:
        def create_feedback(self, **kwargs):
            raise ConnectionError("langsmith fora do ar")

    assert tracing.record_feedback(tracing.new_execution_id(), "human_review", 1.0, client=Broken(), enabled=True,
                                   wait=True)


def test_reviewer_decision_on_the_graph_sends_feedback(parts, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(human_review_module, "review_feedback", lambda *a, **k: sent.append(a))
    parts(RIGHT)
    graph = graphs.make_supervisor({"configurable": {"human_review": "always", "routing": "delegate"}})
    config = runtime_config("thread-fb", InMemorySaver(), run_id=str(uuid.uuid4()))
    (pending,) = graph.invoke(ask(QUESTION), config)["__interrupt__"]
    graph.invoke(Command(resume={"review_id": pending.value["review_id"], "action": "reject",
                                 "reviewer_id": "ana", "comment": "fonte fraca"}), config)
    ((execution_id, action, reviewer, comment, _),) = sent
    assert execution_id.startswith("exec-") and (action, reviewer, comment) == ("reject", "ana", "fonte fraca")
