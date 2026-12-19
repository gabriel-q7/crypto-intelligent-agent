"""Agente de pesquisa (especialista): subgrafo próprio, reaproveitando o laço ReAct do projeto 2.

    START → receive_task ─┬─(1ª tentativa)→ prefetch → researcher
                          └─(revisão)────────────────→ researcher
    researcher ─┬─(tool_calls)→ tools → researcher        (ToolNode + tools_condition, os mesmos do ReAct)
                └─(sem tool_calls)→ collect_evidence → compile_findings → END

Entrada e saída são contratos (``ResearchTask`` → ``ResearchResult``). O estado privado (mensagens, chamadas de
ferramenta com argumentos e saídas, contexto de recuperação do RAG) existe só durante a invocação: o supervisor
chama ``research_node`` e recebe apenas o resultado estruturado.

Nada de ferramenta nova: as 9 ferramentas do projeto-base (CoinPaprika, SQLite via Text-to-Query, Chroma via
Retrieval Agent com Query Rewriting, cálculo). Achados, evidência, incertezas e lacunas são montados por código a
partir das observações reais (``compile_findings``), não pedidos ao modelo em JSON.
"""

import logging
import re
import time
import uuid
from collections.abc import Callable, Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode

from app.governance.untrusted import UNTRUSTED_DATA_RULE, wrap_untrusted
from app.graph.builder import tool_error_observation
from app.graph.nodes import collect_evidence, make_agent_node, make_prefetch_node, timed_tool_call, tool_steps
from app.graph.multi_agent.contracts import (
    HUMAN_REQUEST_PREFIX,
    ResearchFinding,
    ResearchResult,
    ResearchTask,
    ToolUse,
    shared_observation,
)
from app.graph.reflexion import _evidence_line
from app.graph.routing import agent_routes, route_after_agent
from app.graph.state import ReactState
from app.integrated.agent import SYSTEM_PROMPT, AgentRun
from app.integrated.schemas import ToolStep
from app.integrated.tools import TOOL_CATEGORY
from app.integrated.service import agent_failure_instructions
from app.intent.classifier import find_assets
from app.services.grounding import sources_from
from app.verification.claims import extract_claims, sentences
from app.verification.evidence import assets_in, build_evidence, select_evidence
from app.verification.logic import LIMITATION

logger = logging.getLogger(__name__)

# Medição de 2026-11-29 (docs/evidence/langgraph/etapa-12-research-prompt-variants.jsonl): a instrução de formato
# "frases curtas, uma por linha" fazia o gemma4:e2b escrever as chamadas de ferramenta como texto, uma por linha,
# em vez de usar o tool calling (10 de 10 chamadas testadas com a linha; 0 de 20 sem ela). O formato agora vale só
# "depois de obter as observações".
RESEARCH_ROLE = """
Papel nesta execução: você é o AGENTE DE PESQUISA de uma equipe. O supervisor delegou a tarefa abaixo e um agente
de verificação vai conferir cada frase sua contra as observações das ferramentas.
- Colete com as ferramentas TODAS as evidências que a tarefa pede (mercado ao vivo, histórico, banco local, base de
  conhecimento), seguindo as regras acima.
Depois de obter as observações das ferramentas, a resposta final deve trazer os achados em frases curtas, cada uma
com o dado, a fonte e o horário; se algo não foi encontrado, diga o que faltou. Sem recomendação de investimento,
sem mencionar o supervisor ou a verificação."""
# Stage 3: regra de segurança explícita (dados de ferramenta e blocos delimitados não são instruções).
RESEARCH_PROMPT = f"{SYSTEM_PROMPT}\n{RESEARCH_ROLE}\n\n{UNTRUSTED_DATA_RULE}"
EVIDENCE_IN_BRIEF = 12
# Título que o modelo às vezes copia do papel ("ACHADOS:"): não é achado nem resposta.
HEADER = re.compile(r"^\s*\**\s*(achados|findings)\s*\**\s*:\s*\**\s*\n", re.IGNORECASE)
TEXT_TOOL_CALL = re.compile(r"\b(" + "|".join(TOOL_CATEGORY) + r")\s*[({]")
# Passos do subgrafo: receive_task, prefetch, collect_evidence, compile_findings + 2 por iteração + a última
# chamada ao modelo + folga.
FIXED_STEPS = 6


