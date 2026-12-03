"""Composição multiagente (Stage 2 do projeto 2): supervisor hierárquico + agentes de pesquisa e verificação.

Sobre os mesmos componentes do agente único (ferramentas, verificador NLI, memória, checkpointer). Ver
docs/projeto-2-langgraph/multi-agent-architecture.md e agent-cooperation-protocol.md.
"""

from app.graph.multi_agent.research import build_research_graph, run_research
from app.graph.multi_agent.run import MultiAgentRun, multi_agent_config, run_multi_agent
from app.graph.multi_agent.supervisor import ARCHITECTURE, build_supervisor_graph, plan_request
from app.graph.multi_agent.verification import build_verification_graph, run_verification

__all__ = ["ARCHITECTURE", "MultiAgentRun", "build_research_graph", "build_supervisor_graph",
           "build_verification_graph", "multi_agent_config", "plan_request", "run_multi_agent", "run_research",
           "run_verification"]
