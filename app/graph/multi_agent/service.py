"""Serviço do supervisor exposto pela API (Stage 3): turnos com streaming, revisão humana, concorrência,
escopo, fallbacks seguros e auditoria.

- ``start_run``: valida a sessão, toma a posse da thread (409 se ocupada ou com revisão pendente), recusa pedidos
  fora do escopo sem chamar o modelo e devolve o gerador de ``ExecutionEvent``.
- ``submit_review``: autentica o revisor, toma a posse da thread, confere que a decisão é para a revisão pendente
  atual e retoma o grafo com ``Command(resume=HumanDecision)``.
- Falhas: timeout de relógio (checado só entre eventos do stream; uma chamada de modelo em andamento não é
  interrompida), erro de checkpoint ou de execução viram evento ``error`` + ``final`` com relatório
  ``failed`` e resposta segura (nenhuma resposta não verificada é entregue), registro no monitor e na auditoria.
- A pergunta e a resposta entregue (ou o fallback) são gravadas na conversa (``ConversationStore``), com o
  ``execution_id`` nos metadados.
"""

import logging
import sqlite3
import uuid
from collections.abc import Iterator, Sequence
from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.types import Command
from pydantic import BaseModel, Field, model_validator

from app.config import GovernanceSettings, GraphSettings
from app.errors import CheckpointUnavailableError, ConflictError
from app.governance.audit import AuditLog
from app.governance.authorization import ReviewerAuthorizer
from app.governance.concurrency import Lease, ThreadBusyError, ThreadRunRegistry
from app.governance.monitor import RuntimeMonitor
from app.governance.policy import SCOPE_REFUSAL, check_request_scope
from app.graph.checkpointer import thread_id_for
from app.graph.multi_agent.events import ExecutionEvent
from app.graph.multi_agent.human_review import HumanDecision, resolve_decision
from app.graph.multi_agent.run import multi_agent_config, supervisor_input
from app.graph.multi_agent.streaming import RunTimeoutError, stream_multi_agent
from app.graph.multi_agent.supervisor import ARCHITECTURE
from app.observability.tracing import new_execution_id, run_id_for, run_metadata
from app.persistence.sqlite_store import ConversationStore
from app.schemas.report import CryptoReport, ReportStatus

logger = logging.getLogger(__name__)

SAFE_FALLBACK = ("Não foi possível concluir a análise com segurança neste turno (falha ou tempo excedido na "
                 "execução). Nenhuma resposta não verificada foi entregue. Tente novamente em instantes.")


class MultiAgentRunRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000, description="Pergunta do usuário.")

    def cleaned(self) -> str:
        """Sem caracteres de controle (exceto quebra de linha)."""
        return "".join(c for c in self.question if c == "\n" or c.isprintable()).strip()


class ReviewRequest(BaseModel):
    review_id: str = Field(min_length=1, max_length=120, description="review_id do evento human_review_required.")
    option_id: str | None = Field(default=None, min_length=1, max_length=40,
                                  description="Opção escolhida em review_question.options (ou 'instruction', com o texto "
                                              "em instruction, quando review_question.allow_instruction).")
    action: Literal["approve", "reject", "edit", "retry"] | None = Field(
        default=None, description="Ação direta (contrato anterior); 'edit' exige edited_answer.")
    instruction: str | None = Field(default=None, max_length=500,
                                    description="Instrução do revisor para a nova pesquisa (opção 'instruction').")
    edited_answer: str | None = Field(default=None, max_length=8000, description="Texto editado (só em edit).")
    comment: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _consistent(self):
        if self.option_id is None and self.action is None:
            raise ValueError("informe option_id (opção da pergunta) ou action")
        if self.action == "edit" and not (self.edited_answer or "").strip():
            raise ValueError("a edição precisa do texto editado (edited_answer)")
        if self.option_id == "instruction" and not (self.instruction or "").strip():
            raise ValueError("a opção 'instruction' precisa do texto da instrução")
        return self


