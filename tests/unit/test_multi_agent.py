"""Projeto 2, Stage 2: supervisor hierárquico + agentes de pesquisa e verificação (offline, dublês roteirizados)."""

import json
from datetime import UTC, datetime

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.graph import END, START

from app.config import GraphSettings
from app.graph import open_checkpointer, thread_id_for
from app.graph.checkpointer import close_checkpointer
from app.graph.multi_agent import (
    build_research_graph,
    build_supervisor_graph,
    build_verification_graph,
    multi_agent_config,
    plan_request,
    run_multi_agent,
    run_research,
    run_verification,
)
from app.graph.multi_agent.contracts import ResearchResult, ResearchTask, VerificationReport, VerificationTask
from app.graph.multi_agent.supervisor import SupervisorState
from app.integrated.tools import QuestionArgs
from app.verification.policy import UNVERIFIED_MARK
from app.verification.schemas import Claim, ClaimVerification
from tests.unit.phase5_fakes import OBS_BTC, OBS_ETH, OBS_RAG, ScriptedVerifier, result, scripted, tool_call
from tests.unit.test_graph_tools_evidence import calls_msg, tools

NOW = datetime(2026, 11, 5, 1, 0, tzinfo=UTC)  # 9 min depois da coleta das observações de exemplo
WRONG = "BTC está em US$ 90.000 (CoinPaprika)."
RIGHT = "BTC está em US$ 81.545,05 (CoinPaprika, 2026-11-05 00:51 UTC)."
COMPLEX = "Explique o que é Proof of Stake e qual é o preço atual do BTC."


def claim(text: str, label: str, ids: list[str] | None = None, index: int = 0) -> ClaimVerification:
    return ClaimVerification(claim=Claim(id="C1", text=text, kind="numeric", sentence_index=index), label=label,
                             method="numeric_check", evidence_ids=ids or [], rationale="preço difere")


def contradicted(text: str = "BTC está em US$ 90.000 (CoinPaprika)") -> object:
    return result("contradicted", claims=[claim(text, "contradiction", ["E1"])],
                  instructions=[f"CORRIJA ou REMOVA: \"{text}\" contradiz a evidência"])


def verified() -> object:
    return result("verified", instructions=[])


def supervisor(llm, verifier, calls=None, **kwargs):
    kwargs.setdefault("verification_clock", lambda: NOW)
    return build_supervisor_graph(llm, tools(calls), verifier=verifier, **kwargs)


def rag_tool_with_retrieval_context() -> StructuredTool:
    def search_knowledge_base(question: str) -> str:
        return json.dumps({**OBS_RAG, "retrieval": {"rewritten": "proof of stake consenso", "decision": "rewrite"}})

    return StructuredTool.from_function(search_knowledge_base, name="search_knowledge_base", description="rag",
                                        args_schema=QuestionArgs)


# --------------------------------------------------------------------------- supervisor: roteamento


@pytest.mark.parametrize(("question", "route", "reason"), [
    ("Qual é o preço atual do Bitcoin?", "direct", None),
    ("Como funciona o staking no Ethereum?", "direct", None),
    (COMPLEX, "delegate", "multiple_sources"),
    ("Compare a tecnologia da Solana vs Ethereum.", "delegate", "network_comparison"),
    ("Compare o preço do BTC e do ETH.", "delegate", "multi_asset_comparison"),
    ("Compare o preço atual do BTC com o último snapshot do banco local.", "delegate", "multiple_sources"),
    ("Faça uma análise do Bitcoin.", "delegate", "analysis"),
])
def test_supervisor_routes_simple_requests_to_the_single_agent(question, route, reason):
    plan = plan_request(question)
    assert plan.route == route
    assert reason is None or reason in plan.reasons


def test_routing_can_be_forced_for_the_evaluation_configurations():
    assert plan_request("Qual é o preço atual do Bitcoin?", "delegate").route == "delegate"
    assert plan_request(COMPLEX, "direct").route == "direct"
    plan = plan_request("Preço do SOL nos últimos 10 dias e o que é Solana?")
    assert {"history", "rag"} <= set(plan.sources) and plan.period_days == 10


