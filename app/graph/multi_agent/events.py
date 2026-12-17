"""Eventos estruturados de execução (Stage 3): o que o cliente vê enquanto o supervisor trabalha.

Os nós publicam eventos pelo stream ``custom`` do LangGraph (``emit``); ``stream_multi_agent`` (streaming.py) numera,
identifica (``execution_id``/``thread_id``) e entrega cada um como ``ExecutionEvent``, que a API envia por SSE.

Só dados públicos: status do agente, progresso, resultados intermediários resumidos (rota, contagens de achados e
ferramentas, status da verificação, estado da tarefa A2A), pedido de revisão humana, erro e o relatório final
(``CryptoReport``). Mensagens privadas dos especialistas, prompts, argumentos/saídas brutas de ferramenta e
raciocínio do modelo nunca entram (``PRIVATE_KEYS`` é checado no envio).
"""

import logging
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

EventType = Literal["run_started", "agent_status", "progress", "intermediate_result", "human_review_required",
                    "error", "final"]
Agent = Literal["supervisor", "research", "verification", "single_agent", "human", "system"]
# Campos que nunca podem aparecer num evento (conteúdo privado de agente).
PRIVATE_KEYS = frozenset({"messages", "memory_context", "prompt", "system_prompt", "tool_calls", "args",
                          "reasoning", "thinking", "retrieval", "draft_answer"})


class ExecutionEvent(BaseModel):
    seq: int
    execution_id: str
    thread_id: str
    type: EventType
    agent: Agent = "system"
    status: str | None = None
    message: str = ""
    data: dict = Field(default_factory=dict)
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def _check_public(data: dict) -> dict:
    leaked = PRIVATE_KEYS & set(data)
    if leaked:
        raise ValueError(f"evento com campo privado: {sorted(leaked)}")
    return data


def emit(type: EventType, agent: Agent, message: str = "", *, status: str | None = None, **data) -> None:
    """Publica um evento no stream ``custom``. Fora de um stream (``invoke``), não faz nada."""
    try:
        from langgraph.config import get_stream_writer

        writer = get_stream_writer()
    except Exception:  # fora de um contexto de execução do LangGraph
        return
    writer({"type": type, "agent": agent, "status": status, "message": message, "data": _check_public(data)})
