"""Agente de verificação (especialista): subgrafo próprio sobre o verificador do projeto-base.

    START → receive_findings → check_claims → assess_evidence → compose_report → END

- ``check_claims``: o ``VerificationService`` existente (afirmações → evidência relevante → NLI local no Ollama →
  coerência lógica por regra + modelo → status). Nada é reimplementado.
- ``assess_evidence``: o que o verificador do projeto-base não cobre: evidência possivelmente desatualizada
  (horário da coleta contra o relógio) e lacunas (ativos da pergunta sem evidência + lacunas declaradas pela
  pesquisa).
- ``compose_report``: ``VerificationReport`` com afirmações sustentadas/contraditas/não sustentadas, achados
  lógicos, instruções de revisão acionáveis e a decisão ``needs_revision``.

Entrada ``VerificationTask``, saída ``VerificationReport``. O estado privado (itens de evidência, resultado bruto)
não sai do subgrafo além do que o contrato expõe.
"""

import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from typing_extensions import TypedDict

from app.config import GraphSettings
from app.graph.multi_agent.contracts import (
    ClaimAssessment,
    LogicIssue,
    StaleEvidence,
    VerificationReport,
    VerificationTask,
)
from app.graph.multi_agent.research import uncovered_assets_in
from app.verification.evidence import build_evidence
from app.verification.policy import needs_correction
from app.verification.schemas import EvidenceItem, VerificationResult
from app.verification.service import VerificationService

logger = logging.getLogger(__name__)

# Pergunta que pede valor atual: um dado "ao vivo" antigo não serve como resposta.
CURRENT = re.compile(r"\b(atual|atuais|agora|hoje|neste momento|no momento|current|now|today)\b", re.IGNORECASE)
COLLECTED_AT = re.compile(r"collected_at=(\S+?)(?:,|$)")
LIVE_TOOLS = {"get_market_data", "get_market_details", "get_global_market"}


class VerificationState(TypedDict, total=False):
    """Estado PRIVADO do agente de verificação. Só ``task`` entra e só ``report`` sai."""

    task: dict
    result: dict
    stale: list[dict]
    missing: list[str]
    report: dict


def _parse(ts) -> datetime | None:
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=UTC)
    try:
        value = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def collected_at(item: EvidenceItem) -> datetime | None:
    """Horário do dado: coleta da linha do snapshot (SQL) ou atualização/consulta na fonte (API)."""
    if item.kind == "sql" and (match := COLLECTED_AT.search(item.text)):
        return _parse(match.group(1))
    return _parse(item.source_updated_at) or _parse(item.retrieved_at)


