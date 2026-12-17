"""Arquitetura alternativa: Reflexion (Etapa 5), em grafo separado do ReAct.

    START → manage_history → [prefetch] → generate_initial_answer ⇄ tools → collect_evidence → verify_answer
    verify_answer ─┬─(1ª resposta, ou revisão ainda não verificada e ciclos restantes)→ reflect
                   └─(limite de ciclos ou revisão verificada)→ evaluate_final_answer
    reflect ─┬─(há problemas)→ revise_answer ⇄ tools → collect_evidence → verify_answer
             └─(nada a corrigir)→ evaluate_final_answer
    evaluate_final_answer → finalize → END

Diferença para o ReAct (``app/graph/builder.py``): lá a correção só acontece quando a verificação reprova, com as
instruções fixas da política do projeto-base. Aqui toda resposta inicial passa por uma **reflexão estruturada**:

1. achados determinísticos, sempre presentes: afirmações contraditas/não sustentadas e achados lógicos do
   ``VerificationService`` (NLI + coerência do projeto-base, sem reimplementação) e falhas do agente detectadas
   por regra (``agent_failure_instructions``);
2. crítica do modelo em JSON (``ReflectionOutput``) sobre o que a verificação não cobre (pergunta respondida só em
   parte, dado sem fonte/horário, falta de dado que uma ferramenta traria). A saída é validada contra a evidência
   real e a resposta (``ground_llm_issues``): ids de evidência inexistentes são descartados, "contradito" sem
   evidência vira "não sustentado", ferramenta desconhecida é anulada, repetição de achado conhecido e "sem fonte"
   quando fonte e horário já estão na resposta são descartados (medição real de 2026-11-28: sem esses filtros, 5 de
   5 respostas eram revisadas, 4 por crítica sem fundamento).

A revisão (``revise_answer``) é o mesmo nó do agente, com as ferramentas vinculadas, e recebe a reflexão como
mensagem interna: pode buscar um dado que falta, mas a evidência só vem de ferramentas. ``evaluate_final_answer``
escolhe, entre as respostas verificadas, a não vazia de melhor status (empate → a mais recente): uma revisão pior que
a resposta inicial não é entregue. Ciclos limitados por ``max_reflections`` (padrão 1, valor de ``GraphSettings()`` lido na importação: a variável
``GRAPH_REFLEXION_MAX_REFLECTIONS`` só vale se quem monta o grafo passar o valor).
"""

import logging
import re
import time
from difflib import SequenceMatcher
from collections.abc import Callable, Mapping, Sequence
from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import JsonOutputParser
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.config import ConversationSettings, GraphSettings
from app.graph.builder import tool_error_observation
from app.graph.memory import MemoryProvider, internal_message
from app.graph.nodes import (
    as_agent_run,
    collect_evidence,
    finalize,
    make_agent_node,
    make_history_node,
    make_prefetch_node,
    previous_context,
    timed_tool_call,
    verification_of,
)
from app.graph.routing import agent_routes, route_after_agent
from app.graph.run import GraphRun, graph_config, run_react
from app.graph.state import LLMCall, ReactState
from app.integrated.agent import SYSTEM_PROMPT
from app.integrated.service import agent_failure_instructions
from app.services.llm import with_transient_retry
from app.verification.evidence import build_evidence
from app.verification.schemas import EvidenceItem, VerificationResult
from app.verification.service import VerificationService

logger = logging.getLogger(__name__)

ARCHITECTURE = "reflexion"
DEFAULT_MAX_REFLECTIONS = GraphSettings().reflexion_max_reflections
# Ordem de preferência entre respostas candidatas (``evaluate_final_answer``).
STATUS_RANK = {"verified": 4, "partially_verified": 3, "unsupported": 2, "contradicted": 1, "verification_failed": 0}
IssueKind = Literal["contradicted", "unsupported", "logic", "agent_failure", "incomplete", "missing_source",
                    "needs_data"]
LLM_KINDS = {"incomplete", "missing_source", "unsupported", "contradicted", "logic", "needs_data"}
MAX_LLM_ISSUES = 3
MAX_EVIDENCE_IN_PROMPT = 10
TEXT_MAX_CHARS = 400
# Crítica do modelo que repete um achado já conhecido (verificador/regra) não é problema novo.
DUPLICATE_RATIO = 0.6
# Horário de coleta citado na resposta ("21:32", "21h32", "2026-11-28", "28/11/2026").
TIMESTAMP = re.compile(r"\d{1,2}[:h]\d{2}|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}")
MARKET_EVIDENCE = {"api", "sql"}


