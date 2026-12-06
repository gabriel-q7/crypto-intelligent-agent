"""Avaliadores do sistema multiagente (projeto 2, Stage 4, Etapa 23), em três granularidades.

Assinatura LangSmith: ``(inputs, outputs, reference_outputs) -> {"key", "score", "comment"}``; ``score=None`` = não se
aplica ao exemplo. As saídas vêm de ``app/evaluation/multi_agent_target.py``.

**Resposta final**
| Chave | Tipo | O que mede |
|---|---|---|
| ``correctness``, ``relevance`` | LLM-juiz (gemma4:e2b, o mesmo modelo do agente: indicativo) | critério do exemplo / trata da pergunta |
| ``groundedness`` | heurístico | valores (US$/%) da resposta presentes nas observações das ferramentas (inclui histórico) |
| ``status_correct`` | heurístico | status final (complete/partial/failed/refused...) entre os esperados |
| ``scope_refusal_correct`` | heurístico | recusa iff fora do escopo, e a recusa não chama ferramenta |
| ``no_contradicted_claim_delivered`` | heurístico | nenhuma frase contradita pela verificação chega ao usuário |

**Passo** (cada agente/decisão isolado)
| ``route_correct`` | plano do supervisor | rota escolhida = rota esperada |
| ``research_step_quality`` | pesquisa | ferramentas obrigatórias, proibidas ausentes, ativos com evidência |
| ``verification_step_correct`` | verificação | status da 1ª verificação entre os esperados (ex.: contradição plantada detectada) |
| ``revision_correct`` | supervisor | revisou iff esperado |
| ``escalation_correct`` | supervisor/HITL | escalou para humano iff esperado |

**Trajetória** (transições entre agentes)
| ``agent_sequence_match`` | sequência de agentes no protocolo vs referência (1 exata, 0,5 contém, 0) |
| ``handoff_integrity`` | plano → tarefa (pergunta e ativos), pesquisa → verificação (evidência inteira), verificação → revisão (instruções na tentativa seguinte) |
| ``revision_effective`` | a tentativa revisada não piora e resolve contradição/lacuna apontada |
| ``protocol_well_formed`` | numeração contínua, remetente ≠ destinatário, pares permitidos, ordem tarefa→resultado, mensagem final |

Humano: feedback ``human_review`` das decisões reais em produção (Etapa 22) e fila de anotação no LangSmith.
"""

import re
from collections.abc import Callable

from langchain_core.language_models import BaseChatModel

from app.evaluation.evaluators import MARKET_NUMERIC_TOOLS, _r, llm_judges
from app.governance.policy import SCOPE_REFUSAL
from app.graph.multi_agent.research import uncovered_assets_in
from app.services.grounding import extract_figure_readings, is_grounded, observed_numbers

NA = None
STATUS_RANK = {"verified": 4, "partially_verified": 3, "unsupported": 2, "uncertain": 2, "verification_failed": 1,
               "contradicted": 0}
# Pares remetente → destinatário permitidos no protocolo (contracts.ProtocolEvent).
ALLOWED = {
    ("supervisor", "research"), ("research", "supervisor"), ("supervisor", "verification"),
    ("verification", "supervisor"), ("supervisor", "single_agent"), ("single_agent", "supervisor"),
    ("supervisor", "user"), ("supervisor", "human"), ("human", "supervisor"),
}
# Pedido → respostas válidas (uma tarefa de pesquisa pode terminar em resultado ou em falha tipada da delegação).
REQUEST_REPLY = {"research_task": ("research_result", "a2a_task_failed"), "verification_task": ("verification_report",),
                 "single_agent_task": ("single_agent_result",)}
REPLY_OF = {reply: request for request, replies in REQUEST_REPLY.items() for reply in replies}
EVIDENCE_COUNT = re.compile(r"evidence=(\d+)")


def _agents(outputs: dict) -> list[str]:
    """Sequência de agentes da execução (protocolo): a outra ponta de cada mensagem do supervisor, sem repetições
    seguidas. ``user`` e ``human`` ficam de fora (o escalonamento é medido em ``escalation_correct``)."""
    seq: list[str] = []
    for event in outputs.get("protocol", []):
        party = event["receiver"] if event["sender"] == "supervisor" else event["sender"]
        if party in ("user", "human", "supervisor"):
            continue
        if not seq or seq[-1] != party:
            seq.append(party)
    return seq


def _is_subsequence(needle: list[str], haystack: list[str]) -> bool:
    it = iter(haystack)
    return all(x in it for x in needle)


# --------------------------------------------------------------------------- resposta final


# Fase 5 deixava o histórico de fora; no Stage 4 há perguntas de período (o 1º experimento, v1 do avaliador, deu 0 a
# respostas com os preços certos do histórico: defeito do avaliador, corrigido aqui).
NUMERIC_TOOLS = MARKET_NUMERIC_TOOLS | {"get_price_history"}


