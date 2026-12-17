"""Research Agent como serviço A2A (Stage 3), em processo próprio.

Execução:
    uvicorn --factory app.a2a.server:create_app --host 0.0.0.0 --port 8001
Agent Card: GET /.well-known/agent-card.json · JSON-RPC A2A: POST / · saúde: GET /health

Autenticação: todo pedido fora do Agent Card e do ``/health`` exige ``Authorization: Bearer <A2A_AUTH_TOKEN>``
(segredo compartilhado com o supervisor, comparado em tempo constante); sem ele, 401. O Agent Card anuncia o esquema
``bearer``. Sem ``A2A_AUTH_TOKEN`` configurado o servidor não sobe (falha fechada).

Ciclo de uma tarefa (``ResearchAgentExecutor.execute``):

1. a tarefa A2A é criada (``submitted``) e devolvida na hora ao cliente (``return_immediately``);
2. o payload é validado (``ResearchTaskEnvelope``); fora do esquema, contexto divergente ou sem capacidade
   (``A2A_MAX_CONCURRENT_TASKS``) → ``rejected`` com o motivo, e evento ``invalid_message``/``limit_exceeded``;
3. ``working``: o subgrafo de pesquisa do Stage 2 roda numa thread com timeout de relógio; cada etapa vira uma
   atualização de status (só o nome da etapa);
4. artefato ``research-result`` (``ResearchResultEnvelope``) e ``completed``; exceção ou timeout → ``failed``.

O agente só recebe as ferramentas da sua allowlist (``filter_tools("research", ...)``), todas de leitura, com a
guarda de governança em cada chamada. Cada passo vai para a auditoria com ``task_id`` e ``context_id`` (que é a
thread do supervisor).
"""

import asyncio
import hmac
import logging
import threading
from collections.abc import Callable

from a2a.helpers import new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types.a2a_pb2 import Part, TaskState
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from google.protobuf.json_format import MessageToDict
from langsmith import traceable, tracing_context

from app.a2a.card import build_research_agent_card
from app.a2a.messages import (
    JSON_MEDIA_TYPE,
    RESULT_ARTIFACT,
    RESULT_SCHEMA,
    InvalidA2AMessage,
    ResearchResultEnvelope,
    decode_task,
    encode,
)
from app.config import GovernanceSettings, get_governance_settings, project_path
from app.governance.audit import AuditLog
from app.governance.monitor import RuntimeMonitor
from app.governance.untrusted import scan_all
from app.graph.multi_agent.contracts import ResearchResult, ResearchTask
from app.graph.multi_agent.research import STEP_LABEL
from app.observability.tracing import A2A_TRACE_KEY, parse_trace_headers

logger = logging.getLogger(__name__)

AGENT = "research"
# Rotas sem autenticação: descoberta (Agent Card) e saúde. Nada nelas expõe tarefas, contexto ou resultados.
PUBLIC_PATHS = frozenset({AGENT_CARD_WELL_KNOWN_PATH, "/health"})
# runner(tarefa, on_step) → resultado; roda em thread (o subgrafo e as ferramentas são síncronos).
ResearchFn = Callable[[ResearchTask, Callable[[str], None]], ResearchResult]


@traceable(name="research_agent.a2a_task", run_type="chain",
           process_inputs=lambda i: {"query": i["task"].query[:300], "attempt": i["task"].attempt,
                                     "assets": i["task"].assets})
def _run_task(runner: ResearchFn, task: ResearchTask, on_step: Callable[[str], None]) -> ResearchResult:
    """Run do Research Agent no LangSmith; com contexto de trace válido do cliente, nasce filho do supervisor."""
    return runner(task, on_step)


def trace_parent(message) -> tuple[dict | None, bool]:
    """(headers válidos ou None, se havia contexto de trace inválido). Valor de outro processo: não confiável."""
    if message is None or not message.HasField("metadata"):
        return None, False
    raw = MessageToDict(message.metadata).get(A2A_TRACE_KEY)
    if raw is None:
        return None, False
    headers = parse_trace_headers(raw)
    return headers, headers is None


def text_part(text: str) -> Part:
    return new_text_part(text)


