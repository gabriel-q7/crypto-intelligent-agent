"""Agent Card do Research Agent (Stage 3): identidade, interface, capacidades e skill publicados em
``/.well-known/agent-card.json``. O cliente do supervisor confere a skill e os modos de entrada/saída antes de
enviar a tarefa."""

from a2a.types.a2a_pb2 import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentProvider,
    AgentSkill,
    HTTPAuthSecurityScheme,
    SecurityRequirement,
    SecurityScheme,
    StringList,
)
from a2a.utils.constants import PROTOCOL_VERSION_CURRENT, TransportProtocol

from app.a2a.messages import JSON_MEDIA_TYPE, SKILL_ID

AGENT_NAME = "Crypto Research Agent"
AGENT_VERSION = "1.0.0"
SECURITY_SCHEME = "bearer"


def build_research_agent_card(url: str) -> AgentCard:
    """``url``: endereço pelo qual o supervisor alcança o agente (ex.: ``http://research-agent:8001/``)."""
    return AgentCard(
        name=AGENT_NAME,
        description=(
            "Agente especialista de pesquisa do Crypto Intelligence Agent. Recebe uma ResearchTask do supervisor, "
            "coleta evidências SOMENTE com ferramentas de leitura (CoinPaprika ao vivo, snapshots SQLite somente "
            "leitura, base de conhecimento Chroma, cálculo) e devolve um ResearchResult com achados, evidência, "
            "fontes, incertezas e lacunas. Não acessa carteiras, chaves privadas nem executa transações."
        ),
        version=AGENT_VERSION,
        provider=AgentProvider(organization="crypto-intelligent-agent (local)", url=url),
        supported_interfaces=[AgentInterface(url=url, protocol_binding=TransportProtocol.JSONRPC.value,
                                             protocol_version=PROTOCOL_VERSION_CURRENT)],
        capabilities=AgentCapabilities(streaming=True, push_notifications=False),
        # Segredo compartilhado com o supervisor (A2A_AUTH_TOKEN), enviado como Authorization: Bearer.
        security_schemes={SECURITY_SCHEME: SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(
            scheme="Bearer", description="Segredo compartilhado A2A_AUTH_TOKEN"))},
        security_requirements=[SecurityRequirement(schemes={SECURITY_SCHEME: StringList()})],
        default_input_modes=[JSON_MEDIA_TYPE],
        default_output_modes=[JSON_MEDIA_TYPE],
        skills=[AgentSkill(
            id=SKILL_ID,
            name="Pesquisa de mercado cripto com evidência",
            description=(
                "Entrada: crypto.research_task/v1 (pergunta, objetivo, restrições, ativos, fontes esperadas, "
                "contexto; na revisão, instruções da verificação e evidência anterior). Saída: artefato "
                "research-result com crypto.research_result/v1. Execução assíncrona: submitted → working → "
                "completed | failed | rejected."
            ),
            tags=["crypto", "market-data", "research", "read-only", "evidence"],
            examples=["Explique o que é Proof of Stake e qual é o preço atual do BTC.",
                      "Compare a tecnologia da Solana vs Ethereum."],
            input_modes=[JSON_MEDIA_TYPE],
            output_modes=[JSON_MEDIA_TYPE],
        )],
    )


def validate_card(card: AgentCard, expected_url: str | None = None) -> None:
    """O agente remoto precisa anunciar a skill de pesquisa e aceitar/devolver JSON. Com ``expected_url``, toda
    interface anunciada precisa apontar para esse endereço: o cliente envia o token A2A para a URL do card, e um card
    falso não pode desviar a tarefa (nem o token) para outro host."""
    if expected_url is not None:
        wanted = expected_url.rstrip("/")
        urls = [i.url.rstrip("/") for i in card.supported_interfaces]
        if not urls or any(url != wanted for url in urls):
            raise ValueError(f"Agent Card anuncia interface fora de {wanted}: {urls}")
    skill = next((s for s in card.skills if s.id == SKILL_ID), None)
    if skill is None:
        raise ValueError(f"Agent Card sem a skill {SKILL_ID}")
    inputs = list(skill.input_modes) or list(card.default_input_modes)
    outputs = list(skill.output_modes) or list(card.default_output_modes)
    if JSON_MEDIA_TYPE not in inputs or JSON_MEDIA_TYPE not in outputs:
        raise ValueError("Agent Card não aceita/devolve application/json")
