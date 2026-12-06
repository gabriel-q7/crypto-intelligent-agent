"""Trilha de auditoria (Stage 3): registro append-only de decisões, mensagens entre agentes e aprovações humanas.

Arquivo SQLite próprio (``data/audit.sqlite3``), separado das conversas e dos checkpoints: a auditoria não pode
sumir quando uma conversa é apagada, e não deve depender da migração do ``ConversationStore``. API e Research Agent
(processos diferentes) escrevem no mesmo arquivo (WAL + ``busy_timeout``).

Cada linha responde "quem decidiu o quê, em qual execução": ``execution_id`` (um turno ou uma retomada),
``thread_id`` (conversa do grafo), ``task_id``/``context_id`` (tarefa A2A), ``agent`` (identidade do agente ou do
revisor), ``event_type``, ``decision`` e ``details`` (JSON público, sem prompts nem raciocínio).
"""

import json
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_events (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    execution_id TEXT,
    thread_id TEXT,
    task_id TEXT,
    context_id TEXT,
    agent TEXT NOT NULL,
    event_type TEXT NOT NULL,
    decision TEXT,
    actor TEXT,
    details TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS audit_thread ON audit_events(thread_id, at);
CREATE INDEX IF NOT EXISTS audit_execution ON audit_events(execution_id, at);
"""
DETAILS_MAX_CHARS = 4000


class AuditEvent(BaseModel):
    id: str
    at: datetime
    execution_id: str | None = None
    thread_id: str | None = None
    task_id: str | None = None
    context_id: str | None = None
    agent: str
    event_type: str
    decision: str | None = None
    actor: str | None = None
    details: dict = {}


class AuditLog:
    """Escrita só por ``record`` (INSERT); não há atualização nem remoção pela aplicação."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def record(self, agent: str, event_type: str, *, execution_id: str | None = None, thread_id: str | None = None,
               task_id: str | None = None, context_id: str | None = None, decision: str | None = None,
               actor: str | None = None, details: dict | None = None) -> AuditEvent:
        event = AuditEvent(id=uuid.uuid4().hex, at=datetime.now(UTC), execution_id=execution_id, thread_id=thread_id,
                           task_id=task_id, context_id=context_id, agent=agent, event_type=event_type,
                           decision=decision, actor=actor, details=details or {})
        payload = json.dumps(event.details, ensure_ascii=False, default=str)[:DETAILS_MAX_CHARS]
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_events (id, at, execution_id, thread_id, task_id, context_id, agent, event_type,"
                " decision, actor, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (event.id, event.at.isoformat(), execution_id, thread_id, task_id, context_id, agent, event_type,
                 decision, actor, payload))
        return event

    def list(self, *, thread_id: str | None = None, execution_id: str | None = None, context_id: str | None = None,
             limit: int = 200) -> list[AuditEvent]:
        """Eventos em ordem cronológica. ``thread_id`` também casa com ``context_id`` (o Research Agent registra a
        tarefa A2A pelo contexto, que é a thread do supervisor)."""
        where, params = [], []
        if thread_id:
            where.append("(thread_id = ? OR context_id = ?)")
            params += [thread_id, thread_id]
        if execution_id:
            where.append("execution_id = ?")
            params.append(execution_id)
        if context_id:
            where.append("context_id = ?")
            params.append(context_id)
        sql = "SELECT id, at, execution_id, thread_id, task_id, context_id, agent, event_type, decision, actor, details" \
              " FROM audit_events"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY at, rowid LIMIT ?"
        params.append(max(1, min(limit, 1000)))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        events = []
        for row in rows:
            try:
                details = json.loads(row[10])
            except json.JSONDecodeError:  # detalhes truncados em DETAILS_MAX_CHARS
                details = {"truncated": row[10]}
            events.append(AuditEvent(id=row[0], at=row[1], execution_id=row[2], thread_id=row[3], task_id=row[4],
                                     context_id=row[5], agent=row[6], event_type=row[7], decision=row[8],
                                     actor=row[9], details=details))
        return events
