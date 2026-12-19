"""Convenções de rastreamento no LangSmith do sistema multiagente (projeto 2, Stage 4).

- **Metadados e tags**: todo trace do supervisor leva ``environment``, ``model``, ``research_transport``,
  ``hitl_mode`` e as tags ``multi_agent``/``stage4`` (no grafo compilado, ``base_metadata``); cada turno acrescenta
  ``execution_id`` e a sessão em hash (``run_metadata``), nunca o id real da sessão.
- **run_id = execution_id**: o turno novo roda com ``run_id`` igual ao UUID do ``execution_id`` (``exec-<uuid>``),
  na API e no Agent Server; o feedback da revisão humana usa essa ligação (``run_id_for``).
- **Tracing distribuído pelo A2A**: o cliente põe os headers do run atual (``langsmith-trace`` e ``baggage``) nos
  metadados da mensagem A2A (``trace_headers``); o Research Agent valida (``parse_trace_headers``: valor vindo de
  outro processo, tratado como não confiável) e abre o seu run como filho (``tracing_context(parent=...)``).
- **Feedback humano**: a decisão do revisor vira feedback ``human_review`` no run que produziu a resposta
  (``record_feedback``); sem tracing ligado, nada é enviado.
"""

import hashlib
import logging
import re
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor

from langsmith.run_helpers import get_current_run_tree
from langsmith.utils import tracing_is_enabled

logger = logging.getLogger(__name__)

TRACE_TAGS = ("multi_agent", "stage4")
A2A_TRACE_KEY = "langsmith"  # chave nos metadados da mensagem A2A
TRACE_HEADER, BAGGAGE_HEADER = "langsmith-trace", "baggage"
# dotted_order do LangSmith: segmentos "<AAAAMMDDTHHMMSSffffff>Z<uuid>" separados por ponto (um por nível).
_SEGMENT = r"\d{8}T\d{12}Z[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_DOTTED_ORDER = re.compile(rf"{_SEGMENT}(\.{_SEGMENT}){{0,63}}")
_BAGGAGE_ITEM = re.compile(r"(langsmith-metadata|langsmith-tags|langsmith-project)=[A-Za-z0-9%._~+*\-]{0,1500}")
# O projeto de destino é do servidor (LANGSMITH_PROJECT dele), nunca do chamador.
_BAGGAGE_KEEP = ("langsmith-metadata", "langsmith-tags")
MAX_TRACE_CHARS, MAX_BAGGAGE_CHARS = 4096, 2048
# retry: o revisor não aceitou a resposta proposta, mas pediu outra tentativa em vez de descartar.
FEEDBACK_SCORE = {"approve": 1.0, "edit": 0.5, "retry": 0.25, "reject": 0.0}

_feedback_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="langsmith-feedback")


def session_tag(session_id: str) -> str:
    """Identificador da sessão para os traces sem expor o id real."""
    return hashlib.sha256(session_id.encode()).hexdigest()[:12]


def base_metadata(*, environment: str, model: str | None, research_transport: str, hitl_mode: str,
                  **extra) -> dict:
    """Metadados fixos do grafo compilado (vão para todo trace do supervisor)."""
    return {"stage": 4, "environment": environment, "model": model, "research_transport": research_transport,
            "hitl_mode": hitl_mode, **extra}


def run_metadata(*, session_id: str | None = None, execution_id: str | None = None) -> dict:
    """Metadados de um turno."""
    meta = {"execution_id": execution_id} if execution_id else {}
    if session_id:
        meta["session"] = session_tag(session_id)
    return meta


def new_execution_id() -> str:
    return f"exec-{uuid.uuid4()}"


def run_id_for(execution_id: str | None) -> uuid.UUID | None:
    """UUID do run raiz do turno a partir do ``execution_id`` (``exec-<uuid>``); None se não for desse formato."""
    if not execution_id or not execution_id.startswith("exec-"):
        return None
    try:
        return uuid.UUID(execution_id.removeprefix("exec-"))
    except ValueError:
        return None


# --------------------------------------------------------------------------- tracing distribuído (A2A)


def trace_headers() -> dict | None:
    """Headers do run atual para propagar ao outro processo (None fora de um trace ou com tracing desligado)."""
    if not tracing_is_enabled():
        return None
    run_tree = get_current_run_tree()
    if run_tree is None:
        return None
    try:
        return parse_trace_headers(run_tree.to_headers())
    except Exception:  # rastreamento nunca derruba a delegação
        logger.warning("tracing: headers do run atual indisponíveis", exc_info=True)
        return None


def parse_trace_headers(raw) -> dict | None:
    """Valida os headers recebidos de outro processo. Formato inválido → None (o run vira raiz, sem erro)."""
    if not isinstance(raw, Mapping):
        return None
    trace = raw.get(TRACE_HEADER)
    if not isinstance(trace, str) or len(trace) > MAX_TRACE_CHARS or not _DOTTED_ORDER.fullmatch(trace):
        return None
    headers = {TRACE_HEADER: trace}
    baggage = raw.get(BAGGAGE_HEADER)
    if isinstance(baggage, str) and baggage and len(baggage) <= MAX_BAGGAGE_CHARS:
        items = baggage.split(",")
        if all(_BAGGAGE_ITEM.fullmatch(i) for i in items):  # qualquer item estranho descarta o baggage inteiro
            kept = [i for i in items if i.split("=", 1)[0] in _BAGGAGE_KEEP]
            if kept:
                headers[BAGGAGE_HEADER] = ",".join(kept)
    return headers


# --------------------------------------------------------------------------- feedback humano


def record_feedback(execution_id: str | None, key: str, score: float | None, *, value: str | None = None,
                    comment: str | None = None, source_info: dict | None = None, client=None,
                    enabled: bool | None = None, wait: bool = False) -> bool:
    """Envia feedback ao run raiz do turno, em segundo plano. Devolve True se foi agendado."""
    run_id = run_id_for(execution_id)
    if run_id is None or not (tracing_is_enabled() if enabled is None else enabled):
        return False

    def send() -> None:
        try:
            from langsmith import Client

            (client or Client()).create_feedback(run_id=run_id, key=key, score=score, value=value,
                                                 comment=comment, source_info=source_info)
        except Exception:  # LangSmith fora do ar não afeta a resposta
            logger.warning("tracing: feedback %s não enviado (run %s)", key, run_id, exc_info=True)

    future = _feedback_pool.submit(send)
    if wait:
        future.result()
    return True


def review_feedback(execution_id: str | None, action: str, reviewer_id: str | None, comment: str | None = None,
                    reasons: list[str] | None = None, **kwargs) -> bool:
    """Decisão da revisão humana como feedback ``human_review`` (revisor em hash, nunca o nome)."""
    source = {"reviewer": session_tag(reviewer_id) if reviewer_id else None, "escalation": reasons or []}
    return record_feedback(execution_id, "human_review", FEEDBACK_SCORE.get(action), value=action,
                           comment=(comment or None) and comment[:500], source_info=source, **kwargs)
