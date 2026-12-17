"""Cliente A2A do supervisor (Stage 3): delega a ``ResearchTask`` ao Research Agent remoto.

Fluxo (``A2AResearchRunner``):

1. busca e valida o Agent Card (skill ``crypto-market-research``, JSON de entrada e saída, interface na mesma URL
   configurada em ``RESEARCH_A2A_URL``); todo pedido leva ``Authorization: Bearer <A2A_AUTH_TOKEN>``;
2. envia a mensagem com ``return_immediately=True``: a resposta é a tarefa em ``submitted`` (``task_id``), com
   ``context_id`` = thread do supervisor;
3. acompanha a tarefa por ``tasks/get`` (polling) até um estado terminal ou ``A2A_TASK_TIMEOUT_S`` (aí pede
   ``tasks/cancel``); cada mudança de estado vira status público (``DelegationContext.on_status``);
4. ``completed``: lê o artefato ``research-result`` e valida o envelope; ``rejected``/``failed``/``canceled``,
   timeout, card inválido ou artefato fora do esquema → ``ResearchDelegationError`` com o tipo da falha.

O supervisor é síncrono (nós do LangGraph); cada delegação roda o cliente assíncrono do SDK com ``asyncio.run``
na thread do nó.
"""

import asyncio
import time
import uuid
from collections.abc import Callable

import httpx
from langsmith import traceable
from a2a.client import A2ACardResolver, A2AClientError, ClientConfig, ClientFactory
from a2a.helpers import get_message_text
from a2a.types.a2a_pb2 import (
    CancelTaskRequest,
    GetTaskRequest,
    Message,
    Part,
    Role,
    SendMessageConfiguration,
    SendMessageRequest,
    TaskState,
)
from a2a.utils.constants import TERMINAL_TASK_STATES

from app.a2a.card import validate_card
from app.a2a.messages import (
    JSON_MEDIA_TYPE,
    RESULT_ARTIFACT,
    TASK_SCHEMA,
    InvalidA2AMessage,
    ResearchTaskEnvelope,
    decode_result,
    encode,
    fit_task,
)
from app.config import GovernanceSettings
from app.observability.tracing import A2A_TRACE_KEY, trace_headers
from app.graph.multi_agent.contracts import ResearchResult, ResearchTask
from app.graph.multi_agent.delegation import DelegationContext, ResearchDelegationError

STATE_NAME = {
    TaskState.TASK_STATE_SUBMITTED: "submitted", TaskState.TASK_STATE_WORKING: "working",
    TaskState.TASK_STATE_COMPLETED: "completed", TaskState.TASK_STATE_FAILED: "failed",
    TaskState.TASK_STATE_REJECTED: "rejected", TaskState.TASK_STATE_CANCELED: "canceled",
    TaskState.TASK_STATE_INPUT_REQUIRED: "input_required", TaskState.TASK_STATE_AUTH_REQUIRED: "auth_required",
}
FAILURE_KIND = {"failed": "failed", "rejected": "rejected", "canceled": "canceled"}


def _id(value: str | None) -> str:
    """Ids do supervisor como ids A2A válidos (mesmo padrão do envelope)."""
    return "".join(c if c.isalnum() or c in "_:-" else "-" for c in (value or "sem-thread"))[:120]


