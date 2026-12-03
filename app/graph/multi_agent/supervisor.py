"""Supervisor hierárquico (Stage 2): grafo pai com checkpointer que roteia, delega, avalia e compõe a resposta.

    START → plan ─┬─(direct)→ single_agent ─────────────────────────────────────────────→ finalize → END
                  └─(delegate)→ manage_history → assign_research → research ─┬─(sem verificação)→ compose
                                                                             └→ verification → review
    review ─┬─(needs_revision e revisões restantes)→ request_revision → research
            └─(aceita ou limite)→ compose → finalize → END

- ``plan``: decide por regra se a pergunta precisa de delegação (várias fontes, comparação entre redes ou ativos,
  pedido de análise). Perguntas simples vão ao grafo ReAct de agente único do projeto 2, sem mudança.
- ``research`` / ``verification``: chamam os subgrafos especialistas com contratos (``contracts.py``). Os
  subgrafos não têm checkpointer próprio: persistência por invocação, herdando o do supervisor no turno.
- ``review``: o supervisor lê o ``VerificationReport`` e pede no máximo UMA revisão (``max_revisions``).
- ``compose``: composição determinística. Escolhe a melhor tentativa verificada, remove o que foi contradito,
  marca o que ficou sem sustentação e declara as lacunas restantes. O supervisor não chama o modelo para redigir:
  um texto novo seria uma afirmação não verificada.

Estado compartilhado (``SupervisorState``, vai para o checkpoint da thread): pergunta, plano, tarefa, resultado da
pesquisa (achados + evidência compartilhada), relatório da verificação, contador de revisões, resposta final e o
registro do protocolo. Mensagens, chamadas de ferramenta e contexto de recuperação de cada especialista ficam no
estado privado do subgrafo e não chegam aqui.
"""

import logging
import operator
import re
from collections.abc import Callable, Sequence
from typing import Annotated, Literal, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, BaseMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph

from app.config import ConversationSettings, GraphSettings
from app.graph.builder import build_react_graph
from app.graph.memory import MemoryProvider, clean_history
from app.graph.multi_agent.contracts import (
    Plan,
    ProtocolEvent,
    ResearchResult,
    ResearchTask,
    VerificationReport,
    VerificationTask,
)
from app.graph.multi_agent.research import build_research_graph, run_research
from app.graph.multi_agent.verification import build_verification_graph, run_verification
from app.graph.nodes import make_history_node, previous_context, turn_start
from app.graph.reflexion import STATUS_RANK
from app.graph.run import recursion_limit, run_react
from app.graph.state import LLMCall
from app.integrated.service import COMPARISON, HISTORY, MARKET_TOOLS, deliverable_answer, history_days, network_comparison
from app.intent.classifier import find_assets
from app.verification.policy import cautious_answer
from app.verification.schemas import VerificationResult
from app.verification.service import VerificationService

logger = logging.getLogger(__name__)

ARCHITECTURE = "multi_agent"
Routing = Literal["auto", "delegate", "direct"]

MARKET = re.compile(r"pre[cç]o|cota[cç]|market ?cap|capitaliza|volume|varia[cç]|domin[aâ]ncia|\brank|desempenho",
                    re.IGNORECASE)
LOCAL_DB = re.compile(r"banco local|snapshots?|nossa base|armazenad|coletad|base local", re.IGNORECASE)
CONCEPTUAL = re.compile(r"o que (é|e|são|sao)|como funciona|explique|conceito|consenso|proof of|staking|defi|\btvl\b|"
                        r"stablecoin|riscos?\b|contratos? inteligentes?|finalidade|escalab|blockchain|tecnologia",
                        re.IGNORECASE)
ANALYSIS = re.compile(r"an[aá]lis|avali|relat[oó]rio|panorama|vale a pena|tend[eê]ncia|perspectiva|contextualiz",
                      re.IGNORECASE)
SOURCE_LABEL = {"api": "dados de mercado ao vivo (CoinPaprika)", "history": "histórico de preço (CoinPaprika)",
                "sql": "banco local de snapshots (SQLite)", "rag": "base de conhecimento local (Chroma)"}