# --------------------------------------------------------------------------- agente de pesquisa


def test_research_graph_structure_is_explicit():
    g = build_research_graph(scripted("ok"), tools()).get_graph()
    assert set(g.nodes) == {START, "receive_task", "prefetch", "researcher", "tools", "collect_evidence",
                            "compile_findings", END}
    edges = {(e.source, e.target, e.conditional) for e in g.edges}
    assert {("receive_task", "prefetch", True), ("receive_task", "researcher", True), ("prefetch", "researcher", False),
            ("researcher", "tools", True), ("researcher", "collect_evidence", True), ("tools", "researcher", False),
            ("collect_evidence", "compile_findings", False), ("compile_findings", END, False)} <= edges


def test_research_returns_structured_findings_evidence_and_sources():
    calls: list = []
    llm = scripted(calls_msg(("get_market_data", {"asset": "BTC"}), ("search_knowledge_base", {"question": "PoS"})),
                   "Proof of Stake: validadores bloqueiam moedas como garantia para propor blocos.\n" + RIGHT)
    task = ResearchTask(query=COMPLEX, objective="o", assets=["BTC"], expected_sources=["api", "rag"])
    out = run_research(build_research_graph(llm, tools(calls)), task, max_iterations=3)

    assert isinstance(out, ResearchResult) and out.attempt == 1
    assert calls == [("get_market_data", "BTC"), ("search_knowledge_base", "PoS")]
    assert [f.id for f in out.findings] == ["F1", "F2"]
    assert all(f.evidence_ids for f in out.findings)  # cada achado aponta evidência candidata real
    assert {o["tool"] for o in out.evidence} == {"get_market_data", "search_knowledge_base"}
    assert {s["provider"] for s in out.sources} == {"CoinPaprika", "base de conhecimento local (Chroma)"}
    assert [t.tool for t in out.tools_used] == ["get_market_data", "search_knowledge_base"]
    assert out.missing_information == [] and out.uncertainties == []
    assert [c["node"] for c in out.llm_calls] == ["research_agent", "research_agent"]


def test_research_reports_uncertainties_and_missing_information():
    llm = scripted(tool_call("query_market_database", {"question": "SOL 90 dias"}, "c1"),
                   "Não foi possível obter o histórico do SOL no banco local.")
    task = ResearchTask(query="Preço do SOL nos últimos 90 dias?", objective="o", assets=["SOL"])
    out = run_research(build_research_graph(llm, tools(sql_ok=False)), task, max_iterations=3)
    assert "query_market_database: insufficient_coverage" in out.uncertainties
    assert any("Não foi possível" in u for u in out.uncertainties)
    assert any("get_price_history" in m for m in out.missing_information)  # regra do projeto-base
    assert "nenhuma evidência obtida para SOL" in out.missing_information


def test_research_keeps_retrieval_context_private():
    llm = scripted(tool_call("search_knowledge_base", {"question": "PoS"}, "c1"), "PoS usa validadores com garantia.")
    out = run_research(build_research_graph(llm, [rag_tool_with_retrieval_context()]),
                       ResearchTask(query="O que é PoS?", objective="o"), max_iterations=3)
    (obs,) = out.evidence
    assert "retrieval" not in obs and obs["data"] == OBS_RAG["data"]
    dumped = json.dumps(out.model_dump(mode="json"))
    assert "proof of stake consenso" not in dumped and "tool_call_id" not in dumped