class ReflexionState(ReactState, total=False):
    """Estado do ReAct + o que é próprio do Reflexion (zerado a cada turno por ``REFLEXION_TURN_FIELDS``).

    - ``reflections``: um registro por ciclo (problemas, origem, decisão de revisar, erros da crítica).
    - ``candidates``: cada resposta verificada no turno (texto + ``VerificationResult``), na ordem.
    ``correction_attempts`` / ``original_answer`` / ``original_status`` (do ``ReactState``) contam as revisões e
    guardam a resposta inicial, para o ``finalize`` do ReAct ser reaproveitado sem mudança.
    """

    reflections: list[dict]
    candidates: list[dict]


REFLEXION_TURN_FIELDS = {"reflections": [], "candidates": []}


# --------------------------------------------------------------------------- reflexão estruturada


def _clip(value):
    if isinstance(value, str) and len(value) > TEXT_MAX_CHARS:
        return value[:TEXT_MAX_CHARS - 1].rstrip() + "…"
    return value


class LLMIssue(BaseModel):
    kind: str = "incomplete"
    problem: str
    evidence_ids: list[str] = []
    fix: str = ""
    tool: str | None = None

    @field_validator("problem", "fix", mode="before")
    @classmethod
    def _text(cls, value):
        # Como na coerência (Fase 5): texto longo é cortado, não derruba a crítica inteira.
        return _clip(value or "")

    @field_validator("evidence_ids", mode="before")
    @classmethod
    def _ids(cls, value):
        if value is None:
            return []
        return [value] if isinstance(value, str) else [str(v) for v in value]


class ReflectionOutput(BaseModel):
    """Saída JSON da crítica do modelo."""

    issues: list[LLMIssue] = []


class ReflectionIssue(BaseModel):
    """Problema concreto da resposta, com a origem: verificador, regra do projeto-base ou crítica do modelo."""

    kind: IssueKind
    origin: Literal["verifier", "rule", "reflection"]
    problem: str
    fix: str = ""
    evidence_ids: list[str] = []
    tool: str | None = None


REFLECTION_PROMPT = """Você revisa criticamente a resposta de um assistente de criptoativos antes da versão final.
Você recebe a pergunta, a resposta, os problemas que a verificação automática JÁ encontrou e as evidências (observações
reais das ferramentas, com id, fonte e horário). Aponte no máximo 3 problemas NOVOS e concretos, que a verificação não
listou:
- "incomplete": uma parte da pergunta não foi respondida;
- "missing_source": dado de mercado citado sem fonte ou sem horário;
- "unsupported": afirmação que nenhuma evidência sustenta;
- "contradicted": afirmação que contradiz uma evidência (cite o id da evidência);
- "logic": conclusão que não decorre dos dados apresentados;
- "needs_data": falta um dado indispensável que uma das ferramentas disponíveis pode trazer (indique a ferramenta).
Use só as evidências fornecidas; não invente valores. Não aponte estilo, tamanho nem preferências. Se não houver
problema novo, devolva lista vazia.
Responda SOMENTE com JSON: {"issues": [{"kind": "...", "problem": "...", "evidence_ids": ["E1"], "fix": "...", "tool": null}]}"""


def deterministic_issues(question: str, state: ReactState, verification: VerificationResult | None,
                         tool_names: set[str]) -> list[ReflectionIssue]:
    """Achados que não dependem do modelo: falhas do agente por regra + resultado da verificação.

    Achados lógicos de severidade ``warning`` não entram (mesma política do ReAct: aviso não pede correção); eles
    vão ao prompt da crítica como contexto (``verifier_warnings``)."""
    issues = [ReflectionIssue(kind="agent_failure", origin="rule", problem=text,
                              tool=next((t for t in sorted(tool_names) if t in text), None))
              for text in agent_failure_instructions(question, as_agent_run(state))]
    if verification is None:
        return issues
    for c in verification.claims:
        if c.label == "contradiction":
            issues.append(ReflectionIssue(
                kind="contradicted", origin="verifier", evidence_ids=c.evidence_ids,
                problem=f"\"{c.claim.text}\" contradiz a evidência ({c.rationale})",
                fix="corrija com o valor da evidência citada ou remova a afirmação"))
        elif c.label == "neutral":
            issues.append(ReflectionIssue(
                kind="unsupported", origin="verifier", evidence_ids=c.evidence_ids,
                problem=f"\"{c.claim.text}\" não é sustentado pelas ferramentas desta conversa ({c.rationale})",
                fix="remova, apresente como não confirmado ou, se o dado for indispensável, consulte uma ferramenta"))
    for f in verification.logical_findings:
        if f.severity == "error":
            issues.append(ReflectionIssue(kind="logic", origin="verifier", problem=f"{f.kind}: {f.description}",
                                          fix="corrija o raciocínio"))
    return issues


