"""Nós do grafo ReAct. Cada nó é uma função ``estado -> atualização parcial``, testável isoladamente.

Nenhuma regra de negócio nova: ferramentas, prompt, pré-consulta de comparações, verificação, feedback de
correção, resposta cautelosa e ajustes finais são os do projeto-base (``app/integrated``, ``app/verification``).
O que muda é que cada etapa virou um nó e cada decisão, uma aresta.
"""

import logging
import time
from collections.abc import Callable, Mapping, Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool

from app.graph.memory import MemoryProvider, clean_history, internal_message, select_history, text_of
from app.graph.state import LLMCall, ReactState
from app.integrated.agent import SYSTEM_PROMPT, AgentRun, _text, prefetch_messages, trajectory
from app.integrated.schemas import ToolStep
from app.integrated.history import MemoryContext
from app.integrated.service import (
    comparison_calls,
    comparison_instruction,
    correction_feedback,
    deliverable_answer,
    network_comparison,
    reply_status,
    settle_correction,
)
from app.services.grounding import parse_observation
from app.verification.schemas import VerificationResult
from app.verification.service import VerificationService

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- leitura do estado


def turn_start(state: ReactState) -> int:
    """Índice da ``HumanMessage`` da pergunta do turno (``turn_id``); 0 se não houver."""
    turn_id = state.get("turn_id")
    return next((i for i, m in enumerate(state.get("messages", [])) if turn_id and m.id == turn_id), 0)


def turn_messages(state: ReactState) -> list[BaseMessage]:
    """Mensagens do turno atual: da ``HumanMessage`` da pergunta (``turn_id``) em diante."""
    return state.get("messages", [])[turn_start(state):]


def previous_context(state: ReactState) -> list[BaseMessage]:
    """Mensagens de turnos anteriores que o modelo vê neste turno (filtradas e recortadas por ``manage_history``)."""
    ids = state.get("history_ids")
    previous = state.get("messages", [])[:turn_start(state)]
    if ids is None:  # grafo sem gestão de histórico: tudo
        return list(previous)
    keep = set(ids)
    return [m for m in clean_history(previous) if m.id in keep]


def context_messages(state: ReactState) -> list[BaseMessage]:
    """O que vai ao modelo (além do prompt do sistema): histórico selecionado + turno atual inteiro."""
    return [*previous_context(state), *turn_messages(state)]


def tool_steps(state: ReactState) -> list[ToolStep]:
    return [ToolStep.model_validate({k: v for k, v in r.items() if k in ToolStep.model_fields})
            for r in state.get("tool_results", [])]


def verification_of(state: ReactState) -> VerificationResult | None:
    data = state.get("verification_result")
    return VerificationResult.model_validate(data) if data else None


def as_agent_run(state: ReactState) -> AgentRun:
    """Visão do estado no formato das heurísticas do projeto-base (``skipped_*``, ``correction_feedback``)."""
    return AgentRun(answer=state.get("draft_answer", ""), steps=tool_steps(state),
                    observations=list(state.get("evidence", [])))


# --------------------------------------------------------------------------- nós


def make_history_node(max_tokens: int, memory: MemoryProvider | None = None) -> Callable[[ReactState], dict]:
    """Nó ``manage_history``: escolhe os turnos anteriores que cabem no orçamento e monta o contexto de memória
    (resumo + Mem0 do projeto-base). Não apaga nada do checkpoint."""

    def manage_history(state: ReactState) -> dict:
        previous = state.get("messages", [])[:turn_start(state)]
        selection = select_history(previous, max_tokens)
        context = MemoryContext()
        session_id = state.get("session_id")
        if memory is not None and session_id:
            include_summary = selection.stats["dropped_turns"] > 0 or not previous
            context = memory(session_id, state["user_query"], exclude_text=text_of(selection.messages),
                             include_summary=include_summary)
        stats = {**selection.stats, "memory_refs": context.memory_refs, "summary_injected": context.has_summary,
                 "memory_note": context.note}
        logger.info("graph history kept_turns=%d/%d tokens~%d memories=%d summary=%s", selection.kept_turns,
                    selection.previous_turns, selection.tokens, len(context.memory_refs), context.has_summary)
        return {"history_ids": [m.id for m in selection.messages], "memory_context": context.text,
                "execution_metadata": {"history": stats}}

    return manage_history


def make_prefetch_node(tools: Sequence[BaseTool]) -> Callable[[ReactState], dict]:
    """Nó ``prefetch``: em comparação entre redes, o código consulta base, perfil e mercado antes do modelo.

    Mesma regra do projeto-base (Fase 5, seção 5.11: o modelo de 2B ignorava o roteamento nesse caso). Para as
    demais perguntas não faz nada: a ordem das ferramentas continua com o modelo.
    """
    by_name: Mapping[str, BaseTool] = {t.name: t for t in tools}

    def prefetch(state: ReactState) -> dict:
        message = state["user_query"]
        assets = network_comparison(message)
        if not assets:
            return {}
        messages = prefetch_messages(by_name, comparison_calls(message, assets))
        if not messages:
            return {}
        logger.info("graph prefetch assets=%s tools=%d", assets, len(messages) - 1)
        return {"messages": [*messages, internal_message(comparison_instruction(assets), "prefetch_instruction")]}

    return prefetch


