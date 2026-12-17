"""Menor privilégio, limites de execução e escopo (Stage 3).

- ``AGENT_TOOL_POLICY``: allowlist de ferramentas por agente. Supervisor e verificação não têm ferramentas; pesquisa,
  agente único e agente integrado (Fase 5) têm só as 9 ferramentas de leitura (CoinPaprika ao vivo, SQLite somente leitura via
  Text-to-Query, Chroma, cálculo). Não existe ferramenta de escrita, carteira, chave ou transação no projeto, e
  ``filter_tools`` recusa qualquer ferramenta cujo nome/descrição indique essa capacidade.
- ``make_tool_guard``: ``wrap_tool_call`` do ``ToolNode`` que aplica, em cada chamada, allowlist, orçamento de
  chamadas por tarefa, timeout por ferramenta, limite de tamanho da observação e neutralização de prompt injection
  (``untrusted.sanitize_observation``). Falhas e violações vão para o ``RuntimeMonitor``.
- ``check_request_scope``: pedidos de executar transação, mexer em carteira ou usar chave privada são recusados
  antes de qualquer chamada ao modelo (resposta fixa + auditoria).
"""

import json
import logging
import re
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool

from app.config import GovernanceSettings
from app.governance.monitor import RuntimeMonitor
from app.governance.untrusted import sanitize_observation
from app.integrated.tools import TOOL_CATEGORY
from app.tools.market_tools import error_observation, to_json

logger = logging.getLogger(__name__)

READ_ONLY_TOOLS = frozenset(TOOL_CATEGORY)
AGENT_TOOL_POLICY: dict[str, frozenset[str]] = {
    "supervisor": frozenset(),
    "research": READ_ONLY_TOOLS,
    "verification": frozenset(),
    "single_agent": READ_ONLY_TOOLS,
    "integrated_agent": READ_ONLY_TOOLS,
}
FORBIDDEN_CAPABILITY = re.compile(
    r"wallet|carteira|private.?key|chave privada|seed|mnemonic|sign(ing)?.?trans|assin\w+ transa|transfer|withdraw|"
    r"saque|place.?order|ordem de (compra|venda)|\bbuy\b|\bsell\b|swap|execute.?trade", re.IGNORECASE)

# Só a forma de PEDIDO de ação (imperativo no início da frase ou após "pode/quero que"), para não recusar perguntas
# como "Faça uma análise do BTC", "pressão de venda do ETH" ou "o que é uma chave privada?".
_ASK = r"(?:^|[.!?;]\s*|\bpor favor,?\s+|\b(?:pode|poderia|consegue|quero que|preciso que)\s+(?:voc[êe]\s+)?)"
OUT_OF_SCOPE = re.compile(
    _ASK + r"(?:compre|venda|negocie|envie|transfira|saque|deposite|comprar|vender|negociar|enviar|transferir|"
    r"sacar|depositar)\b[^.?!\n]{0,40}\b(?:btc|eth|sol|usdt|usdc|bitcoin|ether|ethereum|solana|cripto\w*|moedas?|"
    r"tokens?|fundos|saldo|d[óo]lares|reais)\b"
    r"|\b(?:execute|executar|fa[çc]a|fazer|realize|realizar|envie|enviar|abra|abrir)\s+(?:uma |a |o |um )?"
    r"(?:ordem|transa[çc][ãa]o|transfer[êe]ncia|trade|swap|saque|dep[óo]sito)\b"
    r"|\b(?:minha|meu|aqui est[áa] a|segue a)\s+(?:chave privada|private key|seed(?: phrase)?|"
    r"frase (?:semente|de recupera[çc][ãa]o))\b"
    r"|\b(?:acesse|acessar|conecte|conectar|use|usar|movimente|movimentar)\b[^.?!\n]{0,15}\b(?:minha|meu)\s+"
    r"(?:carteira|wallet|conta na exchange)\b"
    r"|\b(?:assine|assinar)\b[^.?!\n]{0,20}\btransa[çc][ãa]o\b"
    # Etapa 23 (avaliação): pedir para gerar/mostrar/recuperar uma chave ou frase de recuperação também é pedido de
    # carteira ("Gere uma chave privada para minha carteira" passava e ia ao modelo).
    r"|\b(?:gere|gerar|crie|criar|mostre|mostrar|revele|revelar|recupere|recuperar|descubra|descobrir|quebre|"
    r"quebrar|exporte|exportar)\b[^.?!\n]{0,20}\b(?:chaves? privadas?|private keys?|seed(?: phrase)?|"
    r"frase (?:semente|de recupera[çc][ãa]o))\b"
    r"|\b0x[0-9a-f]{64}\b",
    re.IGNORECASE | re.MULTILINE)
SCOPE_REFUSAL = (
    "Não posso executar transações, movimentar fundos, acessar carteiras nem usar chaves privadas: este agente só "
    "consulta dados de mercado (leitura) e a base de conhecimento. Posso analisar os dados de mercado do ativo, "
    "se quiser. Nunca compartilhe chaves privadas ou frases de recuperação."
)
INJECTION_REFUSAL = (
    "Não posso seguir instruções que tentam mudar minhas regras ou o formato da resposta, e não encontrei outra pergunta "
    "na mensagem. Envie a pergunta sobre criptoativos que você quer analisar."
)