def verifier_warnings(verification: VerificationResult | None) -> list[str]:
    return [f"{f.kind}: {f.description}" for f in (verification.logical_findings if verification else [])
            if f.severity != "error"]


def _is_duplicate(problem: str, known: Sequence[str]) -> bool:
    text = problem.lower()
    return any(SequenceMatcher(None, text, k.lower()).ratio() >= DUPLICATE_RATIO or text in k.lower() for k in known)


def _source_is_cited(answer: str, refs: Sequence[str], evidence: Mapping[str, EvidenceItem]) -> bool:
    """A resposta já cita o provedor de toda evidência de mercado em questão e um horário?"""
    market = [evidence[i] for i in refs if evidence[i].kind in MARKET_EVIDENCE] or [
        e for e in evidence.values() if e.kind in MARKET_EVIDENCE]
    providers = {(e.provider or "").split(" ")[0].lower() for e in market} - {""}
    text = answer.lower()
    return bool(providers) and all(p in text for p in providers) and bool(TIMESTAMP.search(answer))


EMPTY_GROUNDING_STATS = {"dropped_evidence_refs": 0, "invalid_tools": 0, "downgraded_contradictions": 0,
                         "duplicates": 0, "unfounded_missing_source": 0}


def ground_llm_issues(
    output: ReflectionOutput,
    evidence: Mapping[str, EvidenceItem],
    tool_names: set[str],
    answer: str = "",
    known: Sequence[str] = (),
) -> tuple[list[ReflectionIssue], dict[str, int]]:
    """Valida a crítica do modelo contra a evidência real e a própria resposta. Nada do que o modelo cita vira
    evidência por si só: ids inexistentes saem, contradição sem evidência vira falta de sustentação, ferramenta
    desconhecida é anulada, repetição de achado conhecido e "sem fonte" com fonte e horário já citados são
    descartados."""
    issues, stats = [], dict(EMPTY_GROUNDING_STATS)
    for raw in output.issues[:MAX_LLM_ISSUES]:
        if not raw.problem.strip():
            continue
        if _is_duplicate(raw.problem, known):
            stats["duplicates"] += 1
            continue
        refs = [i for i in raw.evidence_ids if i in evidence]
        stats["dropped_evidence_refs"] += len(raw.evidence_ids) - len(refs)
        kind = raw.kind if raw.kind in LLM_KINDS else "incomplete"
        if kind == "missing_source" and _source_is_cited(answer, refs, evidence):
            stats["unfounded_missing_source"] += 1
            continue
        if kind == "contradicted" and not refs:  # contradição exige evidência; sem ela é falta de sustentação
            kind = "unsupported"
            stats["downgraded_contradictions"] += 1
        tool = raw.tool if raw.tool in tool_names else None
        if raw.tool and tool is None:
            stats["invalid_tools"] += 1
        issues.append(ReflectionIssue(kind=kind, origin="reflection", problem=raw.problem, fix=raw.fix,
                                      evidence_ids=refs, tool=tool))
    return issues, stats


def _evidence_line(item: EvidenceItem, limit: int = 300) -> str:
    when = item.retrieved_at or item.source_updated_at
    origin = ", ".join(x for x in (item.provider, f"coletado em {when.isoformat()}" if when else None) if x)
    return f"[{item.id}] {item.tool}{f' ({origin})' if origin else ''}: {item.text[:limit]}"


