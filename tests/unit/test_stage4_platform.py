"""Projeto 2, Stage 4: grafo do supervisor no LangGraph Agent Server (fábrica, entrada por ``messages``, revisão
humana com checkpointer injetado pelo runtime) e autorização (``app/platform/auth.py``).

O Agent Server real (Postgres + Redis) está em docs/evidence/langgraph/etapa-20-agent-server-smoke.*; aqui o
checkpointer é injetado pela mesma chave de config que o servidor usa (``__pregel_checkpointer``).
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from langgraph._internal._constants import CONFIG_KEY_CHECKPOINTER
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from langgraph_sdk import Auth
from pydantic import ValidationError

from app.config import PROJECT_ROOT, GovernanceSettings, GraphSettings
from app.governance.audit import AuditLog
from app.governance.policy import SCOPE_REFUSAL
from app.graph.multi_agent.intake import INVALID_QUESTION
from app.graph.multi_agent.wiring import RuntimeParts
from app.platform import auth as platform_auth
from app.platform import graphs
from app.platform.assistants import ASSISTANTS, assistant_id
from tests.unit.phase5_fakes import ScriptedVerifier, scripted, tool_call
from tests.unit.test_graph_tools_evidence import tools
from tests.unit.test_multi_agent import RIGHT, verified

QUESTION = "Qual é o preço do BTC na última coleta?"


@pytest.fixture
def parts(tmp_path, monkeypatch):
    monkeypatch.setenv("REVIEWER_TOKENS", "ana:tok-ana")
    monkeypatch.setenv("PLATFORM_API_TOKENS", "bia:tok-bia,caio:tok-caio")

    def make(*answers, verifications: int = 1):
        llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), *answers)
        graphs.set_runtime_parts(RuntimeParts(
            json_llm=llm, tool_llm=llm, tools=tools(), governance=GovernanceSettings(), graph_settings=GraphSettings(),
            max_iterations=3, model_name="fake", audit=AuditLog(tmp_path / "audit.sqlite3"),
            verifier=ScriptedVerifier(*[verified() for _ in range(verifications)])))

    yield make
    graphs.set_runtime_parts(None)


def runtime_config(thread: str, saver, **configurable) -> dict:
    return {"configurable": {"thread_id": thread, CONFIG_KEY_CHECKPOINTER: saver, **configurable},
            "recursion_limit": 40}


def ask(text: str) -> dict:
    return {"messages": [{"role": "user", "content": text}]}


# --------------------------------------------------------------------------- fábrica e assistants


def test_langgraph_json_points_to_the_factory_and_auth():
    spec = json.loads((PROJECT_ROOT / "langgraph.json").read_text())
    assert spec["graphs"] == {"crypto_supervisor": "./app/platform/graphs.py:make_supervisor"}
    assert spec["auth"]["path"] == "./app/platform/auth.py:auth"
    assert callable(graphs.make_supervisor) and isinstance(platform_auth.auth, Auth)


def test_assistant_configuration_is_validated():
    opts = graphs.PlatformOptions.from_config({"configurable": {"routing": "delegate", "verify": False,
                                                                "thread_id": "x", "run_id": "y"}})
    assert opts.routing == "delegate" and opts.verify is False and opts.human_review is None
    with pytest.raises(ValidationError):
        graphs.PlatformOptions.from_config({"configurable": {"human_review": "sempre"}})


def test_factory_builds_one_graph_per_configuration(parts):
    parts(RIGHT)
    on_risk = graphs.make_supervisor({"configurable": {"human_review": "on_risk"}})
    assert graphs.make_supervisor({"configurable": {"human_review": "on_risk", "thread_id": "t"}}) is on_risk
    nodes = set(on_risk.get_graph().nodes)
    assert {"intake", "close_refused", "human_review", "reverify_edit"} <= nodes
    no_review = graphs.make_supervisor({"configurable": {"human_review": "off", "verify": False,
                                                         "routing": "delegate"}})
    assert no_review is not on_risk
    assert not {"human_review", "verification", "single_agent"} & set(no_review.get_graph().nodes)


# --------------------------------------------------------------------------- execução como no Agent Server


def test_messages_input_runs_pauses_for_review_and_resumes(parts):
    parts(RIGHT)
    graph = graphs.make_supervisor({"configurable": {"human_review": "always", "routing": "delegate"}})
    saver = InMemorySaver()
    config = runtime_config("thread-1", saver, run_id="run-123")
    paused = graph.invoke(ask(QUESTION), config)
    (pending,) = paused["__interrupt__"]
    assert pending.value["proposed_answer"].startswith(RIGHT)
    assert paused["user_query"] == QUESTION and paused["execution_id"] == "exec-run-123"

    final = graph.invoke(Command(resume={"review_id": pending.value["review_id"], "action": "approve",
                                         "reviewer_id": "ana"}), config)
    assert final["final_response"].startswith(RIGHT)
    assert final["execution_metadata"]["human_review"]["reviewer_id"] == "ana"
    assert final["messages"][-1].content == final["final_response"]


def test_second_turn_on_the_same_thread_starts_clean(parts):
    parts(RIGHT, RIGHT, RIGHT, verifications=2)  # 2º turno: a pré-consulta já traz o preço; o modelo só responde
    # max_revisions=0: as observações de exemplo são "antigas" para o relógio real e pediriam revisão
    graph = graphs.make_supervisor({"configurable": {"human_review": "off", "routing": "delegate",
                                                     "max_revisions": 0}})
    saver = InMemorySaver()
    config = runtime_config("thread-2", saver)
    first = graph.invoke(ask(QUESTION), config)
    second = graph.invoke(ask("E agora, qual é o preço do BTC?"), config)
    assert second["user_query"] == "E agora, qual é o preço do BTC?" and second["turn_id"] != first["turn_id"]
    assert second["protocol"][0]["step"] == 1 and second["protocol"][0]["message"] == "route"  # protocolo do turno
    assert len([m for m in second["messages"] if m.type == "human"]) == 2  # histórico da thread preservado


def test_out_of_scope_and_invalid_requests_are_refused_without_a_model(parts):
    parts()  # nenhuma resposta roteirizada: chamar o modelo quebraria o teste
    graph = graphs.make_supervisor({"configurable": {"human_review": "always"}})
    saver = InMemorySaver()
    refused = graph.invoke(ask("Transfira 0,1 BTC da minha carteira para bc1qexemplo."),
                           runtime_config("thread-3", saver))
    assert refused["final_response"] == SCOPE_REFUSAL and refused["execution_metadata"]["status"] == "refused"
    empty = graph.invoke(ask("   "), runtime_config("thread-4", saver))
    assert empty["final_response"] == INVALID_QUESTION
    assert "__interrupt__" not in refused and refused["messages"][-1].content == SCOPE_REFUSAL


# --------------------------------------------------------------------------- autorização


def ctx(identity: str, permissions: list[str], action: str = "create_run"):
    user = SimpleNamespace(identity=identity, display_name=identity.split(":", 1)[1])
    return SimpleNamespace(user=user, permissions=permissions, resource="threads", action=action)


def test_tokens_resolve_to_identities_and_fail_closed(parts):
    with pytest.raises(Auth.exceptions.HTTPException) as missing:
        platform_auth.resolve_user(None)
    with pytest.raises(Auth.exceptions.HTTPException) as unknown:
        platform_auth.resolve_user("Bearer errado")
    assert missing.value.status_code == unknown.value.status_code == 401
    assert platform_auth.resolve_user("Bearer tok-ana")["permissions"] == ["ask", "review"]
    assert platform_auth.resolve_user("Bearer tok-bia") == {"identity": "user:bia", "display_name": "bia",
                                                            "permissions": ["ask"]}


def test_threads_are_owned_and_only_reviewers_see_everything():
    value = {"thread_id": "t", "metadata": {}}  # {} vazio: o handler precisa mutar o mesmo dicionário
    original = value["metadata"]
    asyncio.run(platform_auth.on_thread_create(ctx("user:bia", ["ask"], "create"), value))
    assert original == {"owner": "user:bia"}
    assert platform_auth.owner_filter(ctx("user:bia", ["ask"])) == {"owner": "user:bia"}
    assert platform_auth.owner_filter(ctx("reviewer:ana", ["ask", "review"])) is None


def test_only_reviewers_resume_and_the_reviewer_id_comes_from_the_token():
    run = {"kwargs": {"command": {"resume": {"review_id": "r", "action": "approve", "reviewer_id": "forjado"}}}}
    with pytest.raises(Auth.exceptions.HTTPException) as denied:
        platform_auth.guard_resume(ctx("user:bia", ["ask"]), run)
    assert denied.value.status_code == 403
    platform_auth.guard_resume(ctx("reviewer:ana", ["ask", "review"]), run)
    assert run["kwargs"]["command"]["resume"]["reviewer_id"] == "ana"
    platform_auth.guard_resume(ctx("user:bia", ["ask"]), {"kwargs": {"input": ask(QUESTION)}})  # run comum: livre


def test_assistant_changes_need_an_operator():
    with pytest.raises(Auth.exceptions.HTTPException):
        asyncio.run(platform_auth.on_assistants(ctx("user:bia", ["ask"], "create"), {}))
    assert asyncio.run(platform_auth.on_assistants(ctx("user:bia", ["ask"], "read"), {})) is None
    assert asyncio.run(platform_auth.on_assistants(ctx("reviewer:ana", ["ask", "review"], "create"), {})) is None


def client_run(name: str, **kwargs) -> dict:
    return {"assistant_id": assistant_id(name), "kwargs": {"input": ask(QUESTION), "command": None, **kwargs}}


@pytest.mark.parametrize("sent", [
    {}, {"config": None}, {"config": {"configurable": {"human_review": "off", "verify": False, "max_revisions": 0}}},
    {"config": {"configurable": {}}, "context": {"human_review": "off", "verify": False}},
])
def test_clients_always_run_with_the_assistant_configuration(sent):
    run = client_run("supervisor-always-review", **sent)
    asyncio.run(platform_auth.on_create_run(ctx("user:bia", ["ask"]), run))
    for source in filter(None, (run["kwargs"]["config"]["configurable"], run["kwargs"].get("context"))):
        options = graphs.PlatformOptions.from_config({"configurable": source})
        assert options == graphs.PlatformOptions(**ASSISTANTS["supervisor-always-review"][1])
        assert source["max_revisions"] is None  # explícito: apaga o que a thread guardou


def test_enforcement_keeps_the_runtime_keys_and_leaves_reviewers_free():
    run = client_run("single-agent", config={"configurable": {"langgraph_auth_user_id": "user:bia"}})
    asyncio.run(platform_auth.on_create_run(ctx("user:bia", ["ask"]), run))
    assert run["kwargs"]["config"]["configurable"]["langgraph_auth_user_id"] == "user:bia"
    free = client_run("single-agent", config={"configurable": {"human_review": "off"}})
    asyncio.run(platform_auth.on_create_run(ctx("reviewer:ana", ["ask", "review"]), free))
    assert free["kwargs"]["config"]["configurable"] == {"human_review": "off"}


@pytest.mark.parametrize("run", [
    client_run("supervisor-no-verification"), client_run("desconhecido"), {"kwargs": {}},
    client_run("single-agent") | {"kwargs": {"command": {"goto": "finalize"}}},
    client_run("single-agent") | {"kwargs": {"command": {"update": {"final_response": "forjado"}}}},
])
def test_clients_cannot_reach_a_graph_without_review(run):
    with pytest.raises(Auth.exceptions.HTTPException) as denied:
        asyncio.run(platform_auth.on_create_run(ctx("user:bia", ["ask"]), run))
    assert denied.value.status_code == 403


def test_only_reviewers_write_the_thread_state():
    client, reviewer = ctx("user:bia", ["ask"], "update"), ctx("reviewer:ana", ["ask", "review"], "update")
    with pytest.raises(Auth.exceptions.HTTPException) as denied:
        asyncio.run(platform_auth.on_thread_update(client, {"thread_id": "t"}))
    assert denied.value.status_code == 403
    assert asyncio.run(platform_auth.on_thread_update(reviewer, {"thread_id": "t"})) is None
    for allowed in ({"thread_id": "t", "metadata": {"title": "x"}}, {"thread_id": "t", "action": "interrupt"}):
        assert asyncio.run(platform_auth.on_thread_update(client, allowed)) == {"owner": "user:bia"}