def test_research_revision_reuses_shared_evidence_without_prefetch_or_repeated_calls():
    calls: list = []
    seen: list = []

    class Spy(type(scripted())):
        def _generate(self, messages, *args, **kwargs):
            seen.append(list(messages))
            return super()._generate(messages, *args, **kwargs)

    llm = Spy(messages=iter([AIMessage(content=RIGHT)]))
    task = ResearchTask(query="Compare a tecnologia da Solana vs Ethereum.", objective="o", attempt=2,
                        revision_instructions=["CORRIJA: preço errado"], previous_summary=WRONG,
                        prior_observations=[OBS_BTC])
    out = run_research(build_research_graph(llm, tools(calls)), task, max_iterations=3)
    assert calls == []  # sem prefetch na revisão (seria comparação entre redes) e sem nova chamada
    system, human = seen[0][0].content, seen[0][1].content
    assert human == task.query  # a pergunta original é a mensagem humana; a tarefa vai no prompt do sistema
    brief = system
    assert "tentativa 2" in brief and "CORRIJA: preço errado" in brief and WRONG in brief
    assert "[E1] get_market_data (CoinPaprika" in brief
    assert out.evidence == [OBS_BTC] and out.summary == RIGHT and out.attempt == 2


# --------------------------------------------------------------------------- agente de verificação


def vtask(summary: str = WRONG, evidence=None, query: str = "Qual é o preço do BTC?", **kw) -> VerificationTask:
    return VerificationTask(query=query, summary=summary, evidence=[OBS_BTC] if evidence is None else evidence, **kw)


def verify(verifier, task, now=NOW) -> VerificationReport:
    return run_verification(build_verification_graph(verifier, now=lambda: now), task)


def test_verification_graph_structure_is_explicit():
    g = build_verification_graph(ScriptedVerifier()).get_graph()
    assert set(g.nodes) == {START, "receive_findings", "check_claims", "assess_evidence", "compose_report", END}


def test_verification_reports_contradicted_claims_with_revision_instructions():
    verifier = ScriptedVerifier(contradicted())
    report = verify(verifier, vtask())
    assert verifier.calls == [("Qual é o preço do BTC?", WRONG, 1)]  # reaproveita o VerificationService
    assert report.status == "contradicted" and report.needs_revision
    assert [c.evidence_ids for c in report.contradicted] == [["E1"]] and not report.supported
    assert any(i.startswith("CORRIJA") for i in report.revision_instructions)


def test_verification_accepts_a_verified_answer():
    report = verify(ScriptedVerifier(result("verified", claims=[claim(RIGHT, "entailment", ["E1"])])), vtask(RIGHT))
    assert report.status == "verified" and not report.needs_revision and report.revision_instructions == []
    assert [c.text for c in report.supported] == [RIGHT]


def test_verification_flags_stale_live_evidence_for_a_current_question():
    later = datetime(2026, 11, 5, 3, 0, tzinfo=UTC)  # 2h depois da coleta
    report = verify(ScriptedVerifier(verified()), vtask(RIGHT, query="Qual é o preço atual do BTC?"), now=later)
    (stale,) = report.stale_evidence
    assert stale.evidence_id == "E1" and stale.age_minutes == 129 and "ao vivo" in stale.reason
    assert report.needs_revision and any(i.startswith("ATUALIZE") for i in report.revision_instructions)
    # pergunta sem "atual": a idade vira informação, não motivo de revisão
    report = verify(ScriptedVerifier(verified()), vtask(RIGHT, query="Qual foi o preço do BTC na coleta?"), now=later)
    assert report.stale_evidence and not report.needs_revision


def test_verification_reports_missing_evidence_and_uncovered_assets():
    report = verify(ScriptedVerifier(verified()), vtask(RIGHT, query="Preço do BTC e do ETH?",
                                                      research_missing=["a resposta final veio vazia"]))
    assert report.missing_information == ["a resposta final veio vazia", "nenhuma evidência obtida para ETH"]
    assert report.needs_revision and "COMPLETE: nenhuma evidência obtida para ETH" in report.revision_instructions


def test_verification_failure_never_requests_a_revision():
    report = verify(ScriptedVerifier(result("verification_failed")), vtask())
    assert report.status == "verification_failed" and not report.needs_revision


# --------------------------------------------------------------------------- supervisor: estrutura e protocolo