class A2AResearchRunner:
    transport = "a2a"

    def __init__(self, url: str, settings: GovernanceSettings,
                 http_client_factory: Callable[[], httpx.AsyncClient] | None = None) -> None:
        self.url = url.rstrip("/")
        self.settings = settings
        self._http = http_client_factory or (lambda: httpx.AsyncClient(timeout=30.0))

    @traceable(name="a2a.delegate_research", run_type="chain",
               process_inputs=lambda i: {"query": i["task"].query[:300], "attempt": i["task"].attempt,
                                         "assets": i["task"].assets, "expected_sources": i["task"].expected_sources})
    def __call__(self, task: ResearchTask, context: DelegationContext) -> ResearchResult:
        context.transport = self.transport
        try:
            return asyncio.run(self._run(task, context))
        except ResearchDelegationError:
            raise
        except Exception as exc:  # erro inesperado na delegação: falha tipada (escala), nunca derruba a execução
            raise ResearchDelegationError("error", f"{type(exc).__name__}: {exc}", task_id=context.task_id) from exc

    async def _run(self, task: ResearchTask, ctx: DelegationContext) -> ResearchResult:
        thread_id, execution_id = _id(ctx.thread_id), _id(ctx.execution_id or uuid.uuid4().hex)
        try:
            envelope = ResearchTaskEnvelope(schema=TASK_SCHEMA, execution_id=execution_id, thread_id=thread_id,
                                            task=fit_task(task))
        except ValueError as exc:  # nunca derrubar a execução: vira falha tipada e escalonamento
            raise ResearchDelegationError("invalid_task", f"tarefa fora do esquema A2A: {exc}") from exc
        async with self._http() as http:
            if self.settings.a2a_auth_token:  # segredo compartilhado; o servidor recusa pedidos sem ele (401)
                http.headers["Authorization"] = f"Bearer {self.settings.a2a_auth_token}"
            try:
                card = await A2ACardResolver(http, self.url).get_agent_card()
            except Exception as exc:
                raise ResearchDelegationError("unreachable", f"Agent Card indisponível em {self.url}: {exc}") from exc
            try:
                validate_card(card, expected_url=self.url)
            except ValueError as exc:
                raise ResearchDelegationError("invalid_card", str(exc)) from exc
            client = ClientFactory(ClientConfig(streaming=False, polling=True, httpx_client=http)).create(card)
            message = Message(role=Role.ROLE_USER, message_id=uuid.uuid4().hex, context_id=thread_id,
                              parts=[Part(text=encode(envelope), media_type=JSON_MEDIA_TYPE)])
            if headers := trace_headers():  # tracing distribuído: o run remoto nasce filho deste
                message.metadata.update({A2A_TRACE_KEY: headers})
            request = SendMessageRequest(message=message, configuration=SendMessageConfiguration(
                return_immediately=True, accepted_output_modes=[JSON_MEDIA_TYPE]))
            try:
                remote = None
                async for response in client.send_message(request):
                    if response.HasField("task"):
                        remote = response.task
                        break
            except (A2AClientError, httpx.HTTPError) as exc:
                raise ResearchDelegationError("unreachable", f"envio da tarefa falhou: {exc}") from exc
            if remote is None:
                raise ResearchDelegationError("invalid_artifact", "o agente não devolveu uma tarefa")
            ctx.task_id, ctx.context_id = remote.id, remote.context_id
            if remote.context_id != thread_id:
                raise ResearchDelegationError("invalid_artifact", "context_id devolvido difere da thread",
                                              task_id=remote.id)
            final = await self._follow(client, remote, ctx)
        return self._result(final, ctx, execution_id, task.attempt)

    async def _follow(self, client, task, ctx: DelegationContext):
        deadline = time.monotonic() + self.settings.a2a_task_timeout_s
        last = None
        while True:
            state = STATE_NAME.get(task.status.state, "unknown")
            text = get_message_text(task.status.message) if task.status.HasField("message") else ""
            if (state, text) != last:
                ctx.on_status({"state": state, "message": text, "task_id": task.id, "context_id": task.context_id})
                last = (state, text)
            if task.status.state in TERMINAL_TASK_STATES:
                return task
            if time.monotonic() > deadline:
                try:
                    await client.cancel_task(CancelTaskRequest(id=task.id))
                except Exception:  # o cancelamento é cortesia: o timeout vale de qualquer forma
                    pass
                raise ResearchDelegationError("timeout", f"tarefa A2A sem resposta em "
                                              f"{self.settings.a2a_task_timeout_s:.0f}s", task_id=task.id)
            await asyncio.sleep(self.settings.a2a_poll_interval_s)
            try:
                task = await client.get_task(GetTaskRequest(id=task.id))
            except (A2AClientError, httpx.HTTPError) as exc:
                raise ResearchDelegationError("unreachable", f"acompanhamento falhou: {exc}", task_id=task.id) from exc

    def _result(self, task, ctx: DelegationContext, execution_id: str, attempt: int) -> ResearchResult:
        state = STATE_NAME.get(task.status.state, "unknown")
        if state != "completed":
            reason = get_message_text(task.status.message) if task.status.HasField("message") else ""
            raise ResearchDelegationError(FAILURE_KIND.get(state, "error"), reason or state, task_id=task.id)
        artifact = next((a for a in task.artifacts if a.name == RESULT_ARTIFACT), None)
        if artifact is None:
            raise ResearchDelegationError("invalid_artifact", "tarefa concluída sem o artefato research-result",
                                          task_id=task.id)
        try:
            envelope = decode_result(artifact.parts)
        except InvalidA2AMessage as exc:
            raise ResearchDelegationError("invalid_artifact", str(exc), task_id=task.id) from exc
        if envelope.execution_id != execution_id or envelope.result.attempt != attempt:
            raise ResearchDelegationError("invalid_artifact", "artefato de outra execução/tentativa", task_id=task.id)
        return envelope.result
