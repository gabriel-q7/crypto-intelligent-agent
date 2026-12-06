"""Execução de um turno do supervisor e leitura do resultado."""

import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Overwrite

from app.graph.multi_agent.contracts import ResearchResult, VerificationReport
from app.graph.multi_agent.supervisor import ARCHITECTURE, SUPERVISOR_RECURSION_LIMIT


@dataclass
class MultiAgentRun:
    answer: str
    route: str | None
    status: str | None
    plan: dict = field(default_factory=dict)
    attempts: list[dict] = field(default_factory=list)
    protocol: list[dict] = field(default_factory=list)
    research: ResearchResult | None = None
    verification: VerificationReport | None = None
    single_agent: dict | None = None
    llm_calls: list[dict] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    messages: list[BaseMessage] = field(default_factory=list)
    elapsed_s: float = 0.0

    @property
    def tools(self) -> list[dict]:
        """Ferramentas do turno (todas as tentativas, ou o agente único), no formato de ``ToolUse``."""
        if self.single_agent:
            return list(self.single_agent["tools"])
        return [t.model_dump() for t in self.research.tools_used] if self.research else []

    @property
    def observations(self) -> list[dict]:
        if self.single_agent:
            return list(self.single_agent["observations"])
        return list(self.research.evidence) if self.research else []

    @property
    def revisions(self) -> int:
        return (self.metadata.get("multi_agent") or {}).get("revisions", 0)


def multi_agent_config(thread_id: str | None = None, **metadata) -> RunnableConfig:
    config: RunnableConfig = {"recursion_limit": SUPERVISOR_RECURSION_LIMIT, "tags": [ARCHITECTURE],
                              "metadata": {"architecture": ARCHITECTURE, **metadata}}
    if thread_id:
        config["configurable"] = {"thread_id": thread_id}
    return config


def supervisor_input(question: str, history: Sequence[BaseMessage] = (), session_id: str | None = None,
                     execution_id: str | None = None) -> dict:
    """Entrada de um turno: a pergunta ganha um ``id`` e os campos compartilhados do turno anterior são zerados."""
    turn_id = f"turn-{uuid.uuid4().hex}"
    return {
        "messages": [*history, HumanMessage(content=question, id=turn_id)], "user_query": question,
        "turn_id": turn_id, "session_id": session_id, "history_ids": None, "memory_context": "", "plan": None,
        "task": None, "research": None, "verification": None, "attempts": [], "revision_count": 0, "decision": None,
        "single_agent": None, "final_response": "", "execution_metadata": {}, "protocol": Overwrite([]),
        "llm_calls": Overwrite([]),
        # Stage 3
        "execution_id": execution_id or f"exec-{uuid.uuid4().hex}", "delegation": None, "escalation": [],
        "review": None, "pending_edit": None, "review_round": 0,
    }


def run_multi_agent(graph: CompiledStateGraph, question: str, config: RunnableConfig | None = None,
                    session_id: str | None = None, history: Sequence[BaseMessage] = ()) -> MultiAgentRun:
    """Um turno. Com checkpointer, use ``thread_id_for(sessão, "multi_agent")`` e não passe ``history``."""
    started = time.perf_counter()
    state = graph.invoke(supervisor_input(question, history, session_id), config=config)
    return run_from_values(state, round(time.perf_counter() - started, 3))


def run_from_values(state: dict, elapsed_s: float = 0.0) -> MultiAgentRun:
    """Estado final do supervisor (``invoke`` ou checkpoint) → ``MultiAgentRun``."""
    research, verification = state.get("research"), state.get("verification")
    meta = dict(state.get("execution_metadata") or {})
    return MultiAgentRun(
        answer=state.get("final_response", ""), route=meta.get("route"), status=meta.get("status"),
        plan=dict(state.get("plan") or {}), attempts=list(state.get("attempts") or []),
        protocol=list(state.get("protocol") or []),
        research=ResearchResult.model_validate(research) if research else None,
        verification=VerificationReport.model_validate(verification) if verification else None,
        single_agent=state.get("single_agent"), llm_calls=list(state.get("llm_calls") or []), metadata=meta,
        messages=list(state.get("messages") or []), elapsed_s=elapsed_s,
    )
