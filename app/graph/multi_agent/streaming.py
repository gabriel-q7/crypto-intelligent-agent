"""Execução do supervisor como sequência de ``ExecutionEvent`` (Stage 3): base do SSE da API.

``stream_multi_agent`` roda o grafo com ``stream_mode=["custom", "updates", "values"]``:

- ``custom``: eventos publicados pelos nós (``events.emit``) → numerados e identificados;
- ``updates`` com ``__interrupt__``: a execução pausou na revisão humana → evento ``human_review_required`` com
  o payload público da pausa; o stream termina e a thread fica com o checkpoint pendente;
- fim normal: evento ``final`` com o ``CryptoReport`` (contrato de resposta existente) + rota, status, revisão
  humana e o registro do protocolo.

O mesmo gerador serve para o turno novo (entrada = ``supervisor_input``) e para a retomada
(entrada = ``Command(resume=...)``). ``deadline_s`` é o limite de relógio do turno, checado entre eventos.
"""

import itertools
import time
from collections.abc import Iterator

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from app.graph.multi_agent.events import ExecutionEvent
from app.graph.multi_agent.report import to_crypto_report
from app.graph.multi_agent.run import run_from_values


class RunTimeoutError(TimeoutError):
    """O turno passou do limite de relógio (``RUN_TIMEOUT_S``)."""


def stream_multi_agent(graph: CompiledStateGraph, payload: dict | Command, config: RunnableConfig, *,
                       execution_id: str, thread_id: str, deadline_s: float | None = None,
                       model: str | None = None) -> Iterator[ExecutionEvent]:
    counter = itertools.count(1)

    def event(type_, agent="system", message="", status=None, data=None) -> ExecutionEvent:
        return ExecutionEvent(seq=next(counter), execution_id=execution_id, thread_id=thread_id, type=type_,
                              agent=agent, status=status, message=message, data=data or {})

    resume = isinstance(payload, Command)
    yield event("run_started", "supervisor", "retomada após decisão humana" if resume else "execução iniciada",
                status="running", data={"resume": resume})
    started = time.monotonic()
    interrupted, values = None, {}
    for mode, chunk in graph.stream(payload, config=config, stream_mode=["custom", "updates", "values"]):
        if deadline_s is not None and time.monotonic() - started > deadline_s:
            raise RunTimeoutError(f"execução excedeu {deadline_s:.0f}s")
        if mode == "custom":
            yield event(chunk["type"], chunk.get("agent", "system"), chunk.get("message", ""), chunk.get("status"),
                        chunk.get("data"))
        elif mode == "updates" and "__interrupt__" in chunk:
            interrupted = chunk["__interrupt__"][0].value
        elif mode == "values":
            values = chunk
    if interrupted is not None:
        yield event("human_review_required", "human", "revisão humana necessária antes da entrega",
                    status="pending", data=interrupted)
        return
    run = run_from_values(values, round(time.monotonic() - started, 3))
    report = to_crypto_report(run, values.get("user_query", ""), model)
    yield event("final", "supervisor", "resposta final", status=run.status, data={
        "report": report.model_dump(mode="json"), "route": run.route, "status": run.status,
        "human_review": run.metadata.get("human_review"), "escalation": run.metadata.get("escalation", []),
        "delegation": run.metadata.get("delegation"), "protocol": run.protocol,
        "execution_id": values.get("execution_id"), "elapsed_s": run.elapsed_s,
    })