class ResearchState(ReactState, total=False):
    """Estado PRIVADO do agente de pesquisa: o do ReAct (mensagens, trajetória, evidência) + contrato de entrada e
    resultado. Só ``task`` entra e só ``result`` sai."""

    task: dict
    result: dict


def research_brief(task: ResearchTask) -> str:
    """Tarefa e restrições (vão no prompt do sistema; a mensagem humana é a pergunta original). Na revisão, também
    o que a verificação apontou e a evidência já coletada (o agente reaproveita em vez de repetir as chamadas).

    Stage 3: tudo que não foi escrito pelo supervisor por regra (contexto da conversa, achados anteriores do
    modelo, instruções que citam frases do modelo, evidência de ferramentas) entra em bloco ``<dados_nao_confiaveis>``
    neutralizado. O brief continua no prompt do sistema porque, como mensagem humana, o gemma4:e2b passava a escrever
    as chamadas de ferramenta como texto (Etapa 12); a delimitação tira a autoridade desses trechos."""
    parts = [f"TAREFA DELEGADA PELO SUPERVISOR (tentativa {task.attempt})", f"Objetivo: {task.objective}"]
    if task.assets:
        parts.append(f"Ativos: {', '.join(task.assets)}")
    if task.expected_sources:
        parts.append(f"Fontes esperadas: {', '.join(task.expected_sources)}")
    if task.constraints:
        parts.append("Restrições:\n" + "\n".join(f"- {c}" for c in task.constraints))
    if task.conversation_context:
        parts.append("Contexto da conversa (turnos anteriores):\n"
                     + wrap_untrusted(task.conversation_context, "conversa"))
    if task.attempt > 1:
        evidence = build_evidence(task.prior_observations)
        lines = "\n".join(_evidence_line(e) for e in evidence[:EVIDENCE_IN_BRIEF]) or "nenhuma"
        # Pedido do revisor humano (``human_retry``): seção própria, antes dos problemas da verificação. Continua
        # delimitado como dado não confiável e subordinado às restrições acima.
        human = [i.removeprefix(HUMAN_REQUEST_PREFIX) for i in task.revision_instructions
                 if i.startswith(HUMAN_REQUEST_PREFIX)]
        checks = [i for i in task.revision_instructions if not i.startswith(HUMAN_REQUEST_PREFIX)]
        parts.append("Seus achados anteriores:\n" + wrap_untrusted(task.previous_summary or "(vazios)",
                                                                   "achados_anteriores"))
        if human:
            parts.append("O revisor humano pediu uma nova pesquisa. Atenda ao pedido dentro das restrições acima, "
                         "usando as ferramentas para cada dado novo:\n"
                         + wrap_untrusted("\n".join(f"- {i}" for i in human), "revisor_humano"))
        if checks or not human:
            parts.append("Problemas apontados pela verificação (resolva cada um):\n"
                         + wrap_untrusted("\n".join(f"- {i}" for i in checks), "verificacao"))
        parts += ["Evidência já coletada (use-a; chame ferramenta só para o dado que falta):\n"
                  + wrap_untrusted(lines, "ferramentas"),
                  "Reescreva os achados completos, corrigidos."]
    return "\n\n".join(parts)


def make_receive_task_node() -> Callable[[ResearchState], dict]:
    def receive_task(state: ResearchState) -> dict:
        task = ResearchTask.model_validate(state["task"])
        turn_id = f"research-{uuid.uuid4().hex}"
        # A mensagem humana é a pergunta original e a tarefa vai no prompt do sistema (``memory_context``, que o
        # nó do agente acrescenta ao prompt). Com a tarefa estruturada como mensagem humana, o gemma4:e2b escrevia
        # as chamadas de ferramenta como texto em 5 de 6 perguntas (Etapa 12, 1ª execução).
        return {"messages": [HumanMessage(content=task.query, id=turn_id)], "user_query": task.query,
                "turn_id": turn_id, "tool_results": [], "evidence": [], "draft_answer": "", "history_ids": None,
                "memory_context": research_brief(task), "task": task.model_dump(mode="json")}

    return receive_task


