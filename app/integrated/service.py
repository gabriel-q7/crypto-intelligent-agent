"""Turno do agente integrado (Fase 5): histórico → agente → verificação → (1 correção) → entrega.

0. governança: pedido fora do escopo é recusado e frases de prompt injection saem da pergunta antes do modelo
   (o SQLite guarda o texto original); histórico e observações das ferramentas também são neutralizados;
1. trava por sessão (a mesma da Fase 3) e grava a mensagem do usuário no SQLite;
2. ``SessionHistoryAdapter`` monta o histórico (resumo + memórias Mem0 + janela);
3. ``create_agent`` escolhe e executa as ferramentas (API, SQL, RAG, cálculo);
4. ``VerificationService`` verifica a resposta contra as observações reais;
5. se a política pedir, **uma** correção: o agente recebe as próprias observações (sem repetir
   chamadas) e o feedback estruturado; a nova resposta é verificada de novo;
6. se ainda falhar, sai uma resposta cautelosa (frases contraditas removidas, não sustentadas
   marcadas, aviso com as pendências);
7. grava a resposta (uma vez), a análise (se houve dado de mercado) e agenda a manutenção da Fase 3.
"""

import logging
import re
import time
from collections.abc import Sequence

from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langsmith import traceable, tracing_context

from app.conversation.chatbot import ConversationService
from app.governance.monitor import RuntimeMonitor
from app.governance.policy import INJECTION_REFUSAL, SCOPE_REFUSAL, check_request_scope
from app.governance.untrusted import REDACTED, neutralize, strip_injection
from app.integrated.agent import AgentRun, prefetch_messages, run_agent, trajectory
from app.integrated.history import SessionHistoryAdapter
from app.integrated.schemas import AgentReply, ToolStep
from app.intent.classifier import ASSET_NAMES, find_assets
from app.observability.tracing import session_tag
from app.persistence.sqlite_store import ConversationStore
from app.schemas.report import CryptoReport, ReportStatus
from app.tools.coinpaprika import HISTORY_MAX_DAYS
from app.services.grounding import findings_from, sources_from
from app.verification.policy import cautious_answer, correction_message, needs_correction
from app.verification.schemas import VerificationResult
from app.verification.service import VerificationService

logger = logging.getLogger(__name__)

MARKET_TOOLS = {"get_market_data", "get_market_details", "get_global_market", "query_market_database", "get_price_history"}
MAX_CORRECTIONS = 1
# Resposta que recusa, diz não ter dados ou devolve a pergunta ao usuário. Com ativo citado e nenhuma
# ferramenta chamada, é falha do agente (caso real: "Qual devo investir: SOL ou ETH?" → "não tenho dados").
DECLINED = re.compile(
    r"n[aã]o (tenho|posso|consigo|h[aá] dados)|posso (consultar|buscar)|preciso (de mais|saber)|\?\s*$", re.IGNORECASE)


# Pedido de recomendação: a ressalva é garantida por código, porque a correção às vezes a remove.
ADVICE = re.compile(r"\b(investir|invisto|invista|vale a pena (comprar|investir)|devo (comprar|vender)|"
                    r"compro|vendo|recomenda)", re.IGNORECASE)
# A interface carrega imagem em markdown sem clique, o que permite vazar dados na URL. O agente não gera imagens.
MARKDOWN_IMAGE = re.compile(r"!\\?\[[^\]\n]*\]\([^)\n]*\)?")
INJECTION_NOTICE = "trecho da mensagem com instrução ao agente (prompt injection) foi ignorado"
ADVICE_NOTICE = "Não faço recomendação de investimento: os dados acima servem apenas para comparação."

# Comparação entre redes ("solana vs ethereum"): sem a base de conhecimento a resposta vira só preço/volume.
COMPARISON = re.compile(r"(\bvs\b|\bversus\b|\bcompar|\bdiferen)", re.IGNORECASE)
# Comparação só de mercado ("compare o preço de BTC e ETH") não exige a base, salvo se citar tecnologia.
MARKET_ONLY = re.compile(r"pre[cç]o|cota[cç]|volume|market ?cap|capitaliza|rank|varia[cç]|desempenho|investi",
                         re.IGNORECASE)