class MultiAgentService:
    def __init__(self, graph, store: ConversationStore, *, settings: GovernanceSettings, registry: ThreadRunRegistry,
                 authorizer: ReviewerAuthorizer, monitor: RuntimeMonitor, audit: AuditLog,
                 model_name: str | None = None) -> None:
        self.graph = graph
        self.store = store
        self.settings = settings
        self.registry = registry
        self.authorizer = authorizer
        self.monitor = monitor
        self.audit = audit
        self.model_name = model_name

    # ------------------------------------------------------------------ estado da thread

    @staticmethod
    def thread_id(session_id: str) -> str:
        return thread_id_for(session_id, ARCHITECTURE)

    def _config(self, thread_id: str, execution_id: str, session_id: str | None = None,
                new_run: bool = False) -> dict:
        """Config do turno. Turno novo: ``run_id`` = UUID do ``execution_id`` (o feedback da revisão humana vai para
        esse run); retomada: run novo no mesmo trace lógico (mesmo ``execution_id`` nos metadados)."""
        config = multi_agent_config(thread_id, **run_metadata(session_id=session_id, execution_id=execution_id))
        if new_run and (run_id := run_id_for(execution_id)):
            config["run_id"] = run_id
        return config

    def pending_review(self, session_id: str) -> dict | None:
        """Payload público da revisão pendente da thread (ou None)."""
        thread_id = self.thread_id(session_id)
        try:
            snapshot = self.graph.get_state(self._config(thread_id, "read"))
        except (sqlite3.Error, OSError) as exc:
            self.monitor.record("checkpoint_failure", thread_id=thread_id, operation="get_state",
                                error=type(exc).__name__)
            raise CheckpointUnavailableError("estado da thread indisponível") from exc
        for task in snapshot.tasks:
            for pending in task.interrupts:
                return pending.value
        return None

    def _acquire(self, thread_id: str, operation: str) -> Lease:
        try:
            return self.registry.acquire(thread_id, operation)
        except ThreadBusyError as exc:
            self.audit.record("system", "request_rejected", thread_id=thread_id, decision="thread_busy",
                              details={"operation": operation, "active": exc.operation})
            raise ConflictError("thread_busy", str(exc)) from exc

    # ------------------------------------------------------------------ turno novo

    def start_run(self, session_id: str, request: MultiAgentRunRequest) -> Iterator[ExecutionEvent]:
        self.store.require_session(session_id)
        question = request.cleaned()
        thread_id = self.thread_id(session_id)
        lease = self._acquire(thread_id, "run")
        try:
            pending = self.pending_review(session_id)
        except Exception:
            self.registry.release(lease)
            raise
        if pending is not None:
            self.registry.release(lease)
            self.audit.record("system", "request_rejected", thread_id=thread_id, decision="pending_human_review",
                              details={"review_id": pending.get("review_id")})
            raise ConflictError("pending_human_review",
                                f"a thread aguarda revisão humana ({pending.get('review_id')}); aprove, rejeite ou "
                                "edite antes de enviar nova pergunta")
        execution_id = new_execution_id()
        refusal = check_request_scope(question)
        if refusal:
            return self._refusal(lease, session_id, thread_id, execution_id, question, refusal)
        payload = supervisor_input(question, session_id=session_id, execution_id=execution_id)
        return self._events(lease, session_id, thread_id, execution_id, payload, question=question)

    def _refusal(self, lease: Lease, session_id: str, thread_id: str, execution_id: str, question: str,
                 reason: str) -> Iterator[ExecutionEvent]:
        try:
            self.monitor.record("policy_refusal", agent="supervisor", execution_id=execution_id, thread_id=thread_id,
                                reason=reason)
            self.audit.record("supervisor", "policy_refusal", execution_id=execution_id, thread_id=thread_id,
                              decision="refused", details={"reason": reason})
            report = CryptoReport(question=question, mode="multi_agent:refused", status=ReportStatus.UNAVAILABLE,
                                  answer=SCOPE_REFUSAL, decision_summary=[f"recusa por escopo: {reason}"],
                                  model=self.model_name)
            self._persist(session_id, question, report.answer, execution_id, status="refused")
            yield ExecutionEvent(seq=1, execution_id=execution_id, thread_id=thread_id, type="run_started",
                                 agent="supervisor", status="running", message="execução iniciada")
            yield ExecutionEvent(seq=2, execution_id=execution_id, thread_id=thread_id, type="final",
                                 agent="supervisor", status="refused", message="pedido fora do escopo",
                                 data={"report": report.model_dump(mode="json"), "route": None, "status": "refused",
                                       "human_review": None, "escalation": [], "protocol": []})
        finally:
            self.registry.release(lease)

    # ------------------------------------------------------------------ revisão humana

    def submit_review(self, session_id: str, token: str | None, request: ReviewRequest) -> Iterator[ExecutionEvent]:
        reviewer = self.authorizer.authenticate(token)
        self.store.require_session(session_id)
        thread_id = self.thread_id(session_id)
        lease = self._acquire(thread_id, "review")
        try:
            pending = self.pending_review(session_id)
            if pending is None:
                raise ConflictError("no_pending_review", "não há revisão humana pendente nesta thread")
            if request.review_id != pending.get("review_id"):
                raise ConflictError("review_mismatch",
                                    f"a revisão pendente é {pending.get('review_id')}; a decisão enviada é para "
                                    f"{request.review_id}")
            decision = HumanDecision(review_id=request.review_id, action=request.action, option_id=request.option_id,
                                     instruction=request.instruction, reviewer_id=reviewer,
                                     edited_answer=request.edited_answer if request.action == "edit" else None,
                                     comment=request.comment)
            try:
                action, option = resolve_decision(decision, pending)
            except ValueError as exc:
                raise ConflictError("review_mismatch", str(exc)) from exc
        except Exception:
            self.registry.release(lease)
            raise
        execution_id = pending.get("execution_id") or f"exec-{uuid.uuid4().hex}"
        self.audit.record("human", "human_decision", execution_id=execution_id, thread_id=thread_id,
                          decision=action, actor=reviewer,
                          details={"review_id": decision.review_id, "comment": decision.comment,
                                   "option_id": option["id"] if option else None,
                                   "review_question": (pending.get("review_question") or {}).get("kind"),
                                   "instruction": decision.instruction,
                                   "edited": action == "edit", "escalation": pending.get("escalation", []),
                                   "status_before": pending.get("status")})
        return self._events(lease, session_id, thread_id, execution_id, Command(resume=decision.model_dump()),
                            question=pending.get("question") or "", resume=True)

    # ------------------------------------------------------------------ execução com fallback

    def _events(self, lease: Lease, session_id: str, thread_id: str, execution_id: str, payload,
                *, question: str, resume: bool = False) -> Iterator[ExecutionEvent]:
        last_seq = 0
        try:
            self.audit.record("supervisor", "run_resumed" if resume else "run_started", execution_id=execution_id,
                              thread_id=thread_id, details={"question": question[:200]})
            if not resume:
                self.store.append_message(session_id, "user", question,
                                          {"architecture": ARCHITECTURE, "execution_id": execution_id})
            config = self._config(thread_id, execution_id, session_id, new_run=not resume)
            for event in stream_multi_agent(self.graph, payload, config,
                                            execution_id=execution_id, thread_id=thread_id,
                                            deadline_s=self.settings.run_timeout_s, model=self.model_name):
                last_seq = event.seq
                if event.type == "human_review_required":
                    self._on_review_requested(event, execution_id, thread_id)
                elif event.type == "final":
                    self._on_final(event, session_id, execution_id, thread_id)
                yield event
        except RunTimeoutError as exc:
            self.monitor.record("limit_exceeded", execution_id=execution_id, thread_id=thread_id, limit="run_timeout",
                                timeout_s=self.settings.run_timeout_s)
            yield from self._fallback(session_id, thread_id, execution_id, question, last_seq, "timeout", str(exc))
        except (sqlite3.Error, CheckpointUnavailableError) as exc:
            self.monitor.record("checkpoint_failure", execution_id=execution_id, thread_id=thread_id,
                                error=type(exc).__name__)
            yield from self._fallback(session_id, thread_id, execution_id, question, last_seq, "checkpoint_failure",
                                      "estado persistido indisponível")
        except Exception as exc:  # erro de execução: nunca vira resposta não verificada
            logger.exception("multi-agent: falha na execução %s", execution_id)
            self.monitor.record("execution_error", execution_id=execution_id, thread_id=thread_id,
                                error=type(exc).__name__)
            yield from self._fallback(session_id, thread_id, execution_id, question, last_seq, "execution_error",
                                      type(exc).__name__)
        finally:
            self.registry.release(lease)

    def _on_review_requested(self, event: ExecutionEvent, execution_id: str, thread_id: str) -> None:
        escalation = event.data.get("escalation") or []
        self.audit.record("supervisor", "human_review_requested", execution_id=execution_id, thread_id=thread_id,
                          decision="pending", details={"review_id": event.data.get("review_id"),
                                                       "status": event.data.get("status"), "escalation": escalation,
                                                       "round": event.data.get("round")})
        if escalation:
            self.monitor.record("human_escalation", execution_id=execution_id, thread_id=thread_id,
                                review_id=event.data.get("review_id"), reasons=escalation)

    def _on_final(self, event: ExecutionEvent, session_id: str, execution_id: str, thread_id: str) -> None:
        report = event.data.get("report") or {}
        review = event.data.get("human_review") or {}
        self._persist(session_id, None, report.get("answer", ""), execution_id, status=event.status,
                      human_review=review.get("action"), reviewer=review.get("reviewer_id"))
        self.audit.record("supervisor", "run_completed", execution_id=execution_id, thread_id=thread_id,
                          decision=event.status, actor=review.get("reviewer_id"),
                          details={"route": event.data.get("route"), "report_status": report.get("status"),
                                   "human_review": review.get("action"), "escalation": event.data.get("escalation"),
                                   "delegation": event.data.get("delegation")})

    def _persist(self, session_id: str, question: str | None, answer: str, execution_id: str, **meta) -> None:
        try:
            if question is not None:
                self.store.append_message(session_id, "user", question,
                                          {"architecture": ARCHITECTURE, "execution_id": execution_id})
            self.store.append_message(session_id, "assistant", answer,
                                      {"architecture": ARCHITECTURE, "execution_id": execution_id, **meta})
        except Exception:
            logger.exception("multi-agent: falha ao gravar a conversa (%s)", execution_id)

    def _fallback(self, session_id: str, thread_id: str, execution_id: str, question: str, last_seq: int,
                  kind: str, detail: str) -> Iterator[ExecutionEvent]:
        self.audit.record("supervisor", "run_failed", execution_id=execution_id, thread_id=thread_id,
                          decision=kind, details={"detail": detail[:300]})
        report = CryptoReport(question=question or "(desconhecida)", mode="multi_agent:fallback",
                              status=ReportStatus.FAILED, answer=SAFE_FALLBACK, uncertainties=[f"{kind}: {detail}"],
                              decision_summary=[f"fallback seguro: {kind}"], model=self.model_name)
        self._persist(session_id, None, SAFE_FALLBACK, execution_id, status="failed", fallback=kind)
        yield ExecutionEvent(seq=last_seq + 1, execution_id=execution_id, thread_id=thread_id, type="error",
                             agent="system", status=kind, message="a execução falhou; resposta segura entregue",
                             data={"kind": kind})
        yield ExecutionEvent(seq=last_seq + 2, execution_id=execution_id, thread_id=thread_id, type="final",
                             agent="supervisor", status="failed", message="fallback seguro",
                             data={"report": report.model_dump(mode="json"), "route": None, "status": "failed",
                                   "human_review": None, "escalation": [kind], "protocol": []})

    def audit_trail(self, session_id: str, limit: int = 200):
        return self.audit.list(thread_id=self.thread_id(session_id), limit=limit)


