"""Endpoints do supervisor multiagente (Stage 3): streaming SSE, revisão humana, auditoria e monitor.

Política de concorrência (ver docs/projeto-2-langgraph/concurrency-policy.md):
- nova pergunta numa thread com execução ativa → 409 ``thread_busy``;
- nova pergunta numa thread com revisão humana pendente → 409 ``pending_human_review``;
- decisão sem revisão pendente ou para outra revisão → 409 ``no_pending_review``/``review_mismatch``;
- threads diferentes executam em paralelo.

As verificações (sessão, posse da thread, revisão pendente, autorização) acontecem ANTES da resposta começar,
para que o cliente receba o status HTTP correto; depois disso, falhas viram eventos ``error`` + ``final`` no
próprio stream.
"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.sse import format_sse_event

from app.api import examples
from app.api.container import AppContainer
from app.conversation.schemas import SESSION_ID_PATTERN
from app.governance.audit import AuditEvent
from app.graph.multi_agent.events import ExecutionEvent
from app.graph.multi_agent.service import MultiAgentRunRequest, MultiAgentService, ReviewRequest

router = APIRouter(prefix="/multi-agent", tags=["stage 3: supervisor multiagente"])

SessionId = Annotated[str, Path(pattern=SESSION_ID_PATTERN, description="Id da conversa (32 hex).")]
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
SSE_DESCRIPTION = (
    "Resposta em Server-Sent Events (`text/event-stream`). Cada evento tem `event: <type>` e `data: "
    "<ExecutionEvent JSON>`. Tipos: run_started, agent_status, progress, intermediate_result, "
    "human_review_required, error, final. O evento `final` traz `data.report` (CryptoReport)."
)


def get_service(request: Request) -> MultiAgentService:
    container: AppContainer = request.app.state.container
    return container.multi_agent_service()


def _sse(events: Iterator[ExecutionEvent]) -> Iterator[bytes]:
    for event in events:
        yield format_sse_event(data_str=event.model_dump_json(), event=event.type, id=str(event.seq))


def _session_exists(service: MultiAgentService, session_id: str) -> None:
    if service.store.get_session(session_id) is None:
        raise HTTPException(404, "sessão não encontrada")


@router.post("/threads/{session_id}/runs/stream", response_class=StreamingResponse, description=SSE_DESCRIPTION,
             responses={200: {"content": {"text/event-stream": {}}}, 409: {"description": "thread ocupada ou com "
                                                                             "revisão humana pendente"}})
def stream_run(session_id: SessionId,
               body: Annotated[MultiAgentRunRequest, Body(openapi_examples=examples.MULTI_AGENT_RUN)],
               service: MultiAgentService = Depends(get_service)) -> StreamingResponse:
    """Novo turno do supervisor na thread da conversa, com eventos de progresso e relatório final."""
    _session_exists(service, session_id)
    events = service.start_run(session_id, body)
    return StreamingResponse(_sse(events), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/threads/{session_id}/review")
def get_review(session_id: SessionId, service: MultiAgentService = Depends(get_service)) -> dict:
    """Revisão humana pendente (payload público da pausa) ou 404."""
    _session_exists(service, session_id)
    pending = service.pending_review(session_id)
    if pending is None:
        raise HTTPException(404, "nenhuma revisão pendente")
    return pending


@router.post("/threads/{session_id}/review", response_class=StreamingResponse, description=SSE_DESCRIPTION,
             responses={200: {"content": {"text/event-stream": {}}}, 401: {"description": "sem token de revisor"},
                        403: {"description": "revisor não autorizado"},
                        409: {"description": "thread ocupada, sem revisão pendente ou revisão diferente"}})
def submit_review(session_id: SessionId,
                  body: Annotated[ReviewRequest, Body(openapi_examples=examples.MULTI_AGENT_REVIEW)],
                  x_reviewer_token: Annotated[str | None, Header()] = None,
                  service: MultiAgentService = Depends(get_service)) -> StreamingResponse:
    """Resposta à pergunta da revisão pendente (``option_id``) ou ação direta (approve, reject, edit, retry); a
    execução é retomada e transmitida."""
    events = service.submit_review(session_id, x_reviewer_token, body)
    return StreamingResponse(_sse(events), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/threads/{session_id}/audit", response_model=list[AuditEvent])
def audit_trail(session_id: SessionId, limit: Annotated[int, Query(ge=1, le=1000)] = 200,
                service: MultiAgentService = Depends(get_service)) -> list[AuditEvent]:
    """Trilha de auditoria da thread (supervisor, Research Agent via A2A, revisores)."""
    _session_exists(service, session_id)
    return service.audit_trail(session_id, limit)


@router.get("/monitor")
def monitor(service: MultiAgentService = Depends(get_service)) -> dict:
    """Contadores do monitor de execução e threads com execução ativa."""
    return {**service.monitor.snapshot(), "active_threads": service.registry.active()}