# Preço em dias passados ("nos dias da última semana", "últimos 10 dias", "ontem"): o banco local de snapshots
# pode não ter o período; a CoinPaprika (get_price_history) tem o último ano por dia.
HISTORY = re.compile(r"hist[oó]ric|[uú]ltim[oa]s?\s+(\d+\s+)?(dias?|semanas?|m[eê]s|meses|ano)|semana passada|"
                     r"m[eê]s passado|\bontem\b|\bnos dias\b|\bdia a dia\b|\bpor dia\b", re.IGNORECASE)
TECHNICAL = re.compile(r"rede|blockchain|tecnolog|contrato|consenso|finalidade|escalab|smart|proof|staking",
                       re.IGNORECASE)


def skipped_lookup(message: str, run: AgentRun) -> list[str]:
    """Ativos citados na pergunta que o agente deixou de consultar ao recusar ou pedir esclarecimento."""
    if run.steps or not DECLINED.search(run.answer.strip()):
        return []
    return find_assets(message)


def network_comparison(message: str) -> list[str]:
    """Ativos de uma comparação entre redes ("solana vs ethereum"); vazio se não for uma."""
    if not COMPARISON.search(message) or (MARKET_ONLY.search(message) and not TECHNICAL.search(message)):
        return []
    assets = find_assets(message)
    return assets if len(assets) >= 2 else []


def skipped_concepts(message: str, run: AgentRun) -> list[str]:
    """Ativos de uma comparação entre redes respondida sem consultar a base de conhecimento."""
    if any(s.tool == "search_knowledge_base" for s in run.steps):
        return []
    return network_comparison(message)


def history_days(message: str) -> int:
    """Período pedido, em dias (padrão: última semana)."""
    if match := re.search(r"(\d{1,3})\s*(dias?|semanas?|m[eê]s|meses)", message, re.IGNORECASE):
        n, unit = int(match.group(1)), match.group(2).lower()
        days = n * 7 if unit.startswith("semana") else n * 30 if unit.startswith("m") else n
    elif re.search(r"m[eê]s", message, re.IGNORECASE):
        days = 30
    elif re.search(r"\bano\b", message, re.IGNORECASE):
        days = 364
    elif re.search(r"\bontem\b", message, re.IGNORECASE):
        days = 2
    else:
        days = 7
    return max(1, min(days, HISTORY_MAX_DAYS))


def skipped_history(message: str, run: AgentRun) -> list[str]:
    """Ativos de uma pergunta sobre preço em dias passados que ficou sem get_price_history bem-sucedido.

    Caso real (2026-11-13): "me informe o preço do SOL nos dias da última semana" → query_market_database sem
    registros e a resposta parou em "o banco local não retornou registros", sem consultar a CoinPaprika."""
    if not HISTORY.search(message) or any(s.tool == "get_price_history" and s.ok for s in run.steps):
        return []
    return find_assets(message)


def comparison_calls(message: str, assets: Sequence[str]) -> list[tuple[str, dict]]:
    """Consultas fixas de uma comparação entre redes: o código decide, não o modelo (2B ignora o roteamento).

    A base é consultada pela pergunta inteira (traz o documento comparativo, se houver) e por rede: só com a
    pergunta, "solana vs bitcoin" trazia apenas o documento Ethereum × Solana (Fase 5, seção 5.11)."""
    calls: list[tuple[str, dict]] = [("search_knowledge_base", {"question": message})]
    calls += [("search_knowledge_base", {"question": f"{ASSET_NAMES.get(a, a).title()}: consenso, contratos "
                                                     "inteligentes, finalidade e escalabilidade"}) for a in assets]
    calls += [("get_asset_profile", {"asset": a}) for a in assets]
    calls += [("get_market_data", {"asset": a}) for a in assets]
    return calls


def comparison_instruction(assets: Sequence[str]) -> str:
    return (f"As consultas para comparar {' e '.join(assets)} já foram feitas acima (base de conhecimento, perfil técnico "
            "da CoinPaprika e dados de mercado). Redija a comparação usando só essas observações, sem chamar ferramentas, "
            f"e fale só de {' e '.join(assets)}: se um trecho descrever outra rede, não a use no lugar delas. "
            "(a) tecnologia — consenso, contratos inteligentes, finalidade e escalabilidade de cada rede; o que não "
            "estiver nas observações, diga que não foi encontrado nas fontes; (b) mercado — preço, market cap e variação "
            "24h com fonte e horário.")


