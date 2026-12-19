"""Configuração da aplicação lida de variáveis de ambiente (.env)."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Raiz do projeto: caminhos relativos da configuração (corpus, índice, benchmarks) são
# resolvidos a partir dela, e não da pasta em que o comando foi executado.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

load_dotenv(PROJECT_ROOT / ".env")


def project_path(path: str | Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else PROJECT_ROOT / path


@dataclass(frozen=True)
class Settings:
    ollama_model: str = "gemma4:e2b"
    ollama_base_url: str = "http://localhost:11434"
    ollama_temperature: float = 0.0
    ollama_request_timeout: float = 300.0
    # Raciocínio interno ("thinking") de modelos que suportam, ex.: gemma4.
    # None = padrão do modelo; False desliga (menos tokens, menor latência).
    # Padrão False: no benchmark o thinking não melhorou a acurácia e aumentou a latência.
    ollama_reasoning: bool | None = False
    # Janela de contexto. O padrão do Ollama (4096) trunca em silêncio o prompt do agente ReAct
    # (PTCF + exemplos + ferramentas + histórico + observações).
    ollama_num_ctx: int = 8192


def parse_optional_bool(value: str | None) -> bool | None:
    """'true'/'false' (e variações) -> bool; vazio ou ausente -> None."""
    if value is None or not value.strip():
        return None
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes", "on"}:
        return True
    if normalized in {"false", "0", "no", "off"}:
        return False
    raise ValueError(f"valor booleano inválido: {value!r}")


def get_settings() -> Settings:
    defaults = Settings()
    return Settings(
        ollama_model=os.getenv("OLLAMA_MODEL", defaults.ollama_model),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", defaults.ollama_base_url),
        ollama_temperature=float(os.getenv("OLLAMA_TEMPERATURE", defaults.ollama_temperature)),
        ollama_request_timeout=float(
            os.getenv("OLLAMA_REQUEST_TIMEOUT", defaults.ollama_request_timeout)
        ),
        # Ausente -> padrão do projeto (False); vazio -> padrão do modelo (None).
        ollama_reasoning=(
            defaults.ollama_reasoning
            if "OLLAMA_REASONING" not in os.environ
            else parse_optional_bool(os.environ["OLLAMA_REASONING"])
        ),
        ollama_num_ctx=int(os.getenv("OLLAMA_NUM_CTX") or defaults.ollama_num_ctx),
    )


def _env_float(name: str, default: float) -> float:
    return float(os.getenv(name) or default)


def _env_int(name: str, default: int) -> int:
    return int(os.getenv(name) or default)


@dataclass(frozen=True)
class CoinPaprikaSettings:
    # Plano gratuito não exige chave; com chave, use a URL do plano pago (api-pro).
    base_url: str = "https://api.coinpaprika.com/v1"
    api_key: str | None = None
    timeout_s: float = 15.0
    max_retries: int = 2
    # Espera máxima aceitável por Retry-After antes de desistir (cota mensal reseta em dias).
    max_retry_wait_s: float = 10.0


def get_coinpaprika_settings() -> CoinPaprikaSettings:
    defaults = CoinPaprikaSettings()
    return CoinPaprikaSettings(
        base_url=os.getenv("COINPAPRIKA_BASE_URL") or defaults.base_url,
        api_key=os.getenv("COINPAPRIKA_API_KEY") or None,
        timeout_s=_env_float("COINPAPRIKA_TIMEOUT", defaults.timeout_s),
        max_retries=_env_int("COINPAPRIKA_MAX_RETRIES", defaults.max_retries),
        max_retry_wait_s=_env_float("COINPAPRIKA_MAX_RETRY_WAIT", defaults.max_retry_wait_s),
    )


@dataclass(frozen=True)
class AgentSettings:
    max_iterations: int = 6
    max_execution_time_s: float = 600.0
    memory_max_turns: int = 4
    memory_max_chars: int = 3000


def get_agent_settings() -> AgentSettings:
    defaults = AgentSettings()
    return AgentSettings(
        max_iterations=_env_int("AGENT_MAX_ITERATIONS", defaults.max_iterations),
        max_execution_time_s=_env_float("AGENT_MAX_EXECUTION_TIME", defaults.max_execution_time_s),
        memory_max_turns=_env_int("MEMORY_MAX_TURNS", defaults.memory_max_turns),
        memory_max_chars=_env_int("MEMORY_MAX_CHARS", defaults.memory_max_chars),
    )


@dataclass(frozen=True)
class KnowledgeSettings:
    embedding_model: str = "nomic-embed-text"
    corpus_dir: str = "knowledge/corpus"
    store_dir: str = "data/chroma"
    collection: str = "crypto_knowledge"
    chunk_size: int = 800
    chunk_overlap: int = 120
    top_k: int = 3
    # Stage 4: "chroma" (embutido, data/chroma) ou "pgvector" (PostgreSQL; vector store de produção).
    vector_backend: str = "chroma"
    # DSN SQLAlchemy/psycopg do banco com pgvector, ex.: postgresql+psycopg://postgres:senha@postgres:5432/knowledge
    pgvector_dsn: str = ""


VECTOR_BACKENDS = ("chroma", "pgvector")


def get_knowledge_settings() -> KnowledgeSettings:
    defaults = KnowledgeSettings()
    backend = os.getenv("VECTOR_BACKEND") or defaults.vector_backend
    if backend not in VECTOR_BACKENDS:
        raise ValueError(f"VECTOR_BACKEND deve ser um de {VECTOR_BACKENDS}")
    dsn = os.getenv("PGVECTOR_DSN", defaults.pgvector_dsn)
    if backend == "pgvector" and not dsn:
        raise ValueError("VECTOR_BACKEND=pgvector exige PGVECTOR_DSN")
    return KnowledgeSettings(
        embedding_model=os.getenv("EMBEDDING_MODEL") or defaults.embedding_model,
        corpus_dir=os.getenv("KNOWLEDGE_CORPUS_DIR") or defaults.corpus_dir,
        store_dir=os.getenv("VECTOR_STORE_DIR") or defaults.store_dir,
        collection=os.getenv("KNOWLEDGE_COLLECTION") or defaults.collection,
        chunk_size=_env_int("KNOWLEDGE_CHUNK_SIZE", defaults.chunk_size),
        chunk_overlap=_env_int("KNOWLEDGE_CHUNK_OVERLAP", defaults.chunk_overlap),
        top_k=_env_int("KNOWLEDGE_TOP_K", defaults.top_k),
        vector_backend=backend,
        pgvector_dsn=dsn,
    )


@dataclass(frozen=True)
class ConversationSettings:
    # SQLite: fonte da verdade de sessões, mensagens, resumos e análises.
    db_path: str = "data/conversations.sqlite3"
    # Janela curta: últimas N mensagens (usuário + assistente) enviadas ao modelo.
    window_messages: int = 10
    # Resumo: disparado quando há pelo menos N mensagens fora da janela ainda não resumidas.
    summary_trigger_messages: int = 4
    summary_max_chars: int = 1500
    # Orçamento de contexto da conversa (tokens estimados) dentro de OLLAMA_NUM_CTX.
    context_budget_tokens: int = 3000
    # Memória longa (Mem0 sobre Chroma): diretório e coleção próprios, separados do corpus.
    memory_store_dir: str = "data/memory_chroma"
    memory_collection: str = "conversation_memory"
    # Histórico interno do Mem0 (eventos ADD/UPDATE/DELETE), em SQLite separado.
    memory_history_db: str = "data/mem0_history.sqlite3"
    # Dimensão do nomic-embed-text.
    embedding_dims: int = 768
    memory_top_k: int = 3
    # Score mínimo de similaridade do Mem0 para uma memória entrar no contexto.
    memory_min_score: float = 0.3
    # Extração semântica (Mem0 infer=True) em segundo plano; desligável.
    memory_extraction: bool = True
    # Resultado anterior com dados mais antigos que isso é sempre rotulado como histórico.
    stale_after_minutes: int = 15


def get_conversation_settings() -> ConversationSettings:
    defaults = ConversationSettings()
    return ConversationSettings(
        db_path=os.getenv("CONVERSATION_DB_PATH") or defaults.db_path,
        window_messages=_env_int("MEMORY_WINDOW_MESSAGES", defaults.window_messages),
        summary_trigger_messages=_env_int("SUMMARY_TRIGGER_MESSAGES", defaults.summary_trigger_messages),
        summary_max_chars=_env_int("SUMMARY_MAX_CHARS", defaults.summary_max_chars),
        context_budget_tokens=_env_int("CONTEXT_BUDGET_TOKENS", defaults.context_budget_tokens),
        memory_store_dir=os.getenv("MEMORY_STORE_DIR") or defaults.memory_store_dir,
        memory_collection=os.getenv("MEMORY_COLLECTION") or defaults.memory_collection,
        memory_history_db=os.getenv("MEMORY_HISTORY_DB") or defaults.memory_history_db,
        embedding_dims=_env_int("EMBEDDING_DIMS", defaults.embedding_dims),
        memory_top_k=_env_int("MEMORY_TOP_K", defaults.memory_top_k),
        memory_min_score=_env_float("MEMORY_MIN_SCORE", defaults.memory_min_score),
        memory_extraction=parse_optional_bool(os.getenv("MEMORY_EXTRACTION")) is not False,
        stale_after_minutes=_env_int("STALE_AFTER_MINUTES", defaults.stale_after_minutes),
    )


# Fase 4: ids CoinPaprika coletados por padrão em POST /market-data/ingest.
DEFAULT_MARKET_ASSETS = (
    "btc-bitcoin", "eth-ethereum", "usdt-tether", "bnb-binance-coin", "sol-solana",
    "xrp-xrp", "usdc-usd-coin", "ada-cardano", "doge-dogecoin", "trx-tron",
)


@dataclass(frozen=True)
class MarketDataSettings:
    # Banco SQLite próprio dos snapshots de mercado (separado das conversas da Fase 3).
    db_path: str = "data/market.sqlite3"
    default_assets: tuple[str, ...] = DEFAULT_MARKET_ASSETS
    # Text-to-Query: teto de linhas devolvidas e tempo máximo de execução de uma consulta.
    query_max_rows: int = 50
    query_timeout_s: float = 2.0


def get_market_data_settings() -> MarketDataSettings:
    defaults = MarketDataSettings()
    assets = os.getenv("MARKET_DATA_ASSETS")
    return MarketDataSettings(
        db_path=os.getenv("MARKET_DB_PATH") or defaults.db_path,
        default_assets=tuple(a.strip() for a in assets.split(",") if a.strip()) if assets else defaults.default_assets,
        query_max_rows=_env_int("TEXT_TO_SQL_MAX_ROWS", defaults.query_max_rows),
        query_timeout_s=_env_float("TEXT_TO_SQL_TIMEOUT", defaults.query_timeout_s),
    )


@dataclass(frozen=True)
class RetrievalSettings:
    # auto: reescreve só quando a busca original é fraca; always/never: para avaliação.
    rewrite_mode: str = "auto"
    # Distâncias de cosseno (0 = idêntico), calibradas com nomic-embed-text sobre o corpus atual
    # (docs/phase-4-evidence.md): buscas boas tiveram melhor trecho em 0,20-0,31; falhas de
    # vocabulário, 0,34-0,39; assunto ausente do corpus, acima de 0,43.
    # Melhor trecho acima disso: a pergunta é reescrita (modo auto).
    rewrite_trigger_distance: float = 0.33
    # Trechos acima disso não contam como evidência; sem nenhum abaixo → no_relevant_documents.
    relevance_max_distance: float = 0.38
    top_k: int = 3


def get_retrieval_settings() -> RetrievalSettings:
    defaults = RetrievalSettings()
    mode = (os.getenv("RETRIEVAL_REWRITE_MODE") or defaults.rewrite_mode).strip().lower()
    if mode not in {"auto", "always", "never"}:
        raise ValueError(f"RETRIEVAL_REWRITE_MODE inválido: {mode!r} (auto, always, never)")
    return RetrievalSettings(
        rewrite_mode=mode,
        rewrite_trigger_distance=_env_float("RETRIEVAL_REWRITE_DISTANCE", defaults.rewrite_trigger_distance),
        relevance_max_distance=_env_float("RETRIEVAL_MAX_DISTANCE", defaults.relevance_max_distance),
        top_k=_env_int("KNOWLEDGE_TOP_K", defaults.top_k),
    )


@dataclass(frozen=True)
class VerificationSettings:
    # Checagem de coerência lógica via LLM (as regras determinísticas rodam sempre).
    coherence_llm: bool = True
    # Evidências comparadas por afirmação (seleção por relevância, não todas contra todas).
    evidence_per_claim: int = 3


def get_verification_settings() -> VerificationSettings:
    defaults = VerificationSettings()
    return VerificationSettings(
        coherence_llm=parse_optional_bool(os.getenv("VERIFICATION_COHERENCE_LLM")) is not False,
        evidence_per_claim=_env_int("VERIFICATION_EVIDENCE_PER_CLAIM", defaults.evidence_per_claim),
    )


@dataclass(frozen=True)
class GraphSettings:
    # Projeto 2 (LangGraph): checkpoints do grafo (estado de execução por thread_id). Arquivo próprio, separado das
    # conversas (fonte da verdade das mensagens), do Mem0, do Chroma e dos snapshots de mercado.
    checkpoint_db_path: str = "data/langgraph_checkpoints.sqlite3"
    # Reflexion: ciclos reflexão → revisão por turno. Pequeno e limitado (cada ciclo custa 2+ chamadas ao modelo
    # e uma verificação completa); valores fora de 0..REFLEXION_MAX_LIMIT são recusados.
    reflexion_max_reflections: int = 1
    # Stage 2 (multiagente): revisões pedidas pelo supervisor à pesquisa por turno (0 ou 1; o enunciado limita a
    # uma) e limites de idade da evidência para o agente de verificação.
    multi_agent_max_revisions: int = 1
    multi_agent_live_max_age_minutes: int = 60
    multi_agent_snapshot_max_age_hours: int = 24


REFLEXION_MAX_LIMIT = 3
MULTI_AGENT_MAX_REVISIONS = 1


def get_graph_settings() -> GraphSettings:
    defaults = GraphSettings()
    reflections = _env_int("GRAPH_REFLEXION_MAX_REFLECTIONS", defaults.reflexion_max_reflections)
    if not 0 <= reflections <= REFLEXION_MAX_LIMIT:
        raise ValueError(f"GRAPH_REFLEXION_MAX_REFLECTIONS deve estar entre 0 e {REFLEXION_MAX_LIMIT}")
    revisions = _env_int("GRAPH_MULTI_AGENT_MAX_REVISIONS", defaults.multi_agent_max_revisions)
    if not 0 <= revisions <= MULTI_AGENT_MAX_REVISIONS:
        raise ValueError(f"GRAPH_MULTI_AGENT_MAX_REVISIONS deve estar entre 0 e {MULTI_AGENT_MAX_REVISIONS}")
    return GraphSettings(
        checkpoint_db_path=os.getenv("GRAPH_CHECKPOINT_DB_PATH", defaults.checkpoint_db_path),
        reflexion_max_reflections=reflections,
        multi_agent_max_revisions=revisions,
        multi_agent_live_max_age_minutes=_env_int("GRAPH_MULTI_AGENT_LIVE_MAX_AGE_MINUTES",
                                                  defaults.multi_agent_live_max_age_minutes),
        multi_agent_snapshot_max_age_hours=_env_int("GRAPH_MULTI_AGENT_SNAPSHOT_MAX_AGE_HOURS",
                                                    defaults.multi_agent_snapshot_max_age_hours),
    )


RESEARCH_TRANSPORTS = ("local", "a2a")
HITL_MODES = ("always", "on_risk", "off")


@dataclass(frozen=True)
class GovernanceSettings:
    # Stage 3: transporte da delegação supervisor → pesquisa. "local" chama o subgrafo no mesmo processo (testes,
    # avaliação); "a2a" envia a tarefa ao Research Agent hospedado em outro processo (protocolo A2A).
    research_transport: str = "local"
    research_a2a_url: str = "http://localhost:8001"
    a2a_task_timeout_s: float = 600.0
    a2a_poll_interval_s: float = 1.0
    # Segredo compartilhado supervisor ↔ Research Agent (Authorization: Bearer). O servidor A2A não sobe sem ele;
    # só o Agent Card e /health ficam públicos.
    a2a_auth_token: str = ""
    # Tarefas simultâneas aceitas pelo Research Agent; acima disso a tarefa é rejeitada (estado "rejected").
    a2a_max_concurrent_tasks: int = 2
    # Revisão humana antes da entrega: "on_risk" (padrão: só status diferente de complete ou escalonamento),
    # "always" (toda resposta) ou "off" (sem interrupção).
    hitl_mode: str = "on_risk"
    # Revisores autorizados: "revisor:token,outro:token2". Vazio = nenhum revisor (decisões recusadas).
    reviewer_tokens: str = ""
    # Stage 4 (Agent Server): clientes autorizados a perguntar, "usuario:token,outro:token2". Revisores também
    # perguntam. Vazio = só revisores acessam (falha fechada).
    platform_api_tokens: str = ""
    # Limites de execução: turno inteiro (relógio), cada ferramenta, chamadas de ferramenta por tarefa e tamanho
    # de uma observação.
    run_timeout_s: float = 900.0
    tool_timeout_s: float = 60.0
    max_tool_calls_per_task: int = 16
    max_observation_chars: int = 20000
    # Rodadas de edição humana por turno (cada uma passa por nova verificação).
    max_edit_rounds: int = 2
    # Novas pesquisas pedidas pelo revisor por turno (opção "pesquisar de novo"); 0 tira a opção.
    max_human_retries: int = 1
    audit_db_path: str = "data/audit.sqlite3"

    def reviewers(self) -> dict[str, str]:
        """token → identidade do revisor."""
        return _token_map(self.reviewer_tokens)

    def api_users(self) -> dict[str, str]:
        """token → identidade do cliente do Agent Server."""
        return _token_map(self.platform_api_tokens)


def _token_map(raw: str) -> dict[str, str]:
    pairs = (item.split(":", 1) for item in raw.split(",") if ":" in item)
    return {token.strip(): who.strip() for who, token in pairs if who.strip() and token.strip()}


# Valores de exemplo de versões antigas do .env.example ("troque-este-token"): nunca valem como segredo.
PLACEHOLDER_SECRET = re.compile(r"^(troque|change-?me)\b", re.IGNORECASE)


def validate_secrets(settings: "GovernanceSettings") -> None:
    """Falha na carga da configuração quando um segredo é de exemplo ou quando cliente e revisor dividem token.

    ``resolve_user`` confere revisores primeiro: um token nas duas listas daria permissão de revisor ao cliente.
    """
    reviewers, clients = settings.reviewers(), settings.api_users()
    if shared := set(reviewers) & set(clients):
        names = sorted(clients[t] for t in shared)
        raise ValueError(f"PLATFORM_API_TOKENS e REVIEWER_TOKENS usam o mesmo token (clientes: {', '.join(names)}); "
                         "use tokens diferentes (make env gera tokens aleatórios)")
    named = [("REVIEWER_TOKENS", t) for t in reviewers] + [("PLATFORM_API_TOKENS", t) for t in clients]
    named.append(("A2A_AUTH_TOKEN", settings.a2a_auth_token))
    if bad := sorted({var for var, token in named if token and PLACEHOLDER_SECRET.match(token)}):
        raise ValueError(f"{', '.join(bad)} com valor de exemplo; troque por segredos reais (make env gera tokens aleatórios)")


def get_governance_settings() -> GovernanceSettings:
    defaults = GovernanceSettings()
    transport = os.getenv("RESEARCH_TRANSPORT") or defaults.research_transport
    if transport not in RESEARCH_TRANSPORTS:
        raise ValueError(f"RESEARCH_TRANSPORT deve ser um de {RESEARCH_TRANSPORTS}")
    mode = os.getenv("HITL_MODE") or defaults.hitl_mode
    if mode not in HITL_MODES:
        raise ValueError(f"HITL_MODE deve ser um de {HITL_MODES}")
    settings = GovernanceSettings(
        research_transport=transport,
        research_a2a_url=os.getenv("RESEARCH_A2A_URL") or defaults.research_a2a_url,
        a2a_auth_token=(os.getenv("A2A_AUTH_TOKEN") or defaults.a2a_auth_token).strip(),
        a2a_task_timeout_s=_env_float("A2A_TASK_TIMEOUT_S", defaults.a2a_task_timeout_s),
        a2a_poll_interval_s=_env_float("A2A_POLL_INTERVAL_S", defaults.a2a_poll_interval_s),
        a2a_max_concurrent_tasks=_env_int("A2A_MAX_CONCURRENT_TASKS", defaults.a2a_max_concurrent_tasks),
        hitl_mode=mode,
        reviewer_tokens=os.getenv("REVIEWER_TOKENS", defaults.reviewer_tokens),
        platform_api_tokens=os.getenv("PLATFORM_API_TOKENS", defaults.platform_api_tokens),
        run_timeout_s=_env_float("RUN_TIMEOUT_S", defaults.run_timeout_s),
        tool_timeout_s=_env_float("TOOL_TIMEOUT_S", defaults.tool_timeout_s),
        max_tool_calls_per_task=_env_int("MAX_TOOL_CALLS_PER_TASK", defaults.max_tool_calls_per_task),
        max_observation_chars=_env_int("MAX_OBSERVATION_CHARS", defaults.max_observation_chars),
        max_edit_rounds=_env_int("HITL_MAX_EDIT_ROUNDS", defaults.max_edit_rounds),
        max_human_retries=_env_int("HITL_MAX_RETRIES", defaults.max_human_retries),
        audit_db_path=os.getenv("AUDIT_DB_PATH", defaults.audit_db_path),
    )
    if min(settings.run_timeout_s, settings.tool_timeout_s, settings.a2a_task_timeout_s) <= 0:
        raise ValueError("timeouts devem ser positivos")
    if settings.max_tool_calls_per_task < 1 or settings.a2a_max_concurrent_tasks < 1:
        raise ValueError("limites de execução devem ser >= 1")
    validate_secrets(settings)
    return settings


DEPLOYMENT_ENVIRONMENTS = ("dev", "test", "staging", "production")


@dataclass(frozen=True)
class ObservabilitySettings:
    # Stage 4: ambiente nos metadados dos traces (filtro no LangSmith). O projeto e a chave são do próprio SDK
    # (LANGSMITH_PROJECT, LANGSMITH_API_KEY, LANGSMITH_TRACING).
    environment: str = "dev"
    # Decisões da revisão humana viram feedback "human_review" no run do turno (só com tracing ligado).
    review_feedback: bool = True


def get_observability_settings() -> ObservabilitySettings:
    defaults = ObservabilitySettings()
    environment = os.getenv("DEPLOYMENT_ENVIRONMENT") or defaults.environment
    if environment not in DEPLOYMENT_ENVIRONMENTS:
        raise ValueError(f"DEPLOYMENT_ENVIRONMENT deve ser um de {DEPLOYMENT_ENVIRONMENTS}")
    feedback = os.getenv("LANGSMITH_REVIEW_FEEDBACK", "true").strip().lower() not in ("0", "false", "no", "off")
    return ObservabilitySettings(environment=environment, review_feedback=feedback)