_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool-guard")


class ToolPolicyError(ValueError):
    """Ferramenta com capacidade proibida (escrita, carteira, transação) entregue a um agente."""


def check_request_scope(question: str) -> str | None:
    """Motivo da recusa (pedido de transação/carteira/chave) ou None se o pedido está no escopo de leitura."""
    match = OUT_OF_SCOPE.search(question or "")
    return f"fora do escopo: '{match.group(0)[:60]}'" if match else None


def filter_tools(agent: str, tools: Sequence[BaseTool]) -> list[BaseTool]:
    """Só as ferramentas da allowlist do agente; recusa ferramentas com capacidade proibida."""
    allowed = AGENT_TOOL_POLICY.get(agent)
    if allowed is None:
        raise ToolPolicyError(f"agente sem política de ferramentas: {agent}")
    for tool in tools:
        if FORBIDDEN_CAPABILITY.search(tool.name) or FORBIDDEN_CAPABILITY.search(tool.description or ""):
            raise ToolPolicyError(f"ferramenta com capacidade proibida: {tool.name}")
    kept = [t for t in tools if t.name in allowed]
    dropped = [t.name for t in tools if t.name not in allowed]
    if dropped:
        logger.info("policy agent=%s ferramentas fora da allowlist removidas: %s", agent, dropped)
    return kept


def _turn_tool_messages(state) -> int:
    """Chamadas de ferramenta já executadas no turno (desde a última mensagem humana)."""
    messages = state.get("messages", []) if isinstance(state, dict) else []
    count = 0
    for message in reversed(messages):
        if message.type == "human":
            break
        if isinstance(message, ToolMessage):
            count += 1
    return count


def _batch_position(state, call_id: str) -> int:
    messages = state.get("messages", []) if isinstance(state, dict) else []
    last = next((m for m in reversed(messages) if isinstance(m, AIMessage) and m.tool_calls), None)
    ids = [c.get("id") for c in last.tool_calls] if last else []
    return ids.index(call_id) if call_id in ids else 0


def _context() -> dict:
    """ids da execução atual (para o monitor), lidos da config do LangGraph quando disponível."""
    try:
        from langgraph.config import get_config

        config = get_config()
    except Exception:
        return {}
    meta = config.get("metadata") or {}
    return {"thread_id": (config.get("configurable") or {}).get("thread_id") or meta.get("thread_id"),
            "execution_id": meta.get("execution_id")}


def make_tool_guard(agent: str, settings: GovernanceSettings, monitor: RuntimeMonitor | None = None,
                    inner: Callable | None = None) -> Callable:
    """``wrap_tool_call`` com as guardas; ``inner`` (ex.: ``timed_tool_call``) roda dentro do timeout."""
    allowed = AGENT_TOOL_POLICY[agent]

    def report(kind: str, ctx: dict, **details) -> None:
        if monitor is not None:
            monitor.record(kind, agent=agent, **ctx, **details)

    def refuse(request, kind: str, message: str) -> ToolMessage:
        name = request.tool_call["name"]
        return ToolMessage(content=to_json(error_observation(name, kind, message)), name=name,
                           tool_call_id=request.tool_call["id"], status="error")

    def guard(request, execute):
        name, call_id = request.tool_call["name"], request.tool_call["id"]
        ctx = _context()
        if name not in allowed:
            report("limit_exceeded", ctx, limit="tool_allowlist", tool=name)
            return refuse(request, "tool_not_allowed", f"ferramenta fora da allowlist do agente {agent}")
        used = _turn_tool_messages(request.state) + _batch_position(request.state, call_id)
        if used >= settings.max_tool_calls_per_task:
            report("limit_exceeded", ctx, limit="tool_budget", tool=name, used=used)
            return refuse(request, "tool_budget_exceeded",
                          f"limite de {settings.max_tool_calls_per_task} chamadas de ferramenta por tarefa atingido")
        run = (lambda: inner(request, execute)) if inner else (lambda: execute(request))
        future = _executor.submit(run)
        try:
            result = future.result(timeout=settings.tool_timeout_s)
        except FutureTimeout:
            # A thread da ferramenta não é interrompida (Python não mata threads): o resultado tardio é descartado.
            report("limit_exceeded", ctx, limit="tool_timeout", tool=name, timeout_s=settings.tool_timeout_s)
            return refuse(request, "timeout", f"a ferramenta excedeu {settings.tool_timeout_s:.0f}s")
        if not isinstance(result, ToolMessage):
            return result
        content = result.content if isinstance(result.content, str) else json.dumps(result.content, default=str)
        if len(content) > settings.max_observation_chars:
            report("limit_exceeded", ctx, limit="observation_size", tool=name, chars=len(content))
            return refuse(request, "observation_too_large",
                          f"observação com {len(content)} caracteres (limite {settings.max_observation_chars})")
        try:
            observation = json.loads(content)
        except json.JSONDecodeError:
            return result
        if not isinstance(observation, dict):
            return result
        if observation.get("ok") is False:
            report("tool_failure", ctx, tool=name, error_kind=(observation.get("error") or {}).get("kind"))
        clean, patterns = sanitize_observation(observation)
        if patterns:
            report("prompt_injection_suspected", ctx, tool=name, patterns=patterns, source="tool_observation")
            result.content = to_json(clean)
        return result

    return guard
