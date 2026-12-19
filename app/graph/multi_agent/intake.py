"""Entrada de um turno vinda direto do grafo (Stage 4, LangGraph Agent Server).

Na API própria (Stage 3) o ``MultiAgentService`` valida a pergunta, recusa pedidos fora do escopo e zera os campos
do turno anterior (``supervisor_input``) antes de chamar o grafo. No Agent Server o cliente manda só
``{"messages": [{"role": "user", "content": ...}]}`` para ``/threads/{id}/runs``; quem faz esse trabalho é o nó
``intake``, ligado só quando o grafo é montado para a plataforma (``intake=True``). As regras são as mesmas.
"""

import logging
import re
import uuid

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.config import get_config
from langgraph.types import Overwrite

from app.governance.policy import SCOPE_REFUSAL, check_request_scope

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 1000
INVALID_QUESTION = ("Não recebi uma pergunta válida (texto vazio ou com mais de 1000 caracteres). Envie a pergunta "
                    "em uma mensagem de texto.")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def turn_reset(question: str, turn_id: str, session_id: str | None, execution_id: str | None) -> dict:
    """Campos compartilhados zerados no início de cada turno (sem ``messages``)."""
    return {
        "user_query": question, "turn_id": turn_id, "session_id": session_id, "history_ids": None,
        "memory_context": "", "plan": None, "task": None, "research": None, "verification": None, "attempts": [],
        "revision_count": 0, "decision": None, "single_agent": None, "final_response": "", "execution_metadata": {},
        "protocol": Overwrite([]), "llm_calls": Overwrite([]),
        # Stage 3
        "execution_id": execution_id or f"exec-{uuid.uuid4().hex}", "delegation": None, "escalation": [],
        "review": None, "pending_edit": None, "review_round": 0, "human_retry": None,
    }


def clean_question(text) -> str:
    return CONTROL.sub("", text if isinstance(text, str) else "").strip()


def _last_question(messages) -> HumanMessage | None:
    for message in reversed(messages or []):
        if isinstance(message, HumanMessage):
            return message
    return None


def _run_context() -> tuple[str | None, str | None]:
    """thread_id e run_id que o Agent Server põe na config (fora dele, None)."""
    try:
        config = get_config()
    except RuntimeError:
        return None, None
    configurable, metadata = config.get("configurable") or {}, config.get("metadata") or {}
    run_id = configurable.get("run_id") or metadata.get("run_id")
    return configurable.get("thread_id"), str(run_id) if run_id else None


def make_intake_node(monitor=None, audit=None):
    def intake(state: dict) -> dict:
        message = _last_question(state.get("messages"))
        question = clean_question(message.content if message else "")
        thread_id, run_id = _run_context()
        turn_id = message.id if message and message.id else f"turn-{uuid.uuid4().hex}"
        update = turn_reset(question, turn_id, state.get("session_id") or thread_id,
                            f"exec-{run_id}" if run_id else None)
        if not question or len(question) > MAX_QUESTION_CHARS:
            return update | {"final_response": INVALID_QUESTION,
                             "execution_metadata": {"status": "invalid_request", "route": None}}
        if check_request_scope(question):
            if monitor is not None:
                monitor.record("policy_refusal", agent="supervisor", execution_id=update["execution_id"],
                               thread_id=thread_id, source="agent_server")
            if audit is not None:
                audit.record("supervisor", "policy_refusal", execution_id=update["execution_id"],
                             thread_id=thread_id, decision="refused", details={"question": question[:200]})
            return update | {"final_response": SCOPE_REFUSAL,
                             "execution_metadata": {"status": "refused", "route": None}}
        return update

    return intake


def route_after_intake(state: dict) -> str:
    return "close_refused" if (state.get("execution_metadata") or {}).get("status") in {"refused",
                                                                                        "invalid_request"} else "plan"


def close_refused(state: dict) -> dict:
    """Recusa (escopo ou pergunta inválida): entrega o texto fixo sem chamar nenhum modelo."""
    logger.info("intake: turno recusado status=%s", state["execution_metadata"].get("status"))
    return {"messages": [AIMessage(content=state["final_response"], id=f"answer-{state['turn_id']}")]}