def build_multi_agent_service(*, tool_llm: BaseChatModel, verifier, tools: Sequence[BaseTool], store: ConversationStore,
                              checkpointer, governance: GovernanceSettings, graph_settings: GraphSettings,
                              audit: AuditLog, max_iterations: int, model_name: str | None = None,
                              research_runner=None, verification_clock=None) -> MultiAgentService:
    """Supervisor com checkpointer, revisão humana (``HITL_MODE``), transporte da pesquisa (``RESEARCH_TRANSPORT``),
    guarda de ferramentas, monitor e auditoria."""
    from app.graph.multi_agent.wiring import compile_supervisor, research_runner_for

    monitor = RuntimeMonitor(audit, agent="supervisor")
    graph = compile_supervisor(tool_llm=tool_llm, tools=tools, verifier=verifier, governance=governance,
                               graph_settings=graph_settings, audit=audit, monitor=monitor,
                               max_iterations=max_iterations, checkpointer=checkpointer,
                               research_runner=research_runner or research_runner_for(governance),
                               verification_clock=verification_clock, model_name=model_name)
    return MultiAgentService(graph, store, settings=governance,
                             registry=ThreadRunRegistry(lease_s=governance.run_timeout_s + 60),
                             authorizer=ReviewerAuthorizer.from_settings(governance), monitor=monitor, audit=audit,
                             model_name=model_name)