BASE_CONSTRAINTS = [
    "todo número vem de uma ferramenta desta execução, com fonte e horário",
    "diferencie dado ao vivo (CoinPaprika), snapshot armazenado (SQLite) e documento (base local)",
    "sem previsão de preço nem recomendação de investimento",
    "declare o que não foi encontrado em vez de estimar",
]
CONTEXT_MAX_CHARS = 1500
# plan, manage_history, assign_research, 2 × (research, verification, review), request_revision, compose,
# finalize, folga.
SUPERVISOR_RECURSION_LIMIT = 20


class SupervisorState(TypedDict, total=False):
    """Estado COMPARTILHADO do supervisor (checkpoint da thread). Ver docstring do módulo."""

    messages: Annotated[list[AnyMessage], add_messages]
    user_query: str
    turn_id: str
    session_id: str | None
    history_ids: list[str] | None
    memory_context: str
    plan: dict | None
    task: dict | None
    research: dict | None
    verification: dict | None
    attempts: list[dict]
    revision_count: int
    decision: str | None
    single_agent: dict | None
    final_response: str
    execution_metadata: dict
    protocol: Annotated[list[dict], operator.add]
    llm_calls: Annotated[list[LLMCall], operator.add]


# --------------------------------------------------------------------------- decisão de delegação


def plan_request(query: str, routing: Routing = "auto") -> Plan:
    """Fontes que a pergunta pede e se ela precisa de especialistas. Regra, não modelo: o modelo local de 2B ignora
    instruções de roteamento (projeto 1, Fase 5, seção 5.11)."""
    sources = []
    if MARKET.search(query) and not HISTORY.search(query):
        sources.append("api")
    if HISTORY.search(query):
        sources.append("history")
    if LOCAL_DB.search(query):
        sources.append("sql")
    if CONCEPTUAL.search(query) or network_comparison(query):
        sources.append("rag")
    assets = find_assets(query)
    reasons = []
    if len(sources) >= 2:
        reasons.append("multiple_sources")
    if network_comparison(query):
        reasons.append("network_comparison")
    elif len(assets) >= 2 and COMPARISON.search(query):
        reasons.append("multi_asset_comparison")
    if ANALYSIS.search(query):
        reasons.append("analysis")
    route = {"delegate": "delegate", "direct": "direct"}.get(routing) or ("delegate" if reasons else "direct")
    if routing != "auto":
        reasons.append(f"forced:{routing}")
    return Plan(route=route, reasons=reasons, sources=sources, assets=assets,
                period_days=history_days(query) if "history" in sources else None)


def build_task(query: str, plan: Plan, context: str = "") -> ResearchTask:
    constraints = list(BASE_CONSTRAINTS)
    if plan.period_days:
        constraints.append(f"período pedido: {plan.period_days} dia(s); use get_price_history para preços passados")
    wanted = ", ".join(SOURCE_LABEL[s] for s in plan.sources) or "as ferramentas adequadas"
    return ResearchTask(query=query, objective=f"Reunir evidências para responder à pergunta usando {wanted}.",
                        constraints=constraints, assets=plan.assets, expected_sources=plan.sources,
                        conversation_context=context[-CONTEXT_MAX_CHARS:])


def revision_task(task: ResearchTask, research: ResearchResult, report: VerificationReport) -> ResearchTask:
    """Nova tarefa da revisão: mesma pergunta e restrições + instruções da verificação + evidência compartilhada."""
    return task.model_copy(update={
        "attempt": task.attempt + 1, "revision_instructions": report.revision_instructions,
        "previous_summary": research.summary, "prior_observations": research.evidence,
        "prior_tools": research.tools_used,
    })


# --------------------------------------------------------------------------- composição final


def choose_attempt(attempts: Sequence[dict]) -> int:
    """Melhor tentativa: não vazia, melhor status de verificação, menos lacunas; empate → a mais recente."""
    def key(i: int):
        research, report = attempts[i]["research"], attempts[i].get("verification")
        rank = STATUS_RANK.get(report["status"], 0) if report else 0
        missing = len(report["missing_information"]) if report else 0
        return bool(research["summary"].strip()), rank, -missing, i

    return max(range(len(attempts)), key=key)


def user_notes(missing: Sequence[str], report: VerificationReport | None) -> list[str]:
    """Lacunas restantes em texto para o usuário (as instruções internas das regras viram uma nota genérica)."""
    notes = [m for m in missing if m.startswith("nenhuma evidência")]
    if any(not m.startswith("nenhuma evidência") for m in missing):
        notes.append("parte da pergunta não foi coberta pelas ferramentas consultadas")
    if report:
        notes += [f"{s.tool}: {s.reason}" for s in report.stale_evidence]
    return list(dict.fromkeys(notes))