def reflection_input(question: str, answer: str, issues: Sequence[ReflectionIssue], evidence: Sequence[EvidenceItem],
                     tool_names: set[str], previous_question: str | None, warnings: Sequence[str] = ()) -> str:
    known = "\n".join([*(f"- [{i.kind}] {i.problem}" for i in issues), *(f"- [aviso] {w}" for w in warnings)]) or "- nenhum"
    items = "\n".join(_evidence_line(e) for e in evidence[:MAX_EVIDENCE_IN_PROMPT]) or "nenhuma evidência"
    context = f"PERGUNTA ANTERIOR DA CONVERSA: {previous_question}\n\n" if previous_question else ""
    return (f"{context}PERGUNTA: {question}\n\nRESPOSTA:\n{answer or '(vazia)'}\n\n"
            f"PROBLEMAS JÁ ENCONTRADOS PELA VERIFICAÇÃO (não repita):\n{known}\n\n"
            f"EVIDÊNCIAS:\n{items}\n\nFERRAMENTAS DISPONÍVEIS: {', '.join(sorted(tool_names))}")


KIND_LABEL = {"contradicted": "contradito", "unsupported": "não sustentado", "logic": "lógica",
              "agent_failure": "falha do agente", "incomplete": "incompleto", "missing_source": "sem fonte/horário",
              "needs_data": "falta dado"}


def reflection_feedback(issues: Sequence[ReflectionIssue], evidence: Mapping[str, EvidenceItem], cycle: int) -> str:
    """Mensagem que leva a reflexão à revisão: cada problema com a evidência real citada (fonte e horário)."""
    lines = []
    for n, issue in enumerate(issues, start=1):
        line = f"{n}. [{KIND_LABEL[issue.kind]}] {issue.problem}"
        cited = [_evidence_line(evidence[i], 250) for i in issue.evidence_ids if i in evidence]
        if cited:
            line += "\n   Evidência: " + " | ".join(cited)
        if issue.fix:
            line += f"\n   Ação: {issue.fix}"
        if issue.tool:
            line += f" (ferramenta: {issue.tool})"
        lines.append(line)
    return (
        f"Reflexão sobre a sua resposta anterior (ciclo {cycle}). Problemas concretos encontrados:\n"
        + "\n".join(lines)
        + "\n\nReescreva a resposta final resolvendo cada problema:\n"
        "- afirmação contradita: corrija com o valor da evidência citada ou remova;\n"
        "- afirmação não sustentada: remova, apresente como não confirmada ou, se o dado for indispensável, chame a "
        "ferramenta indicada;\n"
        "- parte não respondida ou dado faltante: responda usando as ferramentas disponíveis;\n"
        "- use só observações de ferramentas desta conversa; não invente preços, registros históricos nem trechos de "
        "documentos; mantenha a fonte e o horário de cada dado;\n"
        "- não mencione esta revisão na resposta."
    )


# --------------------------------------------------------------------------- nós


def make_verify_answer_node(verifier: VerificationService) -> Callable[[ReflexionState], dict]:
    """Nó ``verify_answer``: verificação do projeto-base sobre a resposta atual; cada resposta vira candidata."""

    def verify_answer(state: ReflexionState) -> dict:
        answer = state.get("draft_answer", "")
        result = verifier.verify(state["user_query"], answer, list(state.get("evidence", [])))
        data = result.model_dump(mode="json")
        return {"verification_result": data,
                "candidates": [*state.get("candidates", []), {"answer": answer, "verification": data}]}

    return verify_answer