def test_supervisor_graph_structure():
    g = supervisor(scripted("ok"), ScriptedVerifier()).get_graph()
    assert set(g.nodes) == {START, "plan", "single_agent", "manage_history", "assign_research", "research",
                            "verification", "review", "request_revision", "compose", "finalize", END}
    edges = {(e.source, e.target, e.conditional) for e in g.edges}
    assert {("plan", "single_agent", True), ("plan", "manage_history", True), ("research", "verification", False),
            ("verification", "review", False), ("review", "request_revision", True), ("review", "compose", True),
            ("request_revision", "research", False), ("single_agent", "finalize", False),
            ("compose", "finalize", False), ("finalize", END, False)} <= edges
    # configuração B: supervisor + pesquisa, sem verificação nem agente único
    g = supervisor(scripted("ok"), None, routing="delegate", verify=False).get_graph()
    assert {"verification", "review", "request_revision", "single_agent"}.isdisjoint(g.nodes)
    assert ("research", "compose", False) in {(e.source, e.target, e.conditional) for e in g.edges}


def test_simple_request_goes_to_the_existing_single_agent_graph():
    calls: list = []
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), RIGHT)
    verifier = ScriptedVerifier(verified())
    run = run_multi_agent(supervisor(llm, verifier, calls), "Qual é o preço atual do Bitcoin?")
    assert run.route == "direct" and run.answer == RIGHT and run.status == "complete"
    assert calls == [("get_market_data", "BTC")] and len(verifier.calls) == 1  # verificação do ReAct
    # Etapa 23: a entrega ao usuário também é mensagem do protocolo na rota direta
    assert [e["message"] for e in run.protocol] == ["route", "single_agent_task", "single_agent_result",
                                                    "final_response"]
    assert run.research is None and run.verification is None
    assert [c["node"] for c in run.llm_calls] == ["agent", "agent"]


def test_delegation_verification_and_one_revision_change_the_final_answer():
    calls: list = []
    llm = scripted(calls_msg(("get_market_data", {"asset": "BTC"}), ("search_knowledge_base", {"question": "PoS"})),
                   WRONG, RIGHT)
    verifier = ScriptedVerifier(contradicted(), verified())
    run = run_multi_agent(supervisor(llm, verifier, calls), COMPLEX)

    assert run.route == "delegate" and run.revisions == 1
    assert [e["message"] for e in run.protocol] == [
        "route", "research_task", "research_result", "verification_task", "verification_report", "revision_request",
        "research_task", "research_result", "verification_task", "verification_report", "final_response"]
    assert [e["step"] for e in run.protocol] == list(range(1, 12))
    assert calls == [("get_market_data", "BTC"), ("search_knowledge_base", "PoS")]  # revisão sem repetir chamadas
    assert [a["verification"]["status"] for a in run.attempts] == ["contradicted", "verified"]
    assert run.answer == RIGHT and "90.000" not in run.answer
    meta = run.metadata["multi_agent"]
    assert meta["selected_attempt"] == 2 and meta["answer_changed"] and meta["decision"] == "accept"
    assert run.verification.status == "verified" and run.status == "complete"
    # a verificação da revisão usou a evidência compartilhada da 1ª tentativa
    assert [c[2] for c in verifier.calls] == [2, 2]


def test_revision_limit_is_one_and_unresolved_issues_are_communicated():
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), WRONG, WRONG)
    verifier = ScriptedVerifier(contradicted(), contradicted())
    run = run_multi_agent(supervisor(llm, verifier), COMPLEX)
    assert run.revisions == 1 and len(run.attempts) == 2 and len(verifier.calls) == 2
    assert run.metadata["multi_agent"]["decision"] == "accept_with_uncertainty"
    assert "90.000" not in run.answer.split("Aviso:")[0]  # frase contradita removida
    assert "Aviso: a verificação automática não confirmou toda a resposta" in run.answer
    assert run.status == "partial"


def test_unsupported_claims_are_marked_and_gaps_declared():
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), "BTC lidera o mercado de NFTs.")
    unsupported = result("unsupported", claims=[claim("BTC lidera o mercado de NFTs", "neutral")])
    run = run_multi_agent(supervisor(llm, ScriptedVerifier(unsupported), max_revisions=0), COMPLEX)
    assert run.revisions == 0 and UNVERIFIED_MARK in run.answer