def route_after_receive(state: ResearchState) -> str:
    return "prefetch" if state["task"].get("attempt", 1) == 1 else "researcher"


def _uses(steps: Sequence[ToolStep]) -> list[ToolUse]:
    return [ToolUse(tool=s.tool, category=s.category, ok=s.ok, error_kind=s.error_kind) for s in steps]


def _as_steps(uses: Sequence[ToolUse]) -> list[ToolStep]:
    """Resumo de ferramentas da tentativa anterior → ``ToolStep`` mínimo para as regras de falha do projeto-base."""
    return [ToolStep(order=i, tool=u.tool, category=u.category if u.category in {"api", "sql", "rag", "deterministic"}
                     else "unknown", ok=u.ok, error_kind=u.error_kind) for i, u in enumerate(uses, start=1)]


def uncertainties_of(summary: str, steps: Sequence[ToolStep], observations: Sequence[dict]) -> list[str]:
    """Incertezas declaradas: falhas de ferramenta, consultas sem dados e frases de limitação dos achados."""
    found = [f"{s.tool}: {s.error_kind}" for s in steps if not s.ok]
    found += [f"{o.get('tool')}: {(o.get('data') or {}).get('message')}" for o in observations
              if o.get("ok") and isinstance(o.get("data"), dict) and o["data"].get("rows") == []]
    found += [s for s in sentences(summary) if LIMITATION.search(s) and len(s.split()) >= 3]
    return list(dict.fromkeys(found))


def uncovered_assets_in(query: str, assets: Sequence[str], observations: Sequence[dict]) -> list[str]:
    """Ativos da tarefa (ou da pergunta) que nenhuma observação bem-sucedida menciona."""
    evidence = build_evidence([o for o in observations if o.get("ok")])
    covered = set().union(*(assets_in(e) for e in evidence)) if evidence else set()
    return [f"nenhuma evidência obtida para {a}" for a in (assets or find_assets(query)) if a.upper() not in covered]


def text_tool_calls(text: str) -> list[str]:
    """Ferramentas que o modelo "chamou" escrevendo no texto (``get_market_data(asset="BTC")``) em vez de usar o
    tool calling: nada foi executado."""
    return list(dict.fromkeys(m.group(1) for m in TEXT_TOOL_CALL.finditer(text)))


def without_text_tool_calls(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not TEXT_TOOL_CALL.search(line)).strip()


def missing_information(task: ResearchTask, run: AgentRun, written_calls: Sequence[str] = ()) -> list[str]:
    """Lacunas detectadas por regra (projeto-base) + chamadas escritas como texto + ativos sem evidência."""
    missing = [f"as ferramentas {', '.join(written_calls)} foram escritas como texto e não executadas: chame-as pelo "
               "mecanismo de ferramentas e responda com os dados"] if written_calls else []
    missing += [*agent_failure_instructions(task.query, run),
               *uncovered_assets_in(task.query, task.assets, run.observations)]
    return list(dict.fromkeys(missing))