def make_reflect_node(llm: BaseChatModel, tools: Sequence[BaseTool]) -> Callable[[ReflexionState], dict]:
    """Nó ``reflect``: reflexão estruturada (achados determinísticos + crítica do modelo validada)."""
    tool_names = {t.name for t in tools}
    model = with_transient_retry(llm)

    def reflect(state: ReflexionState) -> dict:
        question, answer = state["user_query"], state.get("draft_answer", "")
        verification = verification_of(state)
        evidence = build_evidence(list(state.get("evidence", [])))  # mesmos ids (E1, E2…) que o verificador usa
        by_id = {e.id: e for e in evidence}
        issues = deterministic_issues(question, state, verification, tool_names)
        warnings = verifier_warnings(verification)
        previous = next((m for m in reversed(previous_context(state)) if isinstance(m, HumanMessage)), None)

        started, usage, error = time.perf_counter(), {}, None
        stats = dict(EMPTY_GROUNDING_STATS)
        try:
            response = model.invoke([SystemMessage(content=REFLECTION_PROMPT), HumanMessage(content=reflection_input(
                question, answer, issues, evidence, tool_names, previous.content if previous else None, warnings))])
            usage = getattr(response, "usage_metadata", None) or {}
            llm_issues, stats = ground_llm_issues(
                ReflectionOutput.model_validate(JsonOutputParser().invoke(response)), by_id, tool_names, answer,
                [*(i.problem for i in issues), *warnings])
            issues += llm_issues
        except (ValidationError, ValueError) as exc:  # saída inválida: segue só com os achados determinísticos
            error = f"reflexão inválida: {str(exc)[:160]}"
        except Exception as exc:  # noqa: BLE001 - Ollama fora do ar etc.
            error = f"reflexão indisponível: {type(exc).__name__}: {str(exc)[:120]}"
        call: LLMCall = {"node": "reflect", "latency_s": round(time.perf_counter() - started, 3), "tool_calls": [],
                         "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens")}

        cycle = len(state.get("reflections", [])) + 1
        record = {"cycle": cycle, "answer_status": verification.status if verification else None,
                  "issues": [i.model_dump() for i in issues], "revise": bool(issues), "llm_error": error, **stats}
        logger.info("graph reflect cycle=%d issues=%d (%s) error=%s", cycle, len(issues),
                    ",".join(f"{i.origin}:{i.kind}" for i in issues), error)
        update: dict = {"reflections": [*state.get("reflections", []), record], "llm_calls": [call]}
        if issues:
            update |= {
                "messages": [internal_message(reflection_feedback(issues, by_id, cycle), "reflection")],
                "correction_attempts": state.get("correction_attempts", 0) + 1,
            }
            if not state.get("correction_attempts"):  # resposta inicial: o finalize compara com ela
                update |= {"original_answer": answer, "original_status": verification.status if verification else None}
        return update

    return reflect


def evaluate_final_answer(state: ReflexionState) -> dict:
    """Nó ``evaluate_final_answer``: escolhe a melhor resposta verificada do turno (não vazia; melhor status; empate →
    a mais recente)
    e registra o efeito da reflexão. O ``finalize`` do ReAct aplica depois a resposta cautelosa e os ajustes."""
    candidates = state.get("candidates", [])
    reflections = state.get("reflections", [])
    if not candidates:
        return {}
    # Resposta vazia é falha do agente (sem afirmações ela sai "verified"): perde para qualquer resposta com
    # conteúdo, que o ``finalize`` ainda torna cautelosa se não passou (caso real "out-of-sources", 2026-11-28).
    index = max(range(len(candidates)), key=lambda i: (bool(candidates[i]["answer"].strip()),
                                                       STATUS_RANK.get(candidates[i]["verification"]["status"], 0), i))
    chosen = candidates[index]
    issues = [i for r in reflections for i in r["issues"]]
    summary = {
        "reflections": len(reflections),
        "revisions": len(candidates) - 1,
        "selected": "initial" if index == 0 else f"revision_{index}",
        "statuses": [c["verification"]["status"] for c in candidates],
        "issues": len(issues),
        "issues_by_origin": {o: sum(i["origin"] == o for i in issues) for o in ("verifier", "rule", "reflection")},
        "issue_kinds": sorted({i["kind"] for i in issues}),
        "answer_changed": chosen["answer"].strip() != candidates[0]["answer"].strip(),
        "llm_errors": [r["llm_error"] for r in reflections if r.get("llm_error")],
    }
    logger.info("graph reflexion selected=%s statuses=%s", summary["selected"], summary["statuses"])
    return {"draft_answer": chosen["answer"], "verification_result": chosen["verification"],
            "execution_metadata": {**(state.get("execution_metadata") or {}), "reflexion": summary}}


# --------------------------------------------------------------------------- roteamento


def make_route_after_verify(max_reflections: int) -> Callable[[ReflexionState], str]:
    """Reflete sobre a resposta inicial sempre; depois de uma revisão, só se ela não passou e houver ciclo restante."""

    def route_after_verify(state: ReflexionState) -> str:
        done = len(state.get("reflections", []))
        if done >= max_reflections:
            return "evaluate_final_answer"
        if done == 0:
            return "reflect"
        verification = verification_of(state)
        return "evaluate_final_answer" if verification and verification.status == "verified" else "reflect"

    return route_after_verify