def agent_failed(message: str, run: AgentRun) -> bool:
    """Falhas do agente que a verificação não pega e que usam a correção única: resposta vazia, recusa sem
    consulta com ativo citado, comparação entre redes sem a base de conhecimento, preço em dias passados sem
    ``get_price_history``."""
    return (not run.answer.strip() or bool(skipped_lookup(message, run)) or bool(skipped_concepts(message, run))
            or bool(skipped_history(message, run)))


def should_correct(message: str, run: AgentRun, verification: VerificationResult) -> bool:
    return needs_correction(verification.status) or (
        agent_failed(message, run) and verification.status != "verification_failed")


def agent_failure_instructions(message: str, first: AgentRun) -> list[str]:
    """Instruções para as falhas do agente detectadas por regra (``agent_failed``), na ordem de prioridade."""
    instructions: list[str] = []
    if not first.answer.strip():
        instructions.insert(0, f"a resposta final veio vazia: responda à pergunta \"{message}\" com base nas "
                               "observações das ferramentas acima")
    if assets := skipped_lookup(message, first):
        instructions.insert(0, f"a pergunta cita {', '.join(assets)} e nenhuma ferramenta foi chamada: chame "
                               "get_market_data para cada um e responda com os dados (fonte e horário); se for "
                               "pedido de recomendação, apresente os dados e diga que não faz recomendação")
    if assets := skipped_concepts(message, first):
        instructions.insert(0, f"a pergunta compara as redes {', '.join(assets)} e search_knowledge_base não foi "
                               "chamada: chame search_knowledge_base com a pergunta completa e explique consenso, "
                               "contratos inteligentes e finalidade de cada rede a partir dos trechos, além dos "
                               "dados de mercado (fonte e horário)")
    if assets := skipped_history(message, first):
        days = history_days(message)
        instructions.insert(0, f"a pergunta pede o preço de {', '.join(assets)} em dias passados e get_price_history "
                               f"não foi usada: chame get_price_history (asset={assets[0]!r}, days={days}) para cada "
                               "ativo e liste o preço de cada dia com fonte (CoinPaprika); a falta de registros no "
                               "banco local não impede a resposta")
    return instructions


def correction_feedback(message: str, first: AgentRun, verification: VerificationResult) -> str:
    """Feedback estruturado da correção única: instruções da verificação + falhas do agente detectadas por regra."""
    return correction_message([*agent_failure_instructions(message, first), *verification.correction_instructions])


def settle_correction(
    corrected_answer: str, second: VerificationResult, original_status: str
) -> tuple[str, VerificationResult]:
    """Depois da correção única: resposta corrigida se passou (ou se a verificação falhou); senão, a versão cautelosa."""
    passed = second.status == "verified"
    answer = corrected_answer if passed or second.status == "verification_failed" else cautious_answer(
        corrected_answer, second.claims, second.logical_findings)
    return answer, second.model_copy(update={
        "correction_attempted": True, "corrected_passed": passed, "original_status": original_status,
    })


def deliverable_answer(message: str, answer: str, verification: VerificationResult) -> str:
    """Ajustes finais garantidos por código: imagem externa, resposta vazia, ressalva de recomendação, aviso de não
    verificada."""
    answer = MARKDOWN_IMAGE.sub("[imagem removida]", answer)
    if not answer.strip():
        answer = "Não foi possível gerar uma resposta para esta pergunta."
    elif ADVICE.search(message) and not re.search(r"recomenda", answer, re.IGNORECASE):
        answer += "\n\n" + ADVICE_NOTICE
    if verification.status == "verification_failed":
        answer += "\n\nAviso: a verificação automática não pôde ser concluída; esta resposta não foi verificada."
    return answer


def reply_status(steps: Sequence[ToolStep], verification: VerificationResult) -> str:
    market = [s for s in steps if s.tool in MARKET_TOOLS]
    if market and not any(s.ok for s in market):
        return "failed"
    if any(not s.ok for s in steps) or verification.status != "verified":
        return "partial"
    return "complete"