class ResearchAgentExecutor(AgentExecutor):
    def __init__(self, runner: ResearchFn, settings: GovernanceSettings, *, audit: AuditLog | None = None,
                 monitor: RuntimeMonitor | None = None) -> None:
        self.runner = runner
        self.settings = settings
        self.audit = audit
        self.monitor = monitor or RuntimeMonitor(audit, agent=AGENT)
        self._slots = threading.BoundedSemaphore(settings.a2a_max_concurrent_tasks)

    def _audit(self, event_type: str, task, *, decision: str | None = None, execution_id: str | None = None,
               **details) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(AGENT, event_type, execution_id=execution_id, thread_id=task.context_id,
                              task_id=task.id, context_id=task.context_id, decision=decision, details=details)
        except Exception:
            logger.exception("auditoria indisponível (%s)", event_type)

    async def _reject(self, updater: TaskUpdater, task, reason: str, kind: str, execution_id: str | None) -> None:
        self.monitor.record(kind, task_id=task.id, context_id=task.context_id, thread_id=task.context_id,
                            execution_id=execution_id, reason=reason[:300])
        self._audit("a2a_task_rejected", task, decision="rejected", execution_id=execution_id, reason=reason[:300])
        await updater.reject(updater.new_agent_message([text_part(reason)]))

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        try:
            envelope = decode_task(context.message.parts)
        except InvalidA2AMessage as exc:
            await self._reject(updater, task, f"mensagem inválida: {exc}", "invalid_message", None)
            return
        if envelope.thread_id != task.context_id:
            await self._reject(updater, task, "context_id diferente da thread do envelope", "invalid_message",
                               envelope.execution_id)
            return
        incoming = envelope.task
        suspicious = scan_all([incoming.query, incoming.conversation_context, incoming.previous_summary,
                               *incoming.revision_instructions])
        if suspicious:
            # Não rejeita: o conteúdo segue delimitado/neutralizado no brief (research_brief); só registra.
            self.monitor.record("prompt_injection_suspected", task_id=task.id, context_id=task.context_id,
                                thread_id=task.context_id, execution_id=envelope.execution_id,
                                patterns=suspicious, source="a2a_task")
        if not self._slots.acquire(blocking=False):
            await self._reject(updater, task, "capacidade esgotada: tarefas simultâneas no limite", "limit_exceeded",
                               envelope.execution_id)
            return
        try:
            self._audit("a2a_task_accepted", task, decision="accepted", execution_id=envelope.execution_id,
                        attempt=incoming.attempt, skill=envelope.skill)
            await updater.start_work(updater.new_agent_message([text_part("tarefa aceita")]))
            loop = asyncio.get_running_loop()
            pending = []
            parent, invalid_trace = trace_parent(context.message)
            if invalid_trace:  # não rejeita a tarefa: o run só não fica aninhado no trace do supervisor
                self.monitor.record("invalid_message", task_id=task.id, context_id=task.context_id,
                                    thread_id=task.context_id, execution_id=envelope.execution_id,
                                    reason="contexto de trace inválido", source="trace_context")
            trace_meta = {"agent": AGENT, "runtime": "research_agent", "execution_id": envelope.execution_id,
                          "a2a_task_id": task.id,
                          "attempt": incoming.attempt, "transport": "a2a"}

            def traced() -> ResearchResult:
                with tracing_context(parent=parent, metadata=trace_meta, tags=["multi_agent", "stage4", "a2a"]):
                    return _run_task(self.runner, incoming, on_step)

            def on_step(node: str) -> None:
                message = updater.new_agent_message([text_part(STEP_LABEL.get(node, node))])
                pending.append(asyncio.run_coroutine_threadsafe(
                    updater.update_status(TaskState.TASK_STATE_WORKING, message=message), loop))

            try:
                result = await asyncio.wait_for(asyncio.to_thread(traced),
                                                timeout=self.settings.a2a_task_timeout_s)
            except TimeoutError:
                await asyncio.gather(*(asyncio.wrap_future(f) for f in pending), return_exceptions=True)
                self.monitor.record("limit_exceeded", task_id=task.id, context_id=task.context_id,
                                    thread_id=task.context_id, execution_id=envelope.execution_id,
                                    limit="a2a_task_timeout")
                self._audit("a2a_task_failed", task, decision="failed", execution_id=envelope.execution_id,
                            reason="timeout")
                await updater.failed(updater.new_agent_message([text_part("timeout da pesquisa")]))
                return
            except Exception as exc:
                await asyncio.gather(*(asyncio.wrap_future(f) for f in pending), return_exceptions=True)
                logger.exception("research agent: falha na tarefa %s", task.id)
                self.monitor.record("execution_error", task_id=task.id, context_id=task.context_id,
                                    thread_id=task.context_id, execution_id=envelope.execution_id,
                                    error=type(exc).__name__)
                self._audit("a2a_task_failed", task, decision="failed", execution_id=envelope.execution_id,
                            reason=type(exc).__name__)
                await updater.failed(updater.new_agent_message([text_part(f"falha na pesquisa: {type(exc).__name__}")]))
                return
            await asyncio.gather(*(asyncio.wrap_future(f) for f in pending), return_exceptions=True)
            try:
                payload = ResearchResultEnvelope(schema=RESULT_SCHEMA, execution_id=envelope.execution_id,
                                                 result=result)
            except ValueError as exc:  # o próprio agente produziu algo fora do esquema: não sai como artefato
                self.monitor.record("invalid_message", task_id=task.id, context_id=task.context_id,
                                    thread_id=task.context_id, execution_id=envelope.execution_id,
                                    reason=str(exc)[:300], direction="outbound")
                self._audit("a2a_task_failed", task, decision="failed", execution_id=envelope.execution_id,
                            reason="artefato fora do esquema")
                await updater.failed(updater.new_agent_message([text_part("artefato fora do esquema")]))
                return
            await updater.add_artifact([Part(text=encode(payload), media_type=JSON_MEDIA_TYPE)], name=RESULT_ARTIFACT)
            self._audit("a2a_task_completed", task, decision="completed", execution_id=envelope.execution_id,
                        findings=len(result.findings), tools=[t.tool for t in result.tools_used],
                        missing=len(result.missing_information))
            await updater.complete()
        finally:
            self._slots.release()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task
        if task is None:
            return
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        self._audit("a2a_task_canceled", task, decision="canceled")
        await updater.cancel()


