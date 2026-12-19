"""Revisão humana no grafo do supervisor (Stage 3, human-in-the-loop).

    compose | single_agent → human_review ─┬─(approve | reject)→ finalize
                                           ├─(edit)→ reverify_edit → human_review
                                           └─(retry)→ human_retry ─┬→ research (rota delegada)
                                                                   └→ manage_history (rota direta → delegada)

- ``human_review`` pausa a execução com ``interrupt()`` e entrega ao revisor só dados públicos: resposta proposta,
  status, resumo da verificação, evidência desatualizada, limitações, os motivos de escalonamento e a PERGUNTA
  (``review_question``, ``review_question.py``): a dúvida principal em linguagem clara, os trechos que a causaram e as
  opções com efeito conhecido. O revisor responde com ``option_id`` (ou, no contrato antigo, com ``action``). O
  checkpoint da thread guarda a pausa; a retomada é ``Command(resume=HumanDecision)`` na mesma thread.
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
- ``retry``: nova pesquisa com a instrução da opção escolhida (ou a escrita pelo revisor), limitada por
  ``max_retries``. Na rota delegada, vira uma nova tentativa da pesquisa (mesma tarefa + instrução); na rota direta,
  o turno passa para os especialistas (pesquisa + verificação). O resultado volta para a revisão (ou é entregue sem
  pausa no modo ``on_risk``, se vier completo e verificado). A instrução do revisor entra na tarefa como dado não
  confiável, como as instruções da verificação.

O nó ``human_review`` é reexecutado do início na retomada (semântica do ``interrupt``), por isso o ``review_id`` é
determinístico (turno + rodada) e o nó não publica eventos nem grava auditoria antes da pausa.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError, model_validator

from app.governance.untrusted import scan_injection
from app.graph.multi_agent.contracts import (
    HUMAN_REQUEST_PREFIX,
    ProtocolEvent,
    ResearchResult,
    ResearchTask,
    ToolUse,
    VerificationReport,
    VerificationTask,
)
from app.graph.multi_agent.review_question import INSTRUCTION, OPTION_ACTION, build_question
from app.graph.multi_agent.verification import run_verification
from app.observability.tracing import review_feedback
from app.verification.policy import cautious_answer
from app.verification.schemas import VerificationResult

HitlMode = Literal["always", "on_risk", "off"]
Action = Literal["approve", "reject", "edit", "retry"]
REJECTED_ANSWER = ("A análise deste turno foi rejeitada pelo revisor humano e não será entregue. Reformule a "
                   "pergunta ou peça uma nova análise.")
INVALID_DECISIONS = 3


class HumanDecision(BaseModel):
    """Valor de ``Command(resume=...)``. ``reviewer_id`` vem da autorização da aplicação, nunca do cliente."""

    review_id: str = Field(min_length=1, max_length=120)
    # ``option_id`` (opção da pergunta) é o caminho normal; ``action`` sozinho continua aceito (contrato do Stage 3,
    # avaliação e smoke). Com os dois, precisam concordar.
    action: Action | None = None
    option_id: str | None = Field(default=None, min_length=1, max_length=40)
    instruction: str | None = Field(default=None, max_length=500)
    reviewer_id: str = Field(min_length=1, max_length=80)
    edited_answer: str | None = Field(default=None, max_length=8000)
    comment: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _consistent(self):
        if self.action is None and self.option_id is None:
            raise ValueError("informe option_id (opção da pergunta) ou action")
        if self.action == "edit" and not (self.edited_answer or "").strip():
            raise ValueError("a edição precisa do texto editado (edited_answer)")
        if self.action != "edit" and self.edited_answer:
            raise ValueError("edited_answer só vale para action=edit")
        if self.option_id == INSTRUCTION and not (self.instruction or "").strip():
            raise ValueError("a opção 'instruction' precisa do texto da instrução")
        return self


def resolve_decision(decision: HumanDecision, payload: dict) -> tuple[str, dict | None]:
    """``(ação, opção)`` da decisão contra a pergunta pendente. ``ValueError`` com o motivo quando não vale."""
    question = payload.get("review_question") or {}
    option = None
    if decision.option_id is not None:
        if decision.option_id == INSTRUCTION:
            if not question.get("allow_instruction"):
                raise ValueError("instrução livre não permitida nesta revisão")
            option = {"id": INSTRUCTION, "action": "retry", "label": "Outra instrução"}
        else:
            option = next((o for o in question.get("options") or [] if o["id"] == decision.option_id), None)
            if option is None:
                raise ValueError(f"opção {decision.option_id} não existe nesta revisão")
        if decision.action is not None and decision.action != option["action"]:
            raise ValueError(f"opção {option['id']} não corresponde à ação {decision.action}")
    action = option["action"] if option else decision.action
    if action not in payload["allowed_actions"]:
        raise ValueError(f"ação {action} não permitida nesta rodada")
    return action, option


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


def review_payload(state: dict, review_id: str, reasons: list[str], can_edit: bool, can_retry: bool = False,
                   question: dict | None = None) -> dict:
    """O que o revisor vê (público). Nada de mensagens, prompts ou observações brutas."""
    pending = state.get("pending_edit")
    actions = ["approve", "reject"] + (["edit"] if can_edit else []) + (["retry"] if can_retry else [])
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
        "allowed_actions": actions,
        "round": state.get("review_round", 0),
        "review_question": question,
    }


def _event(state: dict, offset: int, **fields) -> dict:
    return ProtocolEvent(step=len(state.get("protocol", [])) + offset, **fields).model_dump()


def make_human_review_node(mode: HitlMode, max_edit_rounds: int, feedback: bool = False,
                           max_retries: int = 0) -> Callable[[dict], dict]:
    """``feedback=True``: cada decisão vira feedback ``human_review`` no LangSmith (run raiz do turno, via
    ``execution_id``; só com tracing ligado). ``max_retries``: novas pesquisas pedidas pelo revisor por turno (0 =
    sem a opção)."""

    def send_feedback(state: dict, action: str, reviewer: str | None, comment: str | None, reasons: list[str]):
        if feedback:
            review_feedback(state.get("execution_id"), action, reviewer, comment, reasons)

    def human_review(state: dict) -> dict:
        reasons = escalation_reasons(state)
        pending = state.get("pending_edit")
        # Decisões anteriores do mesmo turno (ex.: "pesquisar de novo") ficam no registro final.
        previous = state.get("review") or {}
        earlier = [*(previous.get("earlier") or []),
                   {k: previous.get(k) for k in ("action", "option_label", "reviewer_id", "instruction")}
                   ] if previous.get("required") else []
        if mode == "on_risk" and not reasons and current_status(state) == "complete" and not pending:
            return {"review": {"required": bool(earlier), "action": "auto_approved", "reasons": [],
                               "earlier": earlier, "reviewer_id": None}}
        round_ = state.get("review_round", 0)
        retries = (state.get("human_retry") or {}).get("count", 0)
        review_id = f"{state.get('turn_id')}:r{round_}"
        can_retry = retries < max_retries
        summary = (pending or {}).get("verification") if (pending or {}).get("status") else verification_summary(state)
        question, instructions = build_question(state, reasons, summary, current_status(state), can_retry)
        payload = review_payload(state, review_id, reasons, can_edit=round_ - retries < max_edit_rounds,
                                 can_retry=can_retry, question=question)
        decision, action, option, problems = None, None, None, []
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
            else:
                try:
                    action, option = resolve_decision(candidate, payload)
                except ValueError as exc:
                    problems.append(str(exc))
                else:
                    decision = candidate
                    break
            payload = {**payload, "error": problems[-1]}
        record = {"required": True, "review_id": review_id, "round": round_, "reasons": reasons,
                  "question": question["title"], "earlier": earlier, "at": datetime.now(UTC).isoformat()}
        protocol = [_event(state, 1, sender="supervisor", receiver="human", message="human_review_request",
                           summary=f"{review_id} status={payload['status']} escalonamento={len(reasons)} "
                                   f"pergunta={question['kind']}")]
        if decision is None:  # falha fechada: decisões inválidas repetidas = rejeição
            record |= {"action": "reject", "reviewer_id": None, "invalid_decisions": problems}
            send_feedback(state, "reject", None, "decisões inválidas repetidas", reasons)
            return {"final_response": REJECTED_ANSWER, "review": record, "pending_edit": None,
                    "protocol": [*protocol, _event(state, 2, sender="human", receiver="supervisor",
                                                   message="human_decision", summary="rejeição: decisões inválidas")]}
        record |= {"action": action, "reviewer_id": decision.reviewer_id, "comment": decision.comment,
                   "option_id": option["id"] if option else None, "option_label": option["label"] if option else None}
        send_feedback(state, action, decision.reviewer_id, decision.comment, reasons)
        protocol.append(_event(state, 2, sender="human", receiver="supervisor", message="human_decision",
                               summary=f"{action} por {decision.reviewer_id}"
                                       + (f" (opção {option['id']})" if option else "")))
        if action == "edit":
            return {"review": record, "review_round": round_ + 1, "protocol": protocol,
                    "pending_edit": {"answer": decision.edited_answer.strip(), "reviewer_id": decision.reviewer_id}}
        if action == "retry":
            preset, fresh = instructions.get(option["id"] if option else "retry", instructions.get("retry", ("", False)))
            typed = (decision.instruction or "").strip()
            instruction = "; ".join(x for x in (typed, preset) if x) or "refaça a pesquisa"
            record["instruction"] = typed or None
            return {"review": record, "review_round": round_ + 1, "pending_edit": None, "protocol": protocol,
                    "human_retry": {"count": retries + 1, "instruction": instruction, "fresh": fresh,
                                    "reviewer_id": decision.reviewer_id}}
        if action == "reject":
            return {"final_response": REJECTED_ANSWER, "review": record, "pending_edit": None, "protocol": protocol}
        answer = (pending or {}).get("delivered") or state.get("final_response", "")
        if reasons:
            answer += ("\n\nAviso: resposta aprovada por revisor humano apesar de: " + "; ".join(reasons) + ".")
        return {"final_response": answer, "review": record, "pending_edit": None, "protocol": protocol}

    return human_review


def route_after_human_review(state: dict) -> str:
    action = (state.get("review") or {}).get("action")
    return {"edit": "reverify_edit", "retry": "human_retry"}.get(action, "finalize")


HUMAN_INSTRUCTION = HUMAN_REQUEST_PREFIX + "{}"
INJECTION_IN_INSTRUCTION = "a instrução do revisor contém possível tentativa de prompt injection ({})"


def human_retry(state: dict) -> dict:
    """Prepara a nova pesquisa pedida pelo revisor. A instrução entra como dado não confiável (bloco de revisão da
    tarefa na rota delegada; contexto da conversa na rota direta), nunca nas restrições do supervisor."""
    retry = state.get("human_retry") or {}
    instruction = HUMAN_INSTRUCTION.format(retry.get("instruction") or "refaça a pesquisa")
    # Os motivos da tentativa anterior foram vistos pelo revisor; a nova tentativa gera os dela.
    escalation = [INJECTION_IN_INSTRUCTION.format(", ".join(hits))] if (hits := scan_injection(instruction)) else []
    update: dict = {"escalation": escalation, "decision": None, "final_response": ""}
    if route_of(state) == "direct" or not state.get("task"):
        plan = dict(state.get("plan") or {})
        update["plan"] = {**plan, "route": "delegate", "reasons": [*(plan.get("reasons") or []), "human_retry"]}
        summary = "rota direta → especialistas: " + instruction
    else:
        task = ResearchTask.model_validate(state["task"])
        research = ResearchResult.model_validate(state["research"])
        raw = state.get("verification")
        report = VerificationReport.model_validate(raw) if raw else None
        fresh = bool(retry.get("fresh"))
        new = task.model_copy(update={
            "attempt": len(state.get("attempts") or []) + 1,
            "revision_instructions": [instruction, *(report.revision_instructions if report and not fresh else [])],
            "previous_summary": research.summary,
            "prior_observations": [] if fresh else research.evidence,
            "prior_tools": [] if fresh else research.tools_used,
        })
        update["task"] = new.model_dump(mode="json")
        summary = instruction + (" (sem a evidência anterior)" if fresh else "")
    update["protocol"] = [_event(state, 1, sender="supervisor", receiver="research", message="revision_request",
                                 summary=summary[:240])]
    return update


def route_after_human_retry(state: dict) -> str:
    """Rota delegada: nova tentativa da pesquisa. Rota direta (sem tarefa): o turno passa pelos especialistas."""
    return "research" if state.get("task") else "manage_history"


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