def make_agent_node(
    llm: BaseChatModel, tools: Sequence[BaseTool], system_prompt: str = SYSTEM_PROMPT, node_name: str = "agent"
) -> Callable[[ReactState], dict]:
    """Nó ``agent``: chama o modelo com as ferramentas vinculadas e devolve a ``AIMessage``.

    Se a mensagem tiver ``tool_calls``, ``tools_condition`` leva ao ``ToolNode``; senão, à coleta de evidência.
    O modelo com ferramentas é vinculado uma vez, na montagem do grafo, e reaproveitado entre requisições.
    ``node_name`` identifica a chamada em ``llm_calls`` (o Reflexion usa o mesmo nó como resposta inicial e revisão).
    """
    model = llm.bind_tools(list(tools))

    def agent(state: ReactState) -> dict:
        started = time.perf_counter()
        memory = state.get("memory_context")
        system = SystemMessage(content=f"{system_prompt}\n\n{memory}" if memory else system_prompt)
        response = model.invoke([system, *context_messages(state)])
        usage = getattr(response, "usage_metadata", None) or {}
        call: LLMCall = {
            "node": node_name,
            "latency_s": round(time.perf_counter() - started, 3),
            "tool_calls": [c["name"] for c in getattr(response, "tool_calls", None) or []],
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
        }
        logger.info("graph %s tool_calls=%s latency_s=%.2f", node_name, call["tool_calls"], call["latency_s"])
        return {"messages": [response], "llm_calls": [call]}

    return agent


def timed_tool_call(request, execute):
    """``wrap_tool_call`` do ``ToolNode``: mede a latência de cada ferramenta (``response_metadata.latency_s``)."""
    started = time.perf_counter()
    result = execute(request)
    if isinstance(result, ToolMessage):
        result.response_metadata = {**result.response_metadata, "latency_s": round(time.perf_counter() - started, 3)}
    return result


def collect_evidence(state: ReactState) -> dict:
    """Nó ``collect_evidence``: consolida trajetória, observações e resposta atual do turno inteiro
    (pré-consulta, laço ReAct e, se houve, a correção).

    A evidência da verificação é o que o modelo viu: observações do turno + observações de turnos anteriores que
    ficaram no contexto após o recorte (decisão de 2026-11-28). Estas mantêm o horário de coleta original e ganham
    ``"context": "previous_turn"``; a trajetória (``tool_results``) continua só com as chamadas deste turno.
    """
    messages = turn_messages(state)
    steps, observations = trajectory(messages)
    latencies = [m.response_metadata.get("latency_s") for m in messages if isinstance(m, ToolMessage)]
    results = [{**s.model_dump(mode="json"), "latency_s": lat} for s, lat in zip(steps, latencies, strict=True)]
    previous = [{**obs, "context": "previous_turn"} for m in previous_context(state) if isinstance(m, ToolMessage)
                if (obs := parse_observation(_text(m.content)))]
    final = next((m for m in reversed(messages) if isinstance(m, AIMessage) and not m.tool_calls), None)
    return {"tool_results": results, "evidence": [*previous, *observations],
            "draft_answer": _text(final.content).strip() if final else ""}


def make_verify_node(verifier: VerificationService) -> Callable[[ReactState], dict]:
    """Nó ``verify_response``: NLI por afirmação + coerência lógica contra as observações reais (projeto-base)."""

    def verify_response(state: ReactState) -> dict:
        result = verifier.verify(state["user_query"], state.get("draft_answer", ""), list(state.get("evidence", [])))
        return {"verification_result": result.model_dump(mode="json")}

    return verify_response


def revise_response(state: ReactState) -> dict:
    """Nó ``revise_response``: feedback estruturado (verificação + falhas do agente) como nova mensagem; o agente
    reescreve a partir das próprias observações, sem repetir as chamadas."""
    verification = verification_of(state)
    feedback = correction_feedback(state["user_query"], as_agent_run(state), verification)
    return {
        "messages": [internal_message(feedback, "correction_feedback")],
        "correction_attempts": state.get("correction_attempts", 0) + 1,
        "original_answer": state.get("draft_answer", ""),
        "original_status": verification.status,
    }


def delivered_message(state: ReactState, answer: str) -> list[AIMessage]:
    """A resposta entregue substitui, no estado, o texto bruto da última resposta do modelo (mesmo ``id``): nos
    turnos seguintes o modelo vê o que o usuário recebeu (resposta cautelosa, avisos), não o rascunho."""
    final = next((m for m in reversed(turn_messages(state)) if isinstance(m, AIMessage) and not m.tool_calls), None)
    if final is None or _text(final.content) == answer:
        return []
    return [final.model_copy(update={"content": answer})]


def finalize(state: ReactState) -> dict:
    """Nó ``finalize``: resposta cautelosa se a correção não passou, ajustes garantidos por código, status."""
    answer = state.get("draft_answer", "")
    verification = verification_of(state)
    steps = tool_steps(state)
    metadata = dict(state.get("execution_metadata") or {})
    if verification is None:  # grafo sem verificação
        return {"final_response": answer, "messages": delivered_message(state, answer),
                "execution_metadata": {**metadata, "status": None, "limitations": []}}
    if state.get("correction_attempts"):
        answer, verification = settle_correction(answer, verification, state.get("original_status") or "")
    answer = deliverable_answer(state["user_query"], answer, verification)
    limitations = [f"{s.tool}: {s.error_kind} — {s.error_message}" for s in steps if not s.ok]
    limitations += verification.verifier_errors
    if note := (metadata.get("history") or {}).get("memory_note"):
        limitations.append(note)
    return {
        "final_response": answer,
        "messages": delivered_message(state, answer),
        "verification_result": verification.model_dump(mode="json"),
        "execution_metadata": {**metadata, "status": reply_status(steps, verification),
                               "limitations": list(dict.fromkeys(limitations))},
    }
