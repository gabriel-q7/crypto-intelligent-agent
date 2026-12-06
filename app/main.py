"""Aplicação HTTP do Crypto Intelligence Agent.

Execução:
    uvicorn app.main:app --host 0.0.0.0 --port 8000
Documentação interativa: http://localhost:8000/docs
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from ollama import ResponseError

from app.api.container import AppContainer
from app.api.conversation_routes import router as conversation_router
from app.api.multi_agent_routes import router as multi_agent_router
from app.api.phase4_routes import router as phase4_router
from app.api.routes import router
from app.errors import AnalysisOutputError, CheckpointUnavailableError, ConflictError, LLMUnavailableError
from app.governance.authorization import ReviewerAuthError
from app.persistence.sqlite_store import SessionNotFoundError
from app.knowledge.store import KnowledgeIndexError
from app.observability.logging import configure_logging


def create_app(container_factory: Callable[[], AppContainer] = AppContainer) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        app.state.container = container_factory()
        yield
        app.state.container.close()

    app = FastAPI(
        title="Crypto Intelligence Agent",
        version="0.4.0",
        description=(
            "Fase 1: análise estruturada. Fase 2: agente ReAct, chains roteadas, CoinPaprika e base de "
            "conhecimento (Chroma). Fase 3: conversas persistentes com memória (SQLite + Mem0/Chroma). "
            "Fase 4: banco de snapshots de mercado com Text-to-Query e Retrieval Agent com Query Rewriting. "
            "Projeto 2, Stage 3: supervisor multiagente com Research Agent via A2A, streaming SSE, revisão humana "
            "(interrupt/resume), política de concorrência por thread, guardrails e auditoria."
        ),
        lifespan=lifespan,
    )
    app.include_router(router)
    app.include_router(conversation_router)
    app.include_router(phase4_router)
    app.include_router(multi_agent_router)

    @app.exception_handler(ConflictError)
    async def conflict(_: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": exc.detail, "error": exc.code})

    @app.exception_handler(ReviewerAuthError)
    async def reviewer_auth(_: Request, exc: ReviewerAuthError) -> JSONResponse:
        error = "reviewer_unauthenticated" if exc.status_code == 401 else "reviewer_forbidden"
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc), "error": error})

    @app.exception_handler(CheckpointUnavailableError)
    async def checkpoint_unavailable(_: Request, exc: CheckpointUnavailableError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc), "error": "checkpoint_unavailable"})

    @app.exception_handler(SessionNotFoundError)
    async def session_not_found(_: Request, exc: SessionNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": "sessão não encontrada", "error": "session_not_found"})

    @app.exception_handler(LLMUnavailableError)
    async def llm_unavailable(_: Request, exc: LLMUnavailableError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc), "error": "llm_unavailable"})

    async def ollama_unreachable(_: Request, exc: Exception) -> JSONResponse:
        # Chains da Fase 2: o Ollama continuou inacessível mesmo após o retry.
        return JSONResponse(status_code=503, content={"detail": f"Ollama indisponível: {exc}", "error": "llm_unavailable"})

    for error_type in (ConnectionError, httpx.TransportError, ResponseError):
        app.add_exception_handler(error_type, ollama_unreachable)

    @app.exception_handler(AnalysisOutputError)
    async def invalid_model_output(_: Request, exc: AnalysisOutputError) -> JSONResponse:
        # O modelo respondeu algo fora do schema: falha do "servidor upstream" (o LLM).
        return JSONResponse(status_code=502, content={"detail": str(exc), "error": "invalid_model_output"})

    @app.exception_handler(KnowledgeIndexError)
    async def index_unavailable(_: Request, exc: KnowledgeIndexError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc), "error": "knowledge_index_unavailable"})

    return app


app = create_app()