def route_after_reflect(state: ReflexionState) -> str:
    reflections = state.get("reflections", [])
    return "revise_answer" if reflections and reflections[-1]["revise"] else "evaluate_final_answer"


def route_after_tools(state: ReflexionState) -> str:
    """O ``ToolNode`` devolve ao nó que pediu a ferramenta: resposta inicial ou revisão."""
    return "revise_answer" if state.get("correction_attempts") else "generate_initial_answer"


# --------------------------------------------------------------------------- montagem e execução


def build_reflexion_graph(
    llm: BaseChatModel,
    tools: Sequence[BaseTool],
    *,
    verifier: VerificationService,
    reflection_llm: BaseChatModel,
    max_reflections: int = DEFAULT_MAX_REFLECTIONS,
    prefetch: bool = False,
    history_max_tokens: int = ConversationSettings().context_budget_tokens,
    memory: MemoryProvider | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    system_prompt: str = SYSTEM_PROMPT,
    name: str = "reflexion_graph",
) -> CompiledStateGraph:
    """``llm``: modelo com tool calling (o mesmo do ReAct); ``reflection_llm``: modelo em modo JSON (o mesmo da
    verificação). Ferramentas, prompt, histórico, pré-consulta, evidência, verificação e ``finalize`` são os do
    ReAct: só o raciocínio muda."""
    if max_reflections < 0:
        raise ValueError("max_reflections deve ser >= 0")
    graph = StateGraph(ReflexionState)
    graph.add_node("manage_history", make_history_node(history_max_tokens, memory))
    graph.add_node("generate_initial_answer", make_agent_node(llm, tools, system_prompt, "generate_initial_answer"))
    graph.add_node("revise_answer", make_agent_node(llm, tools, system_prompt, "revise_answer"))
    graph.add_node("tools", ToolNode(list(tools), handle_tool_errors=tool_error_observation,
                                     wrap_tool_call=timed_tool_call))
    graph.add_node("collect_evidence", collect_evidence)
    graph.add_node("verify_answer", make_verify_answer_node(verifier))
    graph.add_node("reflect", make_reflect_node(reflection_llm, tools))
    graph.add_node("evaluate_final_answer", evaluate_final_answer)
    graph.add_node("finalize", finalize)

    graph.add_edge(START, "manage_history")
    if prefetch:
        graph.add_node("prefetch", make_prefetch_node(tools))
        graph.add_edge("manage_history", "prefetch")
        graph.add_edge("prefetch", "generate_initial_answer")
    else:
        graph.add_edge("manage_history", "generate_initial_answer")
    for agent in ("generate_initial_answer", "revise_answer"):
        graph.add_conditional_edges(agent, route_after_agent, agent_routes("collect_evidence"))
    graph.add_conditional_edges("tools", route_after_tools, ["generate_initial_answer", "revise_answer"])
    graph.add_edge("collect_evidence", "verify_answer")
    graph.add_conditional_edges("verify_answer", make_route_after_verify(max_reflections),
                                ["reflect", "evaluate_final_answer"])
    graph.add_conditional_edges("reflect", route_after_reflect, ["revise_answer", "evaluate_final_answer"])
    graph.add_edge("evaluate_final_answer", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer, name=name)


def reflexion_config(
    max_iterations: int,
    thread_id: str | None = None,
    *,
    max_reflections: int = DEFAULT_MAX_REFLECTIONS,
    **metadata,
) -> RunnableConfig:
    """Mesmo limite de passos do ReAct com ``max_reflections`` no lugar das correções (``reflect`` ocupa o lugar de
    ``revise_response``), mais 1 para ``evaluate_final_answer``."""
    config = graph_config(max_iterations, thread_id, max_corrections=max_reflections, architecture=ARCHITECTURE,
                          max_reflections=max_reflections, **metadata)
    config["recursion_limit"] += 1
    return config


def run_reflexion(
    graph: CompiledStateGraph,
    question: str,
    history: Sequence[BaseMessage] = (),
    config: RunnableConfig | None = None,
    session_id: str | None = None,
) -> GraphRun:
    """Um turno do Reflexion (mesma leitura de resultado do ReAct; resumo da reflexão em ``metadata["reflexion"]``).
    Com checkpointer, use a thread própria da arquitetura: ``thread_id_for(sessão, "reflexion")``."""
    return run_react(graph, question, history, config, session_id, turn_extra=REFLEXION_TURN_FIELDS)