def build_default_runner() -> ResearchFn:
    """Dependências reais do Research Agent (mesmas do ``AppContainer``, sem conversa nem Mem0)."""
    from app.governance.policy import filter_tools, make_tool_guard
    from app.graph.multi_agent.research import build_research_graph, run_research
    from app.graph.multi_agent.wiring import build_runtime_parts
    from app.graph.nodes import timed_tool_call

    parts = build_runtime_parts(with_verifier=False)
    tools = filter_tools(AGENT, parts.tools)
    guard = make_tool_guard(AGENT, parts.governance, RuntimeMonitor(parts.audit, agent=AGENT), inner=timed_tool_call)
    graph = build_research_graph(parts.tool_llm, tools, tool_wrapper=guard)
    max_iterations = parts.max_iterations

    def runner(task: ResearchTask, on_step: Callable[[str], None]) -> ResearchResult:
        return run_research(graph, task, max_iterations, on_step=on_step)

    return runner


def create_app(runner: ResearchFn | None = None, settings: GovernanceSettings | None = None,
               audit: AuditLog | None = None, public_url: str | None = None) -> FastAPI:
    import os

    from app.observability.logging import configure_logging

    configure_logging()
    settings = settings or get_governance_settings()
    if not settings.a2a_auth_token:
        raise RuntimeError("A2A_AUTH_TOKEN não configurado: o Research Agent não aceita tarefas sem autenticação")
    if audit is None and runner is None:
        audit = AuditLog(project_path(settings.audit_db_path))
    url = public_url or os.getenv("RESEARCH_A2A_PUBLIC_URL") or settings.research_a2a_url
    card = build_research_agent_card(url if url.endswith("/") else url + "/")
    executor = ResearchAgentExecutor(runner or build_default_runner(), settings, audit=audit)
    handler = DefaultRequestHandler(agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card)
    app = FastAPI(title="Crypto Research Agent (A2A)", version=card.version,
                  description="Research Agent do Crypto Intelligence Agent exposto pelo protocolo A2A (Stage 3).")
    add_a2a_routes_to_fastapi(app, agent_card_routes=create_agent_card_routes(card),
                              jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url="/"))
    app.state.executor = executor
    expected = f"Bearer {settings.a2a_auth_token}".encode()

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)
        given = request.headers.get("authorization", "").encode()
        if not hmac.compare_digest(given, expected):
            return JSONResponse({"detail": "token A2A ausente ou inválido"}, status_code=401,
                                headers={"WWW-Authenticate": "Bearer"})
        return await call_next(request)

    @app.get("/health", tags=["health"])
    def health() -> dict:
        return {"status": "ok", "agent": card.name, "skills": [s.id for s in card.skills],
                "monitor": executor.monitor.snapshot()["counts"]}

    return app