def test_worse_revision_is_not_delivered():
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), "BTC lidera o mercado de NFTs.", WRONG)
    partial = result("partially_verified", claims=[claim("BTC lidera o mercado de NFTs", "neutral")])
    run = run_multi_agent(supervisor(llm, ScriptedVerifier(partial, contradicted())), COMPLEX)
    assert run.metadata["multi_agent"]["selected_attempt"] == 1 and "90.000" not in run.answer


def test_configuration_b_delivers_research_without_verification():
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), WRONG)
    verifier = ScriptedVerifier()
    run = run_multi_agent(supervisor(llm, verifier, routing="delegate", verify=False), "Qual é o preço do BTC?")
    assert run.route == "delegate" and run.answer == WRONG and verifier.calls == []
    assert run.verification is None and "verification_task" not in [e["message"] for e in run.protocol]


def test_max_revisions_is_validated():
    with pytest.raises(ValueError):
        supervisor(scripted("ok"), ScriptedVerifier(), max_revisions=2)
    with pytest.raises(ValueError):
        build_supervisor_graph(scripted("ok"), tools(), verifier=None)


def test_graph_settings_reject_more_than_one_revision(monkeypatch):
    from app.config import get_graph_settings

    monkeypatch.setenv("GRAPH_MULTI_AGENT_MAX_REVISIONS", "2")
    with pytest.raises(ValueError):
        get_graph_settings()
    monkeypatch.setenv("GRAPH_MULTI_AGENT_MAX_REVISIONS", "0")
    assert get_graph_settings().multi_agent_max_revisions == 0
    assert GraphSettings().multi_agent_max_revisions == 1


# --------------------------------------------------------------------------- estado compartilhado × privado


def test_shared_state_has_no_private_specialist_history(tmp_path):
    saver = open_checkpointer(tmp_path / "cp.sqlite3")
    try:
        llm = scripted(tool_call("search_knowledge_base", {"question": "PoS"}, "c1"), WRONG, RIGHT)
        graph = build_supervisor_graph(llm, [tools()[0], rag_tool_with_retrieval_context()],
                                       verifier=ScriptedVerifier(contradicted(), verified()), checkpointer=saver,
                                       verification_clock=lambda: NOW)
        config = multi_agent_config(thread_id_for("s1", "multi_agent"))
        run_multi_agent(graph, COMPLEX, config=config, session_id="s1")
        values = graph.get_state(config).values
        assert set(values) <= set(SupervisorState.__annotations__)
        # conversa compartilhada: só a pergunta e a resposta entregue
        assert [type(m) for m in values["messages"]] == [HumanMessage, AIMessage]
        assert not any(isinstance(m, ToolMessage) or getattr(m, "tool_calls", None) for m in values["messages"])
        dumped = json.dumps({k: v for k, v in values.items() if k != "messages"}, default=str)
        assert "proof of stake consenso" not in dumped  # contexto de recuperação do RAG
        assert "TAREFA DELEGADA" not in dumped and "tool_call_id" not in dumped  # mensagens privadas
        assert "research_agent" in dumped  # custo agregado (llm_calls) é compartilhado; conteúdo, não
    finally:
        close_checkpointer(saver)


# --------------------------------------------------------------------------- persistência e threads


