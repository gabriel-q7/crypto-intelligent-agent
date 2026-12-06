"""Política de concorrência por thread (Stage 3, double-texting).

- Uma execução ativa por thread: um segundo pedido na mesma thread é REJEITADO (HTTP 409 ``thread_busy``), não
  enfileirado nem mesclado. Assim duas execuções nunca escrevem no mesmo estado do grafo ao mesmo tempo.
- Threads diferentes executam em paralelo (o registro só bloqueia a chave da thread).
- Com revisão humana pendente, nova pergunta também é 409 (``pending_human_review``); a decisão (aprovar,
  rejeitar, editar) é permitida e também passa por este registro, então duas decisões simultâneas não retomam o
  mesmo checkpoint.

O registro é por processo (um worker do uvicorn, como no Dockerfile). A posse tem prazo (``lease_s``): se o
cliente sumir sem que o gerador seja fechado, a thread é liberada depois do prazo em vez de ficar travada.
"""

import threading
import time
import uuid
from dataclasses import dataclass


class ThreadBusyError(RuntimeError):
    def __init__(self, thread_id: str, operation: str) -> None:
        super().__init__(f"a thread já tem uma execução ativa ({operation}); aguarde o fim ou a revisão humana")
        self.thread_id = thread_id
        self.operation = operation


@dataclass
class Lease:
    thread_id: str
    token: str
    operation: str
    started_at: float


class ThreadRunRegistry:
    def __init__(self, lease_s: float = 1800.0, clock=time.monotonic) -> None:
        self.lease_s = lease_s
        self._clock = clock
        self._active: dict[str, Lease] = {}
        self._lock = threading.Lock()

    def acquire(self, thread_id: str, operation: str) -> Lease:
        """Posse exclusiva da thread ou ``ThreadBusyError`` (sem espera)."""
        now = self._clock()
        with self._lock:
            current = self._active.get(thread_id)
            if current and now - current.started_at < self.lease_s:
                raise ThreadBusyError(thread_id, current.operation)
            lease = Lease(thread_id, uuid.uuid4().hex, operation, now)
            self._active[thread_id] = lease
            return lease

    def release(self, lease: Lease) -> None:
        with self._lock:
            current = self._active.get(lease.thread_id)
            if current and current.token == lease.token:
                del self._active[lease.thread_id]

    def active(self) -> dict[str, str]:
        with self._lock:
            return {k: v.operation for k, v in self._active.items()}