def compose_answer(query: str, research: ResearchResult, report: VerificationReport | None) -> str:
    """Achados da pesquisa → resposta. Verificada: entregue como está. Não verificada: contraditos removidos, não
    sustentados marcados e aviso (``cautious_answer`` do projeto-base). Lacunas restantes viram "Limitações"."""
    answer = research.summary
    if report is None:  # configuração B (sem verificação): os achados saem como a pesquisa os escreveu
        verification = VerificationResult(status="verified")  # só para os ajustes de ``deliverable_answer``
        notes = user_notes(research.missing_information, None)
    else:
        verification = VerificationResult.model_validate(report.result)
        if report.status not in {"verified", "verification_failed"}:
            answer = cautious_answer(answer, verification.claims, verification.logical_findings)
        notes = user_notes(report.missing_information, report)
    if notes and answer.strip():
        answer += "\n\nLimitações: " + "; ".join(notes) + "."
    return deliverable_answer(query, answer, verification)


def multi_agent_status(research: ResearchResult, report: VerificationReport | None) -> str:
    market = [t for t in research.tools_used if t.tool in MARKET_TOOLS]
    if market and not any(t.ok for t in market):
        return "failed"
    if any(not t.ok for t in research.tools_used) or (report and report.status != "verified") or (
            report and report.missing_information):
        return "partial"
    return "complete"


# --------------------------------------------------------------------------- nós


def _event(state: SupervisorState, offset: int, **fields) -> dict:
    return ProtocolEvent(step=len(state.get("protocol", [])) + offset, **fields).model_dump()


def make_plan_node(routing: Routing) -> Callable[[SupervisorState], dict]:
    def plan(state: SupervisorState) -> dict:
        decided = plan_request(state["user_query"], routing)
        logger.info("supervisor plan route=%s reasons=%s sources=%s", decided.route, decided.reasons, decided.sources)
        return {"plan": decided.model_dump(), "protocol": [_event(
            state, 1, sender="supervisor", receiver="research" if decided.route == "delegate" else "single_agent",
            message="route", summary=f"{decided.route}: {', '.join(decided.reasons) or 'pergunta simples'}")]}

    return plan


def route_after_plan(state: SupervisorState) -> str:
    return "manage_history" if state["plan"]["route"] == "delegate" else "single_agent"


def make_single_agent_node(graph: CompiledStateGraph, max_iterations: int) -> Callable[[SupervisorState], dict]:
    """Caminho simples: o grafo ReAct do projeto 2 (ferramentas, verificação, correção única), sem mudança. Recebe
    as perguntas e respostas anteriores da thread; Mem0 e recorte do histórico são feitos por ele."""

    def single_agent(state: SupervisorState) -> dict:
        previous = clean_history(state.get("messages", [])[:turn_start(state)])
        config = {"recursion_limit": recursion_limit(max_iterations), "run_name": "single_agent",
                  "tags": ["agent:single"], "metadata": {"agent": "single_agent"}}
        run = run_react(graph, state["user_query"], history=previous, config=config,
                        session_id=state.get("session_id"))
        summary = {"status": run.status, "tools": [{"tool": s.tool, "category": s.category, "ok": s.ok,
                                                    "error_kind": s.error_kind} for s in run.steps],
                   "verification": run.verification.summary() if run.verification else None,
                   "corrected": bool(run.original_answer), "observations": run.observations,
                   "limitations": run.metadata.get("limitations", []), "elapsed_s": run.elapsed_s}
        return {"final_response": run.answer, "single_agent": summary, "llm_calls": run.llm_calls,
                "protocol": [
                    _event(state, 1, sender="supervisor", receiver="single_agent", message="single_agent_task",
                           summary=state["user_query"][:160]),
                    _event(state, 2, sender="single_agent", receiver="supervisor", message="single_agent_result",
                           summary=f"status={run.status} tools={[s.tool for s in run.steps]}")]}

    return single_agent


def context_text(state: SupervisorState) -> str:
    """Contexto da conversa entregue à pesquisa: memória (resumo + Mem0) + turnos anteriores selecionados (só
    perguntas e respostas entregues; nada de estado privado)."""
    turns = [f"{'Usuário' if m.type == 'human' else 'Assistente'}: {m.content}" for m in previous_context(state)
             if m.type in {"human", "ai"} and m.content]
    return "\n".join(x for x in [state.get("memory_context") or "", *turns] if x)