def test_parent_checkpoint_persists_conversation_per_thread(tmp_path):
    saver = open_checkpointer(tmp_path / "cp.sqlite3")
    seen: list = []

    class Spy(type(scripted())):
        def _generate(self, messages, *args, **kwargs):
            seen.append(list(messages))
            return super()._generate(messages, *args, **kwargs)

    try:
        llm = Spy(messages=iter([AIMessage(content=c) for c in (RIGHT, "ETH está em US$ 2.426,11 (CoinPaprika).",
                                                                 "Outro assunto.")]))
        graph = build_supervisor_graph(llm, tools(), verifier=ScriptedVerifier(verified(), verified(), verified()),
                                       routing="delegate", max_revisions=0, checkpointer=saver,
                                       verification_clock=lambda: NOW)
        a = multi_agent_config(thread_id_for("sessao-a", "multi_agent"))
        run_multi_agent(graph, "Preço do BTC?", config=a, session_id="sessao-a")
        run_multi_agent(graph, "E o do ETH?", config=a, session_id="sessao-a")
        b = multi_agent_config(thread_id_for("sessao-b", "multi_agent"))
        run_multi_agent(graph, "Oi, tudo bem com você?", config=b, session_id="sessao-b")

        assert [m.content for m in graph.get_state(a).values["messages"]][::2] == ["Preço do BTC?", "E o do ETH?"]
        assert len(graph.get_state(b).values["messages"]) == 2  # thread isolada
        # o 2º turno da sessão A entregou à pesquisa a conversa anterior (pergunta + resposta entregue)
        assert "Usuário: Preço do BTC?" in seen[1][0].content and RIGHT in seen[1][0].content
        assert "Preço do BTC?" not in seen[2][0].content  # sessão B não vê a A
        assert thread_id_for("sessao-a", "multi_agent") == "sessao-a:multi_agent"
    finally:
        close_checkpointer(saver)


# --------------------------------------------------------------------------- compatibilidade da API

API_ROUTES = {  # rotas do projeto 1, sem mudança no Stage 2
    "/agent": ["post"], "/agent/sessions/{session_id}": ["delete"], "/analyze": ["post"], "/analyze/batch": ["post"],
    "/analyze/stream": ["post"], "/conversations": ["get", "post"], "/conversations/{session_id}": ["delete", "get"],
    "/conversations/{session_id}/agent": ["post"], "/conversations/{session_id}/messages": ["get", "post"],
    "/conversations/{session_id}/summary": ["get"], "/health": ["get"], "/health/coinpaprika": ["get"],
    "/knowledge/ingest": ["post"], "/knowledge/retrieve": ["post"], "/knowledge/search": ["get"],
    "/market-data/coverage": ["get"], "/market-data/ingest": ["post"], "/market-data/query": ["post"],
    "/market-data/snapshots": ["get"], "/route": ["post"],
}
# Stage 3: rotas novas do supervisor (as do projeto 1 continuam idênticas, acima)
STAGE3_ROUTES = {
    "/multi-agent/threads/{session_id}/runs/stream": ["post"], "/multi-agent/threads/{session_id}/review": ["get", "post"],
    "/multi-agent/threads/{session_id}/audit": ["get"], "/multi-agent/monitor": ["get"],
}


def test_api_routes_and_agent_reply_schema_are_unchanged(tmp_path):
    from tests.unit.test_api import make_client

    with make_client(tmp_path) as client:
        spec = client.get("/openapi.json").json()
    assert {p: sorted(m) for p, m in spec["paths"].items()} == API_ROUTES | STAGE3_ROUTES
    reply = spec["components"]["schemas"]["AgentReply"]["properties"]
    assert {"answer", "status", "verification", "original_answer", "tools_used", "trajectory", "limitations"} <= set(reply)


def test_research_drops_a_copied_section_title():
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), "ACHADOS:\n" + RIGHT)
    out = run_research(build_research_graph(llm, tools()), ResearchTask(query="Preço do BTC?", objective="o"), 3)
    assert out.summary == RIGHT


def test_tool_calls_written_as_text_become_a_gap_not_a_finding():
    # caso real da Etapa 12 (1ª execução): o modelo escreveu as chamadas em vez de usar o tool calling
    llm = scripted('get_market_data(asset="ETH")\nsearch_knowledge_base{question:<|"|>O que é PoS?<|"|>}')
    out = run_research(build_research_graph(llm, tools()), ResearchTask(query="O que é PoS e preço do ETH?",
                                                                        objective="o"), 3)
    assert out.summary == "" and out.tools_used == []
    assert out.missing_information[0].startswith("as ferramentas get_market_data, search_knowledge_base foram escritas")