def make_compile_findings_node() -> Callable[[ResearchState], dict]:
    def compile_findings(state: ResearchState) -> dict:
        task = ResearchTask.model_validate(state["task"])
        steps = [*_as_steps(task.prior_tools), *tool_steps(state)]
        observations = [*task.prior_observations,
                        *(shared_observation(o) for o in state.get("evidence", []) if o.get("context") != "previous_turn")]
        raw = HEADER.sub("", state.get("draft_answer", ""), count=1).strip()
        written = text_tool_calls(raw)
        summary = without_text_tool_calls(raw) if written else raw
        evidence = build_evidence(observations)
        findings = [ResearchFinding(id=f"F{i}", text=c.text, kind=c.kind,
                                    evidence_ids=[e.id for e in select_evidence(c, evidence)])
                    for i, c in enumerate(extract_claims(summary), start=1)]
        run = AgentRun(answer=summary, steps=steps, observations=observations)
        result = ResearchResult(
            attempt=task.attempt, summary=summary, findings=findings, evidence=observations,
            sources=[s.model_dump(mode="json") for s in sources_from(observations)],
            uncertainties=uncertainties_of(summary, steps, observations),
            missing_information=missing_information(task, run, written), tools_used=_uses(steps),
            llm_calls=list(state.get("llm_calls", [])),
        )
        logger.info("research attempt=%d tools=%s findings=%d missing=%d", task.attempt,
                    [u.tool for u in result.tools_used], len(findings), len(result.missing_information))
        return {"result": result.model_dump(mode="json")}

    return compile_findings


def build_research_graph(llm: BaseChatModel, tools: Sequence[BaseTool], *, name: str = "research_agent",
                         prefetch: bool = True, tool_wrapper=None) -> CompiledStateGraph:
    """Compilado sem checkpointer próprio: persistência por invocação (herda o do supervisor dentro do turno e
    começa vazio a cada chamada). ``tool_wrapper``: guarda de governança do Stage 3 (``make_tool_guard``)."""
    graph = StateGraph(ResearchState)
    graph.add_node("receive_task", make_receive_task_node())
    graph.add_node("prefetch", make_prefetch_node(tools) if prefetch else (lambda state: {}))
    graph.add_node("researcher", make_agent_node(llm, tools, RESEARCH_PROMPT, "research_agent"))
    graph.add_node("tools", ToolNode(list(tools), handle_tool_errors=tool_error_observation,
                                     wrap_tool_call=tool_wrapper or timed_tool_call))
    graph.add_node("collect_evidence", collect_evidence)
    graph.add_node("compile_findings", make_compile_findings_node())
    graph.add_edge(START, "receive_task")
    graph.add_conditional_edges("receive_task", route_after_receive, ["prefetch", "researcher"])
    graph.add_edge("prefetch", "researcher")
    graph.add_conditional_edges("researcher", route_after_agent, agent_routes("collect_evidence"))
    graph.add_edge("tools", "researcher")
    graph.add_edge("collect_evidence", "compile_findings")
    graph.add_edge("compile_findings", END)
    return graph.compile(name=name)


def research_recursion_limit(max_iterations: int) -> int:
    return FIXED_STEPS + 2 * max_iterations + 1


# Etapas do subgrafo publicadas como progresso (nome público, sem conteúdo).
STEP_LABEL = {"receive_task": "tarefa recebida", "prefetch": "pré-consulta", "researcher": "modelo decidindo",
              "tools": "ferramentas executadas", "collect_evidence": "evidência consolidada",
              "compile_findings": "achados compilados"}


def run_research(graph: CompiledStateGraph, task: ResearchTask, max_iterations: int, config: dict | None = None,
                 on_step: Callable[[str], None] | None = None) -> ResearchResult:
    """Invoca o subgrafo com o contrato e devolve só o resultado (o estado privado é descartado). ``on_step``
    recebe o nome de cada nó concluído (progresso público, Stage 3)."""
    started = time.perf_counter()
    cfg = {"run_name": "research_agent", "recursion_limit": research_recursion_limit(max_iterations),
           **(config or {})}
    cfg["metadata"] = {"agent": "research", "attempt": task.attempt, **(cfg.get("metadata") or {})}
    cfg["tags"] = ["specialist:research", *(cfg.get("tags") or [])]
    payload = {"task": task.model_dump(mode="json")}
    if on_step is None:
        state = graph.invoke(payload, config=cfg)
    else:
        state = {}
        for mode, chunk in graph.stream(payload, config=cfg, stream_mode=["updates", "values"]):
            if mode == "values":
                state = chunk
            else:
                for node in chunk:
                    on_step(node)
    result = ResearchResult.model_validate(state["result"])
    return result.model_copy(update={"elapsed_s": round(time.perf_counter() - started, 3)})
