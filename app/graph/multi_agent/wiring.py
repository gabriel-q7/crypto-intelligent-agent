"""Montagem compartilhada do supervisor (Stage 4).

A API própria (``AppContainer`` → ``build_multi_agent_service``), o Research Agent A2A e o LangGraph Agent Server
(``app/platform/graphs.py``) precisam montar as mesmas peças: modelos, ferramentas somente leitura, verificador,
auditoria, monitor e o grafo com os mesmos parâmetros de governança. Este módulo concentra isso para que os três
caminhos não divirjam.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.graph.state import CompiledStateGraph

from app.config import (
    GovernanceSettings,
    GraphSettings,
    ObservabilitySettings,
    get_agent_settings,
    get_governance_settings,
    get_graph_settings,
    get_knowledge_settings,
    get_market_data_settings,
    get_observability_settings,
    get_retrieval_settings,
    get_settings,
    get_verification_settings,
    project_path,
)
from app.governance.audit import AuditLog
from app.governance.monitor import RuntimeMonitor
from app.observability.tracing import TRACE_TAGS, base_metadata


@dataclass
class RuntimeParts:
    """Dependências reais de um processo (sem conversa persistente nem Mem0)."""

    json_llm: BaseChatModel
    tool_llm: BaseChatModel
    tools: list[BaseTool]
    governance: GovernanceSettings
    graph_settings: GraphSettings
    max_iterations: int
    model_name: str
    audit: AuditLog
    verifier: object | None = None
    extras: dict = field(default_factory=dict)


def build_tools(json_llm: BaseChatModel, *, knowledge=None, coinpaprika=None) -> list[BaseTool]:
    """As 9 ferramentas somente leitura do projeto (CoinPaprika, snapshots SQLite, RAG, cálculo)."""
    from app.agents.factory import KnowledgeSearcher, build_agent_tools
    from app.integrated.tools import structured_tools
    from app.market_data.store import MarketDataStore
    from app.market_data.text_to_query import TextToQueryService
    from app.retrieval.agent import RetrievalAgent
    from app.retrieval.rewriter import QueryRewriter
    from app.tools.coinpaprika import CoinPaprikaClient

    knowledge = knowledge or KnowledgeSearcher(get_knowledge_settings())
    market = get_market_data_settings()
    text_to_query = TextToQueryService(json_llm, MarketDataStore(project_path(market.db_path)), market)
    retrieval = RetrievalAgent(knowledge.index, QueryRewriter(json_llm), get_retrieval_settings())
    return structured_tools(build_agent_tools(coinpaprika or CoinPaprikaClient(), knowledge, retrieval, text_to_query,
                                              profile=True))


def build_runtime_parts(*, with_verifier: bool = True) -> RuntimeParts:
    from app.services.llm import build_llm
    from app.verification.service import VerificationService

    settings, governance = get_settings(), get_governance_settings()
    json_llm, tool_llm = build_llm(settings), build_llm(settings, json_mode=False)
    verifier = None
    if with_verifier:
        verification = get_verification_settings()
        verifier = VerificationService(json_llm, verification.coherence_llm, verification.evidence_per_claim)
    return RuntimeParts(json_llm=json_llm, tool_llm=tool_llm, tools=build_tools(json_llm), governance=governance,
                        graph_settings=get_graph_settings(), max_iterations=get_agent_settings().max_iterations,
                        model_name=settings.ollama_model, audit=AuditLog(project_path(governance.audit_db_path)),
                        verifier=verifier)


def research_runner_for(governance: GovernanceSettings, transport: str | None = None):
    """``None`` = subgrafo local (montado pelo supervisor); ``a2a`` = cliente do Research Agent remoto."""
    if (transport or governance.research_transport) == "a2a":
        from app.a2a.client import A2AResearchRunner

        return A2AResearchRunner(governance.research_a2a_url, governance)
    return None


def compile_supervisor(*, tool_llm: BaseChatModel, tools: Sequence[BaseTool], verifier, governance: GovernanceSettings,
                       graph_settings: GraphSettings, audit: AuditLog, monitor: RuntimeMonitor, max_iterations: int,
                       checkpointer=None, research_runner=None, human_review: str | None = None,
                       routing: str = "auto", verify: bool = True, max_revisions: int | None = None,
                       platform: bool = False, verification_clock=None, model_name: str | None = None,
                       observability: ObservabilitySettings | None = None) -> CompiledStateGraph:
    """O mesmo grafo para a API e para o Agent Server. ``platform=True``: entrada por ``messages`` (nó ``intake``)
    e checkpointer injetado pelo runtime. O grafo leva os metadados/tags de rastreamento do Stage 4
    (``app/observability/tracing.py``) em todo trace."""
    from app.graph.multi_agent.supervisor import build_supervisor_graph

    observability = observability or get_observability_settings()
    clock = {"verification_clock": verification_clock} if verification_clock else {}
    mode = human_review or governance.hitl_mode
    graph = build_supervisor_graph(
        tool_llm, tools, verifier=verifier, routing=routing, verify=verify,
        max_revisions=max_revisions, max_iterations=max_iterations, checkpointer=checkpointer,
        settings=graph_settings, research_runner=research_runner,
        human_review=mode, governance=governance, monitor=monitor, audit=audit,
        intake=platform, runtime_checkpointer=platform, review_feedback=observability.review_feedback, **clock)
    transport = getattr(research_runner, "transport", None) or "local"
    metadata = base_metadata(environment=observability.environment, model=model_name, research_transport=transport,
                             hitl_mode=mode, routing=routing, verify=verify,
                             runtime="agent_server" if platform else "api")
    return graph.with_config(tags=list(TRACE_TAGS), metadata=metadata)
