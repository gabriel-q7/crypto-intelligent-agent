"""Fábrica do grafo para o LangGraph Agent Server (``langgraph.json`` → ``crypto_supervisor``).

Cada *assistant* é o mesmo grafo com uma configuração (``config["configurable"]``):

| chave | valores | padrão |
|---|---|---|
| ``routing`` | ``auto`` / ``delegate`` / ``direct`` | ``auto`` |
| ``human_review`` | ``on_risk`` / ``always`` / ``off`` | ``HITL_MODE`` |
| ``verify`` | ``true`` / ``false`` | ``true`` |
| ``research_transport`` | ``local`` / ``a2a`` | ``RESEARCH_TRANSPORT`` |
| ``max_revisions`` | 0 / 1 | ``MULTI_AGENT_MAX_REVISIONS`` |

O checkpointer não é passado: a plataforma injeta o dela (Postgres no servidor, memória no ``langgraph dev``), e é
nele que ficam as threads, os ``interrupt()`` da revisão humana e a retomada por ``Command(resume=...)``.
As dependências pesadas (modelos, ferramentas, verificador) são criadas uma vez por processo; os grafos compilados
ficam em cache por configuração.
"""

import logging
import threading
from functools import lru_cache
from typing import Literal

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, ConfigDict

from app.governance.monitor import RuntimeMonitor
from app.graph.multi_agent.wiring import RuntimeParts, build_runtime_parts, compile_supervisor, research_runner_for

logger = logging.getLogger(__name__)

OPTION_KEYS = ("routing", "human_review", "verify", "research_transport", "max_revisions")


class PlatformOptions(BaseModel):
    """Configuração de um assistant (validada: valor desconhecido é erro, não é ignorado)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    routing: Literal["auto", "delegate", "direct"] = "auto"
    human_review: Literal["on_risk", "always", "off"] | None = None
    verify: bool = True
    research_transport: Literal["local", "a2a"] | None = None
    max_revisions: Literal[0, 1] | None = None

    @classmethod
    def from_config(cls, config: RunnableConfig | None) -> "PlatformOptions":
        configurable = (config or {}).get("configurable") or {}
        return cls(**{key: configurable[key] for key in OPTION_KEYS if configurable.get(key) is not None})


_parts: RuntimeParts | None = None
_parts_lock = threading.Lock()


def runtime_parts() -> RuntimeParts:
    global _parts
    with _parts_lock:
        if _parts is None:
            _parts = build_runtime_parts()
        return _parts


def set_runtime_parts(parts: RuntimeParts | None) -> None:
    """Testes: injeta dependências falsas (ou limpa o cache)."""
    global _parts
    with _parts_lock:
        _parts = parts
    compiled.cache_clear()


@lru_cache(maxsize=16)
def compiled(options: PlatformOptions) -> CompiledStateGraph:
    parts = runtime_parts()
    monitor = RuntimeMonitor(parts.audit, agent="supervisor")
    logger.info("agent server: compilando supervisor %s", options.model_dump())
    return compile_supervisor(
        tool_llm=parts.tool_llm, tools=parts.tools, verifier=parts.verifier, governance=parts.governance,
        graph_settings=parts.graph_settings, audit=parts.audit, monitor=monitor, max_iterations=parts.max_iterations,
        research_runner=research_runner_for(parts.governance, options.research_transport),
        human_review=options.human_review, routing=options.routing, verify=options.verify,
        max_revisions=options.max_revisions, platform=True, model_name=parts.model_name)


def make_supervisor(config: RunnableConfig) -> CompiledStateGraph:
    """Ponto de entrada do ``langgraph.json``."""
    return compiled(PlatformOptions.from_config(config))
