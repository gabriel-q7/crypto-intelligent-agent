"""Monitor de execução (Stage 3): contadores por tipo de ocorrência + registro na auditoria + log.

Tipos monitorados (``MONITORED``): falha de ferramenta, mensagem inválida entre agentes (A2A ou contrato), divergência
entre agentes (verificação contradiz a pesquisa ou pede revisão), erro de execução, falha de checkpoint, suspeita de
prompt injection, pedido fora do escopo (carteira/transação), escalonamento para humano e violação de limite
(ferramenta fora da allowlist, orçamento, timeout).
"""

import logging
import threading
from collections import Counter
from datetime import UTC, datetime

from app.governance.audit import AuditLog

logger = logging.getLogger("app.monitor")

MONITORED = (
    "tool_failure", "invalid_message", "agent_disagreement", "execution_error", "checkpoint_failure",
    "prompt_injection_suspected", "policy_refusal", "human_escalation", "limit_exceeded",
)


class RuntimeMonitor:
    def __init__(self, audit: AuditLog | None = None, *, agent: str = "supervisor") -> None:
        self.audit = audit
        self.agent = agent
        self._counts: Counter[str] = Counter()
        self._last: dict[str, dict] = {}
        self._lock = threading.Lock()

    def record(self, kind: str, *, agent: str | None = None, execution_id: str | None = None,
               thread_id: str | None = None, task_id: str | None = None, context_id: str | None = None,
               **details) -> None:
        if kind not in MONITORED:
            raise ValueError(f"tipo de monitoramento desconhecido: {kind}")
        who = agent or self.agent
        with self._lock:
            self._counts[kind] += 1
            self._last[kind] = {"at": datetime.now(UTC).isoformat(), "agent": who, "thread_id": thread_id,
                                **details}
        logger.warning("monitor kind=%s agent=%s thread=%s details=%s", kind, who, thread_id, details)
        if self.audit is not None:
            try:
                self.audit.record(who, f"monitor:{kind}", execution_id=execution_id, thread_id=thread_id,
                                  task_id=task_id, context_id=context_id, details=details)
            except Exception:  # a auditoria indisponível não pode derrubar a execução; fica no log
                logger.exception("monitor: falha ao gravar auditoria (kind=%s)", kind)

    def snapshot(self) -> dict:
        with self._lock:
            return {"counts": {k: self._counts.get(k, 0) for k in MONITORED}, "last": dict(self._last)}