def assign_research(state: SupervisorState) -> dict:
    task = build_task(state["user_query"], Plan.model_validate(state["plan"]), context_text(state))
    return {"task": task.model_dump(mode="json"), "revision_count": 0, "attempts": []}


def make_research_node(graph: CompiledStateGraph, max_iterations: int) -> Callable[[SupervisorState], dict]:
    def research(state: SupervisorState) -> dict:
        task = ResearchTask.model_validate(state["task"])
        result = run_research(graph, task, max_iterations)
        attempts = [*state.get("attempts", []), {"research": result.model_dump(mode="json"), "verification": None}]
        sent = "revisão: " + "; ".join(task.revision_instructions)[:200] if task.attempt > 1 else task.objective
        return {"research": result.model_dump(mode="json"), "attempts": attempts, "llm_calls": result.llm_calls,
                "protocol": [
                    _event(state, 1, sender="supervisor", receiver="research", message="research_task",
                           attempt=task.attempt, summary=sent[:240]),
                    _event(state, 2, sender="research", receiver="supervisor", message="research_result",
                           attempt=task.attempt,
                           summary=f"findings={len(result.findings)} tools={[t.tool for t in result.tools_used]} "
                                   f"missing={len(result.missing_information)}")]}

    return research


def make_verification_node(graph: CompiledStateGraph) -> Callable[[SupervisorState], dict]:
    def verification(state: SupervisorState) -> dict:
        research = ResearchResult.model_validate(state["research"])
        task = VerificationTask(query=state["user_query"], attempt=research.attempt, summary=research.summary,
                                evidence=research.evidence, tools_used=research.tools_used,
                                research_uncertainties=research.uncertainties,
                                research_missing=research.missing_information)
        report = run_verification(graph, task)
        attempts = [*state.get("attempts", [])]
        attempts[-1] = {**attempts[-1], "verification": report.model_dump(mode="json")}
        return {"verification": report.model_dump(mode="json"), "attempts": attempts, "protocol": [
            _event(state, 1, sender="supervisor", receiver="verification", message="verification_task",
                   attempt=research.attempt, summary=f"findings={len(research.findings)} evidence={len(research.evidence)}"),
            _event(state, 2, sender="verification", receiver="supervisor", message="verification_report",
                   attempt=research.attempt, summary=str(report.summary()))]}

    return verification


def make_review_node(max_revisions: int) -> Callable[[SupervisorState], dict]:
    def review(state: SupervisorState) -> dict:
        report = VerificationReport.model_validate(state["verification"])
        revise = report.needs_revision and state.get("revision_count", 0) < max_revisions
        decision = "revise" if revise else "accept"
        if report.needs_revision and not revise:
            decision = "accept_with_uncertainty"
        logger.info("supervisor review attempt=%d status=%s decision=%s", report.attempt, report.status, decision)
        return {"decision": decision}

    return review


def route_after_review(state: SupervisorState) -> str:
    return "request_revision" if state.get("decision") == "revise" else "compose"


def request_revision(state: SupervisorState) -> dict:
    task = revision_task(ResearchTask.model_validate(state["task"]), ResearchResult.model_validate(state["research"]),
                         VerificationReport.model_validate(state["verification"]))
    return {"task": task.model_dump(mode="json"), "revision_count": state.get("revision_count", 0) + 1,
            "protocol": [_event(state, 1, sender="supervisor", receiver="research", message="revision_request",
                                attempt=task.attempt,
                                summary=f"{len(task.revision_instructions)} instrução(ões) da verificação")]}