def stale_evidence(evidence: list[EvidenceItem], now: datetime, live_max_age_minutes: int,
                   snapshot_max_age_hours: int) -> list[StaleEvidence]:
    """Evidência ao vivo mais velha que ``live_max_age_minutes`` ou snapshot mais velho que
    ``snapshot_max_age_hours``. Histórico diário (``get_price_history``) e documentos não entram: são passados por
    definição."""
    stale = []
    for item in evidence:
        when = collected_at(item)
        if when is None or item.kind not in {"api", "sql"} or item.tool == "get_price_history":
            continue
        age = int((now - when).total_seconds() // 60)
        if item.tool in LIVE_TOOLS and age > live_max_age_minutes:
            reason = f"dado ao vivo coletado há {age} min (limite {live_max_age_minutes} min)"
        elif item.kind == "sql" and age > snapshot_max_age_hours * 60:
            reason = f"snapshot armazenado coletado há {age // 60} h (limite {snapshot_max_age_hours} h)"
        else:
            continue
        stale.append(StaleEvidence(evidence_id=item.id, tool=item.tool, provider=item.provider,
                                   collected_at=when.isoformat(), age_minutes=age, reason=reason))
    return stale


def make_receive_findings_node() -> Callable[[VerificationState], dict]:
    def receive_findings(state: VerificationState) -> dict:
        return {"task": VerificationTask.model_validate(state["task"]).model_dump(mode="json")}

    return receive_findings


def make_check_claims_node(verifier: VerificationService) -> Callable[[VerificationState], dict]:
    def check_claims(state: VerificationState) -> dict:
        task = VerificationTask.model_validate(state["task"])
        result = verifier.verify(task.query, task.summary, list(task.evidence))
        return {"result": result.model_dump(mode="json")}

    return check_claims


def make_assess_evidence_node(settings: GraphSettings, now: Callable[[], datetime]) -> Callable[[VerificationState], dict]:
    def assess_evidence(state: VerificationState) -> dict:
        task = VerificationTask.model_validate(state["task"])
        evidence = build_evidence(list(task.evidence))
        stale = stale_evidence(evidence, now(), settings.multi_agent_live_max_age_minutes,
                               settings.multi_agent_snapshot_max_age_hours)
        missing = [*task.research_missing, *uncovered_assets_in(task.query, [], task.evidence)]
        return {"stale": [s.model_dump(mode="json") for s in stale], "missing": list(dict.fromkeys(missing))}

    return assess_evidence


def _assessments(result: VerificationResult, label: str) -> list[ClaimAssessment]:
    return [ClaimAssessment(id=c.claim.id, text=c.claim.text, evidence_ids=c.evidence_ids, rationale=c.rationale)
            for c in result.claims if c.label == label]


def revision_instructions(task: VerificationTask, result: VerificationResult, stale: list[StaleEvidence],
                          missing: list[str]) -> list[str]:
    """Instruções acionáveis para a pesquisa: as da verificação do projeto-base + lacunas + evidência antiga."""
    out = list(result.correction_instructions)
    out += [f"COMPLETE: {m}" for m in missing]
    for s in stale:
        if s.tool in LIVE_TOOLS:
            out.append(f"ATUALIZE: [{s.evidence_id}] {s.tool} — {s.reason}; consulte de novo ou diga o horário da coleta")
        else:
            out.append(f"INFORME A DATA: [{s.evidence_id}] {s.tool} — {s.reason}; não apresente como valor atual")
    return list(dict.fromkeys(out))


def compose(task: VerificationTask, result: VerificationResult, stale: list[StaleEvidence], missing: list[str]
            ) -> VerificationReport:
    stale_live_for_current = bool(CURRENT.search(task.query)) and any(s.tool in LIVE_TOOLS for s in stale)
    needs = result.status != "verification_failed" and (
        needs_correction(result.status) or bool(missing) or stale_live_for_current)
    return VerificationReport(
        attempt=task.attempt, status=result.status,
        supported=_assessments(result, "entailment"), contradicted=_assessments(result, "contradiction"),
        unsupported=_assessments(result, "neutral"),
        logical_issues=[LogicIssue(kind=f.kind, severity=f.severity, description=f.description)
                        for f in result.logical_findings],
        stale_evidence=stale, missing_information=missing,
        revision_instructions=revision_instructions(task, result, stale, missing) if needs else [],
        needs_revision=needs, verifier_errors=result.verifier_errors, result=result.model_dump(mode="json"),
        elapsed_s=result.elapsed_s,
    )


def make_compose_report_node() -> Callable[[VerificationState], dict]:
    def compose_report(state: VerificationState) -> dict:
        task = VerificationTask.model_validate(state["task"])
        report = compose(task, VerificationResult.model_validate(state["result"]),
                         [StaleEvidence.model_validate(s) for s in state.get("stale", [])], state.get("missing", []))
        logger.info("verification attempt=%d %s", task.attempt, report.summary())
        return {"report": report.model_dump(mode="json")}

    return compose_report


def build_verification_graph(verifier: VerificationService, *, settings: GraphSettings | None = None,
                             now: Callable[[], datetime] = lambda: datetime.now(UTC),
                             name: str = "verification_agent") -> CompiledStateGraph:
    settings = settings or GraphSettings()
    graph = StateGraph(VerificationState)
    graph.add_node("receive_findings", make_receive_findings_node())
    graph.add_node("check_claims", make_check_claims_node(verifier))
    graph.add_node("assess_evidence", make_assess_evidence_node(settings, now))
    graph.add_node("compose_report", make_compose_report_node())
    graph.add_edge(START, "receive_findings")
    graph.add_edge("receive_findings", "check_claims")
    graph.add_edge("check_claims", "assess_evidence")
    graph.add_edge("assess_evidence", "compose_report")
    graph.add_edge("compose_report", END)
    return graph.compile(name=name)


def run_verification(graph: CompiledStateGraph, task: VerificationTask, config: dict | None = None
                     ) -> VerificationReport:
    started = time.perf_counter()
    cfg = {"run_name": "verification_agent", **(config or {})}
    cfg["metadata"] = {"agent": "verification", "attempt": task.attempt, **(cfg.get("metadata") or {})}
    cfg["tags"] = ["specialist:verification", *(cfg.get("tags") or [])]
    state = graph.invoke({"task": task.model_dump(mode="json")}, config=cfg)
    report = VerificationReport.model_validate(state["report"])
    return report.model_copy(update={"elapsed_s": round(time.perf_counter() - started, 3)})