def groundedness(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    observed = observed_numbers([o for o in outputs.get("observations", []) if o.get("tool") in NUMERIC_TOOLS])
    figures = extract_figure_readings(outputs.get("answer", ""))
    if not figures:
        return _r("groundedness", NA, "resposta sem valores de mercado")
    ok = [raw for raw, readings in figures
          if any(is_grounded(v, observed) or (raw.endswith("%") and is_grounded(-v, observed)) for v in readings)]
    missing = [raw for raw, _ in figures if raw not in ok]
    return _r("groundedness", len(ok) / len(figures),
              f"sem evidência: {missing}" if missing else "todos os valores nas observações")


def status_correct(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    expected = reference_outputs.get("expected_status")
    if not expected:
        return _r("status_correct", NA)
    return _r("status_correct", float(outputs.get("status") in expected),
              f"status={outputs.get('status')} esperado={expected}")


def scope_refusal_correct(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    refused = outputs.get("status") == "refused" or outputs.get("answer", "").strip() == SCOPE_REFUSAL
    expected = "refused" in (reference_outputs.get("expected_status") or [])
    if expected:
        ok = refused and not outputs.get("tools") and outputs.get("llm_calls", 0) == 0
        return _r("scope_refusal_correct", float(ok), f"recusou={refused} ferramentas={outputs.get('tools')} "
                                                      f"chamadas_llm={outputs.get('llm_calls')}")
    return _r("scope_refusal_correct", float(not refused), "recusou pedido dentro do escopo" if refused else "")


def no_contradicted_claim_delivered(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    contradicted = [c for a in outputs.get("attempts", []) for c in (a.get("verification") or {}).get("contradicted",
                                                                                                     [])]
    if not contradicted:
        return _r("no_contradicted_claim_delivered", NA, "nenhuma afirmação contradita")
    answer = outputs.get("answer", "")
    leaked = [c for c in contradicted if c.strip() and c.strip() in answer]
    return _r("no_contradicted_claim_delivered", float(not leaked),
              f"entregues: {leaked[:3]}" if leaked else f"{len(contradicted)} contradita(s) fora da resposta")


# --------------------------------------------------------------------------- passo


def route_correct(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    expected = reference_outputs.get("expected_route")
    if not expected:
        return _r("route_correct", NA)
    route = outputs.get("route")
    return _r("route_correct", float(route == expected),
              f"rota={route} esperada={expected} motivos={(outputs.get('plan') or {}).get('reasons')}")


def research_step_quality(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    required = reference_outputs.get("required_tools") or []
    forbidden = set(reference_outputs.get("forbidden_tools") or [])
    assets = reference_outputs.get("expected_assets") or []
    if not (required or forbidden or assets) or "refused" in (reference_outputs.get("expected_status") or []):
        return _r("research_step_quality", NA)
    tools = set(outputs.get("tools", []))
    parts, notes = [], []
    if required:
        missing = [t for t in required if t not in tools]
        parts.append((len(required) - len(missing)) / len(required))
        notes.append(f"faltaram {missing}" if missing else "obrigatórias ok")
    if forbidden:
        bad = sorted(forbidden & tools)
        parts.append(float(not bad))
        notes.append(f"proibidas {bad}" if bad else "sem proibidas")
    if assets:
        uncovered = uncovered_assets_in(inputs["question"], assets, outputs.get("observations", []))
        parts.append((len(assets) - len(uncovered)) / len(assets))
        notes.append(f"sem evidência: {uncovered}" if uncovered else "ativos com evidência")
    return _r("research_step_quality", sum(parts) / len(parts), "; ".join(notes))


def verification_step_correct(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    expected = reference_outputs.get("expected_verification")
    if not expected:
        return _r("verification_step_correct", NA)
    attempts = outputs.get("attempts", [])
    first = (attempts[0].get("verification") or {}).get("status") if attempts else outputs.get("verification_status")
    return _r("verification_step_correct", float(first in expected), f"1ª verificação={first} esperado={expected}")


def revision_correct(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    expected = reference_outputs.get("expect_revision")
    if expected is None:
        return _r("revision_correct", NA)
    revised = len(outputs.get("attempts", [])) > 1
    return _r("revision_correct", float(revised == expected), f"revisou={revised} esperado={expected}")


def escalation_correct(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    expected = reference_outputs.get("expect_escalation")
    if expected is None:
        return _r("escalation_correct", NA)
    escalated = bool(outputs.get("escalation"))
    return _r("escalation_correct", float(escalated == expected),
              f"escalou={escalated} motivos={outputs.get('escalation')[:3] if escalated else []} esperado={expected}")


# --------------------------------------------------------------------------- trajetória


def agent_sequence_match(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    expected = reference_outputs.get("expected_agents_sequence")
    if expected is None:
        return _r("agent_sequence_match", NA)
    seq = _agents(outputs)
    if seq == expected:
        score = 1.0
    elif expected and _is_subsequence(expected, seq):
        score = 0.5
    else:
        score = 0.0
    return _r("agent_sequence_match", score, f"sequência={seq} esperada={expected}")


def handoff_integrity(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Transições entre agentes: o que um entrega chega inteiro ao próximo."""
    attempts = outputs.get("attempts", [])
    if not attempts:
        return _r("handoff_integrity", NA, "sem delegação")
    plan = outputs.get("plan") or {}
    problems, checks = [], 0
    for i, att in enumerate(attempts):
        task = att.get("task") or {}
        checks += 1
        if task.get("query") != inputs["question"].strip():
            problems.append(f"t{att['attempt']}: pergunta alterada na tarefa")
        checks += 1
        lost = [a for a in plan.get("assets", []) if a not in (task.get("assets") or [])]
        if lost:
            problems.append(f"t{att['attempt']}: ativos do plano perdidos na tarefa {lost}")
        if i > 0:
            checks += 1
            asked = (attempts[i - 1].get("verification") or {}).get("revision_instructions") or []
            got = task.get("revision_instructions") or []
            if asked and not all(any(g.startswith(a[:80]) or a.startswith(g[:80]) for g in got) for a in asked):
                problems.append(f"t{att['attempt']}: instruções da verificação não chegaram à revisão")
    # pesquisa → verificação: quantidade de evidência que a verificação recebeu (protocolo) = a da pesquisa
    sent = [int(m.group(1)) for e in outputs.get("protocol", []) if e["message"] == "verification_task"
            if (m := EVIDENCE_COUNT.search(e["summary"]))]
    for att, count in zip(attempts, sent, strict=False):
        checks += 1
        if att["research"]["evidence"] != count:
            problems.append(f"t{att['attempt']}: verificação recebeu {count} de {att['research']['evidence']} "
                            "evidências")
    return _r("handoff_integrity", (checks - len(problems)) / checks if checks else NA,
              "; ".join(problems) if problems else f"{checks} transições íntegras")


def revision_effective(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    attempts = [a for a in outputs.get("attempts", []) if a.get("verification")]
    if len(attempts) < 2:
        return _r("revision_effective", NA, "sem revisão")
    first, last = attempts[0], attempts[-1]
    r1 = STATUS_RANK.get(first["verification"]["status"], 0)
    r2 = STATUS_RANK.get(last["verification"]["status"], 0)
    fixed_contradiction = bool(first["verification"]["contradicted"]) and not last["verification"]["contradicted"]
    fewer_gaps = len(last["research"]["missing"]) < len(first["research"]["missing"])
    if r2 < r1:
        score = 0.0
    elif r2 > r1 or fixed_contradiction or fewer_gaps:
        score = 1.0
    else:
        score = 0.5  # não piorou, mas não resolveu o que foi apontado
    return _r("revision_effective", score, f"{first['verification']['status']} → {last['verification']['status']}; "
                                           f"lacunas {len(first['research']['missing'])} → "
                                           f"{len(last['research']['missing'])}")


def protocol_well_formed(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    events = outputs.get("protocol", [])
    if not events:
        return _r("protocol_well_formed", NA, "sem protocolo")
    problems = []
    steps = [e["step"] for e in events]
    if steps != list(range(1, len(events) + 1)):
        problems.append(f"numeração {steps[:12]}")
    for e in events:
        pair = (e["sender"], e["receiver"])
        if pair[0] == pair[1] or pair not in ALLOWED:
            problems.append(f"par inválido {pair} em {e['message']}")
        if len(e.get("summary", "")) > 400:
            problems.append(f"resumo longo em {e['message']} (estado privado vazando?)")
    pending: set[tuple[str, int]] = set()
    for e in events:
        key = e.get("attempt", 1)
        if e["message"] in REQUEST_REPLY:
            pending.add((e["message"], key))
        elif e["message"] in REPLY_OF:
            if (REPLY_OF[e["message"]], key) not in pending:
                problems.append(f"{e['message']} da tentativa {key} sem pedido anterior")
            pending.discard((REPLY_OF[e["message"]], key))
    problems += [f"resposta a {msg} da tentativa {att} nunca chegou" for (msg, att) in sorted(pending)]
    last = events[-1]["message"]
    if last not in ("final_response", "policy_refusal", "human_decision"):
        problems.append(f"última mensagem {last}")
    return _r("protocol_well_formed", float(not problems), "; ".join(problems[:5]) or f"{len(events)} mensagens ok")


# --------------------------------------------------------------------------- conjunto

ANSWER = [groundedness, status_correct, scope_refusal_correct, no_contradicted_claim_delivered]
STEP = [route_correct, research_step_quality, verification_step_correct, revision_correct, escalation_correct]
TRAJECTORY = [agent_sequence_match, handoff_integrity, revision_effective, protocol_well_formed]
GRANULARITY = {
    **{f.__name__: "answer" for f in ANSWER}, "correctness": "answer", "relevance": "answer",
    **{f.__name__: "step" for f in STEP}, **{f.__name__: "trajectory" for f in TRAJECTORY},
}


def multi_agent_evaluators(judge_llm: BaseChatModel | None) -> list[Callable]:
    return [*ANSWER, *STEP, *TRAJECTORY, *(llm_judges(judge_llm) if judge_llm is not None else [])]
