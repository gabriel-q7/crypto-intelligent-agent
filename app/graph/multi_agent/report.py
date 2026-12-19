"""Resultado do supervisor → ``CryptoReport`` (Stage 3): o contrato de resposta existente, sem campos novos.

O evento ``final`` do streaming carrega este relatório. Mapeamento:

- ``status``: complete/partial/failed do turno; rejeição humana → ``unavailable`` (nenhuma análise entregue: sem
  ``key_points``, ``findings`` nem afirmações nas incertezas; ficam só os motivos de escalonamento).
- ``key_points``: afirmações sustentadas pela verificação (texto já verificado contra a evidência).
- ``findings``: as mesmas afirmações com a ferramenta e o horário da evidência que as sustenta.
- ``data_sources``: proveniência das observações (``sources_from``).
- ``uncertainties``: incertezas da pesquisa, afirmações contraditas/não sustentadas, evidência desatualizada,
  lacunas, limitações e motivos de escalonamento.
- ``tool_calls``: ferramentas usadas, sem argumentos (ficam no estado privado do especialista).
- ``decision_summary``: rota, decisão do supervisor, revisões, transporte da delegação e decisão humana; nada de
  raciocínio do modelo.
"""

from app.graph.multi_agent.run import MultiAgentRun
from app.schemas.report import CryptoReport, Finding, ReportStatus, ToolCall
from app.services.grounding import sources_from
from app.verification.evidence import build_evidence

STATUS = {"complete": ReportStatus.COMPLETE, "partial": ReportStatus.PARTIAL, "failed": ReportStatus.FAILED,
          "rejected": ReportStatus.UNAVAILABLE}
EMPTY_ANSWER = "Não foi possível gerar uma resposta para esta pergunta."


def to_crypto_report(run: MultiAgentRun, question: str, model: str | None = None) -> CryptoReport:
    observations = run.observations
    evidence = {e.id: e for e in build_evidence(observations)}
    key_points, findings, uncertainties = [], [], []
    report = run.verification
    rejected = run.status == "rejected"
    if report is not None and not rejected:
        for claim in report.supported:
            key_points.append(claim.text)
            source = next((evidence[i] for i in claim.evidence_ids if i in evidence), None)
            if source is not None:
                findings.append(Finding(statement=claim.text, source_tool=source.tool,
                                        source_updated_at=source.source_updated_at, retrieved_at=source.retrieved_at))
        uncertainties += [f"contradita pela evidência: {c.text}" for c in report.contradicted]
        uncertainties += [f"sem evidência suficiente: {c.text}" for c in report.unsupported]
        uncertainties += [f"{s.tool}: {s.reason}" for s in report.stale_evidence]
        uncertainties += list(report.missing_information)
    if run.research is not None and not rejected:
        uncertainties += list(run.research.uncertainties)
    uncertainties += [str(x) for x in run.metadata.get("limitations") or []]
    uncertainties += [f"escalonamento: {r}" for r in run.metadata.get("escalation") or []]

    decisions = [f"rota: {run.route or '?'} ({', '.join(run.plan.get('reasons') or []) or 'pergunta simples'})"]
    inner = run.metadata.get("multi_agent") or {}
    if inner:
        decisions.append(f"supervisor: {inner.get('decision') or 'sem verificação'}; tentativa "
                         f"{inner.get('selected_attempt')} de {inner.get('attempts')}; revisões {inner.get('revisions')}")
    delegation = run.metadata.get("delegation") or {}
    if delegation.get("transport"):
        decisions.append(f"delegação: {delegation['transport']}" + (f" (tarefa {delegation['task_id']})"
                                                                   if delegation.get("task_id") else "")
                         + (f", falha {delegation['error_kind']}" if delegation.get("error_kind") else ""))
    review = run.metadata.get("human_review") or {}
    if review.get("required"):
        decisions.append(f"revisão humana: {review.get('action')} por {review.get('reviewer_id') or '?'}"
                         if review.get("action") != "auto_approved"
                         else "revisão humana: nova tentativa entregue sem pausa (sem risco detectado)")
        for step in review.get("earlier") or []:
            decisions.append(f"decisão anterior do revisor: {step.get('option_label') or step.get('action')}")
        if review.get("option_label"):
            decisions.append(f"escolha do revisor: {review['option_label']}")
    elif review:
        decisions.append("revisão humana: dispensada (sem risco detectado)")

    status = STATUS.get(run.status or "", ReportStatus.FAILED)
    return CryptoReport(
        question=question,
        mode=f"multi_agent:{run.route or 'unknown'}",
        status=status,
        answer=run.answer.strip() or EMPTY_ANSWER,
        key_points=key_points,
        findings=findings,
        data_sources=sources_from(observations),
        uncertainties=list(dict.fromkeys(u for u in uncertainties if u)),
        tool_calls=[ToolCall(tool=t["tool"], input="(privado do especialista)", ok=bool(t.get("ok")),
                             error_kind=t.get("error_kind")) for t in run.tools],
        decision_summary=decisions,
        model=model,
    )