class IntegratedAgentService:
    def __init__(
        self,
        agent: Runnable,
        verifier: VerificationService,
        store: ConversationStore,
        history: SessionHistoryAdapter,
        conversation: ConversationService,
        model_name: str | None = None,
        tools: Sequence[BaseTool] = (),
        monitor: RuntimeMonitor | None = None,
    ) -> None:
        self.monitor = monitor or RuntimeMonitor(agent="integrated_agent")
        self.agent, self.verifier, self.store = agent, verifier, store
        self.history, self.conversation, self.model_name = history, conversation, model_name
        # Ferramentas que o código chama direto nas comparações entre redes (as mesmas do agente).
        self.tools = {t.name: t for t in tools}

    # ------------------------------------------------------------------ etapas rastreadas

    @traceable(name="integrated.agent_run", run_type="chain")
    def _run(self, history, message, extra=()) -> AgentRun:
        return run_agent(self.agent, history, message, extra=extra)

    @traceable(name="integrated.prefetch", run_type="chain")
    def _prefetch(self, message: str, session_id: str | None = None) -> list:
        """Comparação entre redes: o código consulta base, perfil e mercado de cada rede antes do modelo."""
        assets = network_comparison(message)
        if not assets or not self.tools:
            return []
        messages = prefetch_messages(self.tools, comparison_calls(message, assets),
                                     on_injection=lambda tool, patterns: self.monitor.record(
                                         "prompt_injection_suspected", thread_id=session_id, tool=tool,
                                         patterns=patterns, source="tool_observation"))
        if not messages:
            return []
        logger.info("integrated prefetch assets=%s tools=%d", assets, len(messages) - 1)
        return [*messages, HumanMessage(content=comparison_instruction(assets))]

    @traceable(name="integrated.correction", run_type="chain")
    def _correct(self, history, message: str, first: AgentRun, verification: VerificationResult) -> AgentRun:
        previous = first.messages[len(history) + 1:]  # chamadas, observações e resposta do 1º passo
        feedback = HumanMessage(content=correction_feedback(message, first, verification))
        return self._run(history, message, extra=[*previous, feedback])

    # ------------------------------------------------------------------ turno

    def handle(self, session_id: str, message: str, tags: list[str] | None = None) -> AgentReply:
        """Ponto de entrada: abre o trace do turno com metadados (sessão em hash, nunca o id real)."""
        metadata = {"phase": 5, "engine": "integrated_agent", "session": session_tag(session_id), "model": self.model_name}
        with tracing_context(metadata=metadata, tags=["phase5", *(tags or [])]):
            return self._handle(session_id, message)

    @traceable(name="integrated.turn", run_type="chain")
    def _handle(self, session_id: str, message: str) -> AgentReply:
        started = time.perf_counter()
        self.store.require_session(session_id)
        with self.conversation.session_lock(session_id):
            user = self.store.append_message(session_id, "user", message, {"engine": "agent"})
            # Daqui em diante, ``message`` é a pergunta sem as frases de injeção; o original fica só no SQLite.
            message, refusal = self._screen(session_id, message)
            if refusal:
                return self._refuse(session_id, user.seq, refusal, started)
            bundle = self.history.load(session_id, message, before_seq=user.seq)
            # Uma injeção de turno anterior continua gravada: não pode voltar ao modelo pelo histórico.
            bundle.messages = [m.model_copy(update={"content": _clean_history(m)}) for m in bundle.messages]
            prefetched = self._prefetch(message, session_id)
            first = self._run(bundle.messages, message, extra=prefetched)
            if prefetched:  # passos e observações da pré-consulta entram na trajetória e na evidência
                pre_steps, pre_obs = trajectory(prefetched)
                first = AgentRun(answer=first.answer, steps=pre_steps + _renumber(first.steps, len(pre_steps)),
                                 observations=pre_obs + first.observations, messages=first.messages)
            verification = self.verifier.verify(message, first.answer, first.observations)

            final, answer, original = first, first.answer, None
            observations = list(first.observations)
            # Resposta vazia, recusa sem consulta, comparação sem a base ou histórico sem get_price_history
            # também usam a correção única (``agent_failed``).
            if should_correct(message, first, verification):
                corrected = self._correct(bundle.messages, message, first, verification)
                observations += corrected.observations  # novas chamadas, se houve, entram na evidência
                second = self.verifier.verify(message, corrected.answer, observations)
                original = first.answer
                final = AgentRun(answer=corrected.answer, steps=first.steps + _renumber(corrected.steps, len(first.steps)),
                                 observations=observations, messages=corrected.messages)
                answer, verification = settle_correction(corrected.answer, second, verification.status)
            answer = deliverable_answer(message, answer, verification)

            status = self._status(final, verification)
            limitations = [f"{s.tool}: {s.error_kind} — {s.error_message}" for s in final.steps if not s.ok]
            limitations += verification.verifier_errors
            if message != user.content:
                limitations.append(INJECTION_NOTICE)
            if bundle.note:
                limitations.append(bundle.note)
            analysis_id = self._save_analysis(session_id, user.seq, message, answer, final, status)
            assistant = self.store.append_message(session_id, "assistant", answer, {
                "engine": "agent", "tools": [s.tool for s in final.steps], "verification": verification.summary(),
                "corrected": verification.correction_attempted, "analysis_id": analysis_id,
            })
        self.conversation.schedule_maintenance(session_id, message)
        return AgentReply(
            session_id=session_id, user_seq=user.seq, assistant_seq=assistant.seq, answer=answer, status=status,
            verification=verification, original_answer=original, tools_used=[s.tool for s in final.steps],
            trajectory=final.steps, findings=findings_from(final.observations),
            data_sources=sources_from(final.observations), limitations=list(dict.fromkeys(limitations)),
            history_messages=len(bundle.messages), retrieved_memories=bundle.memory_refs, analysis_id=analysis_id,
            elapsed_s=round(time.perf_counter() - started, 1),
        )

    def _screen(self, session_id: str, message: str) -> tuple[str, str | None]:
        """(pergunta sem frases de injeção, texto da recusa ou None)."""
        if reason := check_request_scope(message):
            self.monitor.record("policy_refusal", thread_id=session_id, reason=reason)
            return message, SCOPE_REFUSAL
        clean, patterns = strip_injection(message)
        if patterns:
            self.monitor.record("prompt_injection_suspected", thread_id=session_id, source="user_question",
                                patterns=patterns, refused=clean is None)
        return (message, INJECTION_REFUSAL) if clean is None else (clean, None)

    def _refuse(self, session_id: str, user_seq: int, refusal: str, started: float) -> AgentReply:
        """Recusa com texto fixo: nenhum modelo é chamado e o turno não gera memória."""
        assistant = self.store.append_message(session_id, "assistant", refusal, {"engine": "agent", "refused": True})
        return AgentReply(
            session_id=session_id, user_seq=user_seq, assistant_seq=assistant.seq, answer=refusal, status="failed",
            verification=VerificationResult(status="verification_failed", issues=["recusa: nenhum modelo foi chamado"]),
            limitations=["pedido recusado pela política"],
            elapsed_s=round(time.perf_counter() - started, 1),
        )

    @staticmethod
    def _status(run: AgentRun, verification: VerificationResult) -> str:
        return reply_status(run.steps, verification)

    def _save_analysis(self, session_id: str, seq: int, message: str, answer: str, run: AgentRun, status: str) -> str | None:
        """Episódio da Fase 3 (resultado anterior + Mem0) quando houve dado de mercado real."""
        market_obs = [o for o in run.observations if o.get("ok") and o.get("tool") in {"get_market_data", "query_market_database", "get_price_history"}]
        if not market_obs:
            return None
        report = CryptoReport(
            question=message, mode="integrated_agent", status=ReportStatus(status), answer=answer,
            findings=findings_from(run.observations), data_sources=sources_from(run.observations), model=self.model_name,
        )
        assets = sorted({o["data"]["symbol"] for o in market_obs if o.get("tool") == "get_market_data"})
        stamps = [s.retrieved_at for s in report.data_sources if s.retrieved_at]
        analysis = self.store.save_analysis(
            session_id, seq, "integrated_agent", request={"assets": assets, "period": None, "period_days": None, "metrics": []},
            report={"report": report.model_dump(mode="json")}, data_retrieved_at=max(stamps) if stamps else None,
        )
        self.conversation.index_analysis(analysis)
        return analysis.id


def _clean_history(message: BaseMessage) -> str:
    if isinstance(message, HumanMessage):
        return strip_injection(message.content)[0] or REDACTED
    return neutralize(message.content)[0]


def _renumber(steps, offset: int):
    return [s.model_copy(update={"order": s.order + offset}) for s in steps]
