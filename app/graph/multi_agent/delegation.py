"""Delegação supervisor → pesquisa (Stage 3): o mesmo contrato com dois transportes.

- ``LocalResearchRunner``: chama o subgrafo de pesquisa no mesmo processo (comportamento do Stage 2; testes e
  avaliação offline).
- ``A2AResearchRunner`` (``app/a2a/client.py``): envia a ``ResearchTask`` ao Research Agent hospedado em outro
  processo pelo protocolo A2A e recebe o ``ResearchResult`` como artefato.

Os dois recebem um ``DelegationContext`` (thread, execução, callback de status). O A2A converte toda falha em
``ResearchDelegationError`` tipado; o ``LocalResearchRunner`` **não** converte: exceção do subgrafo (erro do Ollama,
``GraphRecursionError``) sobe e derruba o turno (pendência da revisão de 2026-12-17). O supervisor nunca trata falha de delegação como sucesso: vira lacuna declarada,
status ``failed`` e escalonamento para revisão humana.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

from langgraph.graph.state import CompiledStateGraph

from app.graph.multi_agent.contracts import ResearchResult, ResearchTask
from app.graph.multi_agent.research import STEP_LABEL, run_research

DelegationFailure = Literal["unreachable", "invalid_card", "rejected", "failed", "canceled", "timeout",
                            "invalid_artifact", "invalid_task", "error"]


class ResearchDelegationError(RuntimeError):
    def __init__(self, kind: DelegationFailure, message: str, *, task_id: str | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.task_id = task_id


@dataclass
class DelegationContext:
    thread_id: str | None = None
    execution_id: str | None = None
    # Recebe dicts públicos: {"state": ..., "message": ..., "task_id": ..., "context_id": ...}
    on_status: Callable[[dict], None] = field(default=lambda status: None)
    # Preenchido pelo transporte A2A: ids da tarefa remota (para auditoria e protocolo).
    task_id: str | None = None
    context_id: str | None = None
    transport: str = "local"


class ResearchRunner(Protocol):
    transport: str

    def __call__(self, task: ResearchTask, context: DelegationContext) -> ResearchResult: ...


class LocalResearchRunner:
    transport = "local"

    def __init__(self, graph: CompiledStateGraph, max_iterations: int) -> None:
        self.graph = graph
        self.max_iterations = max_iterations

    def __call__(self, task: ResearchTask, context: DelegationContext) -> ResearchResult:
        def on_step(node: str) -> None:
            context.on_status({"state": "working", "message": STEP_LABEL.get(node, node)})

        return run_research(self.graph, task, self.max_iterations, on_step=on_step)
