"""Revisão humana no grafo do supervisor (Stage 3, human-in-the-loop).

    compose | single_agent → human_review ─┬─(approve | reject)→ finalize
                                           └─(edit)→ reverify_edit → human_review

- ``human_review`` pausa a execução com ``interrupt()`` e entrega ao revisor só dados públicos: resposta proposta,
  status, resumo da verificação, evidência desatualizada, limitações e os motivos de escalonamento. O checkpoint da
  thread guarda a pausa; a retomada é ``Command(resume=HumanDecision)`` na mesma thread.
- A decisão é validada aqui (``HumanDecision``: ``review_id`` da pausa atual, ação permitida, texto na edição). A
  autorização do revisor (quem pode decidir) é feita antes, na aplicação (``app/governance/authorization.py``);
  o nó recebe só a identidade já resolvida.
- ``approve``: entrega a resposta proposta (ou a edição já verificada). Se havia escalonamento (verificação falhou,
  pesquisa não entregue, contradições), a resposta sai com o aviso de que foi aprovada por revisor humano apesar
  dos motivos listados: falha de verificação nunca vira aprovação automática.
- ``reject``: nenhuma análise é entregue; a resposta vira um aviso fixo de rejeição.
- ``edit``: o texto do revisor passa pela verificação contra a MESMA evidência do turno (``reverify_edit``);
  frases contraditas saem e as não sustentadas são marcadas (como no ``compose``). A versão verificada volta para
  o revisor, que precisa aprovar de novo. Rodadas limitadas (``max_edit_rounds``).

O nó ``human_review`` é reexecutado do início na retomada (semântica do ``interrupt``), por isso o ``review_id`` é
determinístico (turno + rodada) e o nó não publica eventos nem grava auditoria antes da pausa.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError, model_validator

from app.graph.multi_agent.contracts import ProtocolEvent, ToolUse, VerificationReport, VerificationTask
from app.graph.multi_agent.verification import run_verification
from app.observability.tracing import review_feedback
from app.verification.policy import cautious_answer
from app.verification.schemas import VerificationResult

HitlMode = Literal["always", "on_risk", "off"]
Action = Literal["approve", "reject", "edit"]
REJECTED_ANSWER = ("A análise deste turno foi rejeitada pelo revisor humano e não será entregue. Reformule a "
                   "pergunta ou peça uma nova análise.")
INVALID_DECISIONS = 3


class HumanDecision(BaseModel):
    """Valor de ``Command(resume=...)``. ``reviewer_id`` vem da autorização da aplicação, nunca do cliente."""

    review_id: str = Field(min_length=1, max_length=120)
    action: Action
    reviewer_id: str = Field(min_length=1, max_length=80)
    edited_answer: str | None = Field(default=None, max_length=8000)
    comment: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _edit_has_text(self):
        if self.action == "edit" and not (self.edited_answer or "").strip():
            raise ValueError("a edição precisa do texto editado (edited_answer)")
        if self.action != "edit" and self.edited_answer:
            raise ValueError("edited_answer só vale para action=edit")
        return self


def route_of(state: dict) -> str | None:
    return (state.get("plan") or {}).get("route")


def current_status(state: dict) -> str | None:
    if route_of(state) == "direct":
        return (state.get("single_agent") or {}).get("status")
    return ((state.get("execution_metadata") or {}).get("multi_agent") or {}).get("status")


def verification_summary(state: dict) -> dict | None:
    if route_of(state) == "direct":
        return (state.get("single_agent") or {}).get("verification")
    raw = state.get("verification")
    return VerificationReport.model_validate(raw).summary() if raw else None


def escalation_reasons(state: dict) -> list[str]:
    """Motivos para exigir atenção humana (e nunca aprovar sozinho)."""
    reasons = list(state.get("escalation") or [])
    if (state.get("pending_edit") or {}).get("status"):
        # Em revisão de uma edição já verificada, valem os motivos da edição (e falhas de delegação), não os da
        # resposta original que o revisor substituiu.
        return list(dict.fromkeys(reasons))
    summary = verification_summary(state) or {}
    status = summary.get("status")
    if status == "verification_failed":
        reasons.append("a verificação automática não pôde ser concluída")
    if status == "contradicted" or summary.get("contradicted"):
        reasons.append("há afirmações contraditas pela evidência")
    if summary.get("stale"):
        reasons.append("há evidência possivelmente desatualizada")
    if state.get("decision") == "accept_with_uncertainty":
        reasons.append("problemas apontados pela verificação continuaram após a revisão")
    if current_status(state) == "failed":
        reasons.append("dados essenciais não foram obtidos")
    return list(dict.fromkeys(reasons))


def review_payload(state: dict, review_id: str, reasons: list[str], can_edit: bool) -> dict:
    """O que o revisor vê (público). Nada de mensagens, prompts ou observações brutas."""
    pending = state.get("pending_edit")
    raw = state.get("verification")
    report = VerificationReport.model_validate(raw) if raw and route_of(state) != "direct" else None
    meta = (state.get("execution_metadata") or {}).get("multi_agent") or {}
    single = state.get("single_agent") or {}
    return {
        "review_id": review_id,
        "turn_id": state.get("turn_id"),
        "execution_id": state.get("execution_id"),
        "question": state.get("user_query"),
        "route": route_of(state),
        "status": current_status(state),
        "proposed_answer": (pending or {}).get("delivered") or state.get("final_response", ""),
        "edit": {k: pending.get(k) for k in ("answer", "status", "verification", "reviewer_id")} if pending else None,
        "verification": verification_summary(state),
        "stale_evidence": [s.reason for s in report.stale_evidence] if report else [],
        "limitations": meta.get("limitations") or single.get("limitations") or [],
        "escalation": reasons,
        "allowed_actions": ["approve", "reject", "edit"] if can_edit else ["approve", "reject"],
        "round": state.get("review_round", 0),
    }


def _event(state: dict, offset: int, **fields) -> dict:
    return ProtocolEvent(step=len(state.get("protocol", [])) + offset, **fields).model_dump()


def make_human_review_node(mode: HitlMode, max_edit_rounds: int, feedback: bool = False) -> Callable[[dict], dict]:
    """``feedback=True``: cada decisão vira feedback ``human_review`` no LangSmith (run raiz do turno, via
    ``execution_id``; só com tracing ligado)."""

    def send_feedback(state: dict, action: str, reviewer: str | None, comment: str | None, reasons: list[str]):
        if feedback:
            review_feedback(state.get("execution_id"), action, reviewer, comment, reasons)

    def human_review(state: dict) -> dict:
        reasons = escalation_reasons(state)
        pending = state.get("pending_edit")
        if mode == "on_risk" and not reasons and current_status(state) == "complete" and not pending:
            return {"review": {"required": False, "action": "auto_approved", "reasons": []}}
        round_ = state.get("review_round", 0)
        review_id = f"{state.get('turn_id')}:r{round_}"
        payload = review_payload(state, review_id, reasons, can_edit=round_ < max_edit_rounds)
        decision, problems = None, []
        for _ in range(INVALID_DECISIONS):
            raw = interrupt(payload)
            try:
                candidate = HumanDecision.model_validate(raw)
            except ValidationError as exc:
                problems.append(str(exc.errors()[0].get("msg"))[:200])
                payload = {**payload, "error": "decisão inválida: " + problems[-1]}
                continue
            if candidate.review_id != review_id:
                problems.append("review_id não corresponde à revisão pendente")
            elif candidate.action not in payload["allowed_actions"]:
                problems.append(f"ação {candidate.action} não permitida nesta rodada")
            else:
                decision = candidate
                break
            payload = {**payload, "error": problems[-1]}
        record = {"required": True, "review_id": review_id, "round": round_, "reasons": reasons,
                  "at": datetime.now(UTC).isoformat()}
        protocol = [_event(state, 1, sender="supervisor", receiver="human", message="human_review_request",
                           summary=f"{review_id} status={payload['status']} escalonamento={len(reasons)}")]
        if decision is None:  # falha fechada: decisões inválidas repetidas = rejeição
            record |= {"action": "reject", "reviewer_id": None, "invalid_decisions": problems}
            send_feedback(state, "reject", None, "decisões inválidas repetidas", reasons)
            return {"final_response": REJECTED_ANSWER, "review": record, "pending_edit": None,
                    "protocol": [*protocol, _event(state, 2, sender="human", receiver="supervisor",
                                                   message="human_decision", summary="rejeição: decisões inválidas")]}
        record |= {"action": decision.action, "reviewer_id": decision.reviewer_id, "comment": decision.comment}
        send_feedback(state, decision.action, decision.reviewer_id, decision.comment, reasons)
        protocol.append(_event(state, 2, sender="human", receiver="supervisor", message="human_decision",
                               summary=f"{decision.action} por {decision.reviewer_id}"))
        if decision.action == "edit":
            return {"review": record, "review_round": round_ + 1, "protocol": protocol,
                    "pending_edit": {"answer": decision.edited_answer.strip(), "reviewer_id": decision.reviewer_id}}
        if decision.action == "reject":
            return {"final_response": REJECTED_ANSWER, "review": record, "pending_edit": None, "protocol": protocol}
        answer = (pending or {}).get("delivered") or state.get("final_response", "")
        if reasons:
            answer += ("\n\nAviso: resposta aprovada por revisor humano apesar de: " + "; ".join(reasons) + ".")
        return {"final_response": answer, "review": record, "pending_edit": None, "protocol": protocol}

    return human_review


def route_after_human_review(state: dict) -> str:
    return "reverify_edit" if (state.get("review") or {}).get("action") == "edit" else "finalize"


def _turn_evidence(state: dict) -> tuple[list[dict], list[ToolUse]]:
    if route_of(state) == "direct":
        single = state.get("single_agent") or {}
        tools = [ToolUse(tool=t["tool"], category=t.get("category") or "unknown", ok=t["ok"],
                         error_kind=t.get("error_kind")) for t in single.get("tools", [])]
        return list(single.get("observations") or []), tools
    research = state.get("research") or {}
    return list(research.get("evidence") or []), [ToolUse.model_validate(t) for t in research.get("tools_used", [])]


def make_reverify_edit_node(graph: CompiledStateGraph | None) -> Callable[[dict], dict]:
    """A edição humana é verificada contra a evidência do turno; sem verificador, fica marcada como não verificada."""

    def reverify_edit(state: dict) -> dict:
        pending = dict(state.get("pending_edit") or {})
        edited = pending.get("answer", "")
        # motivos de uma edição anterior não valem para esta
        escalation = [r for r in state.get("escalation") or [] if "edição humana" not in r]
        if graph is None:
            pending |= {"status": "unverified", "verification": None, "delivered": edited}
            escalation.append("edição humana sem verificação automática disponível")
        else:
            evidence, tools = _turn_evidence(state)
            report = run_verification(graph, VerificationTask(query=state.get("user_query", ""), summary=edited,
                                                              evidence=evidence, tools_used=tools))
            delivered = edited
            if report.status not in {"verified", "verification_failed"}:
                result = VerificationResult.model_validate(report.result)
                delivered = cautious_answer(edited, result.claims, result.logical_findings)
            pending |= {"status": report.status, "verification": report.summary(), "delivered": delivered}
            if report.status in {"contradicted", "verification_failed"}:
                escalation.append(f"a edição humana ficou com verificação '{report.status}'")
        return {"pending_edit": pending, "escalation": list(dict.fromkeys(escalation)),
                "protocol": [_event(state, 1, sender="verification", receiver="supervisor",
                                    message="edit_verification", summary=f"edição: status={pending['status']}")]}

    return reverify_edit
