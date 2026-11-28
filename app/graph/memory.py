"""Gestão do histórico do grafo: filtragem, recorte por orçamento de tokens e contexto de memória.

Com o checkpointer (Etapa 3), ``messages`` acumula todos os turnos da thread. O que vai ao modelo a cada chamada é
montado aqui, sem apagar nada do checkpoint:

1. **Filtragem** dos turnos anteriores (``clean_turn``): sai o que é controle interno do grafo (feedback da
   correção, instrução da pré-consulta), respostas superadas por uma correção e chamadas de ferramenta órfãs
   (sem resultado, ex.: turno interrompido) ou resultados sem chamada. Fica a pergunta, as chamadas com seus
   resultados e a resposta entregue.
2. **Recorte** (``select_history``): ``trim_messages`` (langchain-core) com ``strategy="last"`` e
   ``start_on="human"`` sobre os turnos filtrados. Como as mensagens internas já saíram, toda ``HumanMessage`` é
   início de turno: o recorte só corta em fronteira de turno, então não sobra chamada sem resultado. O turno atual
   nunca é recortado (tem a pergunta original e as observações que a resposta usa).
3. **Memória** (projeto-base): resumo da sessão e memórias Mem0 entram como texto no prompt do sistema, num campo
   do estado sobrescrito a cada turno (``memory_context``), nunca em ``messages``: não se repetem entre turnos.
   O resumo só entra quando houve turnos recortados (ele cobre o que saiu da janela) ou quando a thread não tem
   turnos anteriores (sessão antiga, sem checkpoint).
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage, trim_messages
from langchain_core.messages.utils import count_tokens_approximately

from app.integrated.history import MemoryContext

logger = logging.getLogger(__name__)

INTERNAL_KEY = "graph_internal"

# (session_id, query, exclude_text, include_summary) -> MemoryContext. Em produção: SessionHistoryAdapter.context.
MemoryProvider = Callable[..., MemoryContext]


def internal_message(content: str, kind: str) -> HumanMessage:
    """Mensagem de controle do grafo (feedback de correção, instrução da pré-consulta): vale só no turno em que
    nasce e não vai ao modelo nos turnos seguintes."""
    return HumanMessage(content=content, additional_kwargs={INTERNAL_KEY: kind})


def is_internal(message: BaseMessage) -> bool:
    return bool(message.additional_kwargs.get(INTERNAL_KEY))


def is_turn_start(message: BaseMessage) -> bool:
    return isinstance(message, HumanMessage) and not is_internal(message)


def split_turns(messages: Sequence[BaseMessage]) -> list[list[BaseMessage]]:
    turns: list[list[BaseMessage]] = []
    for message in messages:
        if is_turn_start(message) or not turns:
            turns.append([])
        turns[-1].append(message)
    return turns


def clean_turn(turn: Sequence[BaseMessage]) -> list[BaseMessage]:
    """Pergunta + chamadas com resultado + resposta final do turno; o resto sai (ver docstring do módulo)."""
    answered = {m.tool_call_id for m in turn if isinstance(m, ToolMessage)}
    requested: set[str] = set()
    final = next((m for m in reversed(turn) if isinstance(m, AIMessage) and not m.tool_calls), None)
    kept: list[BaseMessage] = []
    for message in turn:
        if isinstance(message, SystemMessage) or is_internal(message):
            continue
        if isinstance(message, AIMessage) and message.tool_calls:
            calls = [c for c in message.tool_calls if c["id"] in answered]
            if not calls:
                continue  # todas órfãs
            if len(calls) < len(message.tool_calls):
                message = message.model_copy(update={"tool_calls": calls})
            requested.update(c["id"] for c in calls)
            kept.append(message)
        elif isinstance(message, ToolMessage):
            if message.tool_call_id in requested:
                kept.append(message)
        elif isinstance(message, AIMessage):
            if message is final:
                kept.append(message)
        else:
            kept.append(message)
    return kept


def clean_history(messages: Sequence[BaseMessage]) -> list[BaseMessage]:
    return [m for turn in split_turns(messages) for m in clean_turn(turn)]


@dataclass
class HistorySelection:
    messages: list[BaseMessage]
    previous_turns: int = 0
    kept_turns: int = 0
    filtered_messages: int = 0
    tokens: int = 0
    stats: dict = field(default_factory=dict)


def select_history(previous: Sequence[BaseMessage], max_tokens: int) -> HistorySelection:
    """Turnos anteriores filtrados e recortados para caber em ``max_tokens`` (estimativa: ~4 caracteres/token)."""
    cleaned = clean_history(previous)
    kept = trim_messages(cleaned, max_tokens=max_tokens, token_counter=count_tokens_approximately,
                         strategy="last", start_on="human", include_system=False, allow_partial=False)
    previous_turns = sum(1 for m in previous if is_turn_start(m))
    kept_turns = sum(1 for m in kept if is_turn_start(m))
    selection = HistorySelection(
        messages=kept, previous_turns=previous_turns, kept_turns=kept_turns,
        filtered_messages=len(previous) - len(cleaned), tokens=count_tokens_approximately(kept) if kept else 0,
    )
    selection.stats = {
        "previous_turns": previous_turns, "kept_turns": kept_turns, "dropped_turns": previous_turns - kept_turns,
        "filtered_messages": selection.filtered_messages, "kept_messages": len(kept),
        "history_tokens_estimate": selection.tokens, "budget_tokens": max_tokens,
    }
    return selection


def text_of(messages: Sequence[BaseMessage]) -> str:
    return " ".join(str(m.content) for m in messages if m.content)