def compose(state: SupervisorState) -> dict:
    attempts = state.get("attempts", [])
    index = choose_attempt(attempts)
    research = ResearchResult.model_validate(attempts[index]["research"])
    raw_report = attempts[index].get("verification")
    report = VerificationReport.model_validate(raw_report) if raw_report else None
    answer = compose_answer(state["user_query"], research, report)
    first = attempts[0]
    meta = {
        "selected_attempt": index + 1, "attempts": len(attempts), "revisions": state.get("revision_count", 0),
        "decision": state.get("decision"),
        "statuses": [a["verification"]["status"] if a.get("verification") else None for a in attempts],
        "answer_changed": research.summary.strip() != first["research"]["summary"].strip(),
        "status": multi_agent_status(research, report),
        "limitations": [*(f"{t.tool}: {t.error_kind}" for t in research.tools_used if not t.ok),
                        *(report.verifier_errors if report else [])],
    }
    return {"final_response": answer, "research": research.model_dump(mode="json"),
            "verification": raw_report, "execution_metadata": {**(state.get("execution_metadata") or {}),
                                                                "multi_agent": meta},
            "protocol": [_event(state, 1, sender="supervisor", receiver="user", message="final_response",
                                attempt=index + 1, summary=f"tentativa {index + 1} de {len(attempts)}; "
                                                           f"status={meta['status']}")]}


def finalize(state: SupervisorState) -> dict:
    """Grava a resposta entregue em ``messages`` (a conversa da thread) e fecha os metadados do turno."""
    meta = dict(state.get("execution_metadata") or {})
    plan = state.get("plan") or {}
    route = plan.get("route")
    if route == "direct":
        single = state.get("single_agent") or {}
        meta |= {"status": single.get("status"), "limitations": single.get("limitations", [])}
    else:
        inner = meta.get("multi_agent", {})
        meta |= {"status": inner.get("status"), "limitations": inner.get("limitations", [])}
    meta |= {"route": route, "plan": plan}
    return {"messages": [AIMessage(content=state.get("final_response", ""), id=f"answer-{state['turn_id']}")],
            "execution_metadata": meta}


# --------------------------------------------------------------------------- montagem


def build_supervisor_graph(
    llm: BaseChatModel,
    tools: Sequence[BaseTool],
    *,
    verifier: VerificationService | None,
    routing: Routing = "auto",
    verify: bool = True,
    max_revisions: int | None = None,
    max_iterations: int = 6,
    prefetch: bool = True,
    history_max_tokens: int = ConversationSettings().context_budget_tokens,
    memory: MemoryProvider | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    settings: GraphSettings | None = None,
    verification_clock=None,
    single_agent_graph: CompiledStateGraph | None = None,
    name: str = "multi_agent_supervisor",
) -> CompiledStateGraph:
    """Monta supervisor + especialistas. ``verify=False`` e ``routing="delegate"`` dão a configuração B da avaliação
    (supervisor + pesquisa); o padrão (``routing="auto"``, ``verify=True``) é a C com o caminho simples ligado."""
    settings = settings or GraphSettings()
    max_revisions = settings.multi_agent_max_revisions if max_revisions is None else max_revisions
    if not 0 <= max_revisions <= 1:
        raise ValueError("max_revisions deve ser 0 ou 1")
    if verify and verifier is None:
        raise ValueError("verify=True exige um verifier")

    graph = StateGraph(SupervisorState)
    graph.add_node("plan", make_plan_node(routing))
    graph.add_node("manage_history", make_history_node(history_max_tokens, memory))
    graph.add_node("assign_research", assign_research)
    graph.add_node("research", make_research_node(build_research_graph(llm, tools, prefetch=prefetch), max_iterations))
    graph.add_node("compose", compose)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "plan")

    targets = ["manage_history"]
    if routing != "delegate":
        single = single_agent_graph or build_react_graph(llm, tools, verifier=verifier, prefetch=prefetch,
                                                         history_max_tokens=history_max_tokens, memory=memory)
        graph.add_node("single_agent", make_single_agent_node(single, max_iterations))
        graph.add_edge("single_agent", "finalize")
        targets.append("single_agent")
    graph.add_conditional_edges("plan", route_after_plan, targets)
    graph.add_edge("manage_history", "assign_research")
    graph.add_edge("assign_research", "research")

    if verify:
        clock = {"now": verification_clock} if verification_clock else {}
        graph.add_node("verification", make_verification_node(build_verification_graph(verifier, settings=settings,
                                                                                         **clock)))
        graph.add_node("review", make_review_node(max_revisions))
        graph.add_node("request_revision", request_revision)
        graph.add_edge("research", "verification")
        graph.add_edge("verification", "review")
        graph.add_conditional_edges("review", route_after_review, ["request_revision", "compose"])
        graph.add_edge("request_revision", "research")
    else:
        graph.add_edge("research", "compose")
    graph.add_edge("compose", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer, name=name)
