"""Projeto 2 (LangGraph), Etapa 5: Reflexion (reflexão estruturada → revisão → avaliação final), limitado e fundamentado."""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START

from app.graph import (
    build_react_graph,
    build_reflexion_graph,
    graph_config,
    open_checkpointer,
    reflexion_config,
    run_react,
    run_reflexion,
    thread_id_for,
)
from app.graph.checkpointer import close_checkpointer
from app.graph.memory import INTERNAL_KEY
from app.graph.reflexion import ReflectionOutput, ground_llm_issues, reflection_feedback
from app.verification.evidence import build_evidence
from app.verification.schemas import Claim, ClaimVerification, LogicalFinding
from tests.unit.phase5_fakes import OBS_BTC, ScriptedToolChat, ScriptedVerifier, result, scripted, tool_call
from tests.unit.test_graph_tools_evidence import calls_msg, tools

NO_ISSUES = json.dumps({"issues": []})


class SpyChat(ScriptedToolChat):
    """Chat roteirizado que registra as mensagens recebidas (para inspecionar o prompt da reflexão)."""

    seen: list = []
    error: str = ""

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        if self.error:
            raise RuntimeError(self.error)
        return super()._generate(messages, *args, **kwargs)


def critic(*outputs: str | dict, error: str = "") -> SpyChat:
    base = scripted(*[o if isinstance(o, str) else json.dumps(o) for o in outputs])
    return SpyChat(messages=base.messages, seen=[], error=error)


def claim(text: str, label: str, evidence_ids: list[str] | None = None, rationale: str = "") -> ClaimVerification:
    return ClaimVerification(claim=Claim(id="C1", text=text, kind="numeric", sentence_index=0), label=label,
                             method="numeric_check", evidence_ids=evidence_ids or [], rationale=rationale)


def graph(llm, verifier, reflection_llm, calls=None, **kwargs):
    return build_reflexion_graph(llm, tools(calls), verifier=verifier, reflection_llm=reflection_llm, **kwargs)


def nodes_called(run) -> list[str]:
    return [c["node"] for c in run.llm_calls]


def feedback_messages(run) -> list[HumanMessage]:
    return [m for m in run.messages if isinstance(m, HumanMessage) and m.additional_kwargs.get(INTERNAL_KEY)]


# --------------------------------------------------------------------------- estrutura


def test_reflexion_graph_structure_is_separate_and_explicit():
    g = graph(scripted("ok"), ScriptedVerifier(), critic(NO_ISSUES), prefetch=True).get_graph()
    assert set(g.nodes) == {START, "manage_history", "prefetch", "generate_initial_answer", "tools",
                            "collect_evidence", "verify_answer", "reflect", "revise_answer",
                            "evaluate_final_answer", "finalize", END}
    edges = {(e.source, e.target, e.conditional) for e in g.edges}
    assert {("prefetch", "generate_initial_answer", False), ("generate_initial_answer", "tools", True),
            ("generate_initial_answer", "collect_evidence", True), ("tools", "generate_initial_answer", True),
            ("tools", "revise_answer", True), ("revise_answer", "tools", True),
            ("revise_answer", "collect_evidence", True), ("collect_evidence", "verify_answer", False),
            ("verify_answer", "reflect", True), ("verify_answer", "evaluate_final_answer", True),
            ("reflect", "revise_answer", True), ("reflect", "evaluate_final_answer", True),
            ("evaluate_final_answer", "finalize", False), ("finalize", END, False)} <= edges


# --------------------------------------------------------------------------- ciclo reflexão → revisão


def test_good_initial_answer_is_reflected_on_but_not_revised():
    calls: list = []
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), "BTC está em US$ 81.545,05 (CoinPaprika).")
    verifier = ScriptedVerifier(result("verified"))
    run = run_reflexion(graph(llm, verifier, critic(NO_ISSUES), calls), "Preço do BTC?")

    assert nodes_called(run) == ["generate_initial_answer", "generate_initial_answer", "reflect"]
    assert len(verifier.calls) == 1 and calls == [("get_market_data", "BTC")]
    assert run.answer == "BTC está em US$ 81.545,05 (CoinPaprika)." and run.status == "complete"
    meta = run.metadata["reflexion"]
    assert meta["selected"] == "initial" and meta["revisions"] == 0 and meta["issues"] == 0
    assert not feedback_messages(run) and run.original_answer is None


def test_contradiction_found_by_verifier_drives_the_revision_with_real_evidence():
    calls: list = []
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), "BTC está em US$ 90.000.",
                   "BTC está em US$ 81.545,05 (CoinPaprika, 2026-11-05 00:51 UTC).")
    verifier = ScriptedVerifier(
        result("contradicted", claims=[claim("BTC está em US$ 90.000", "contradiction", ["E1"], "preço difere")]),
        result("verified"))
    reflection_llm = critic(NO_ISSUES)
    run = run_reflexion(graph(llm, verifier, reflection_llm, calls), "Preço do BTC?")

    # a reflexão viu a pergunta, a resposta, o achado do verificador e a evidência real com fonte e horário
    prompt = reflection_llm.seen[0][1].content
    assert "BTC está em US$ 90.000." in prompt and "[contradicted]" in prompt
    assert "[E1] get_market_data (CoinPaprika, coletado em 2026-11-05T00:51:00+00:00)" in prompt
    # a revisão recebeu a reflexão estruturada, com a evidência citada
    (feedback,) = feedback_messages(run)
    assert feedback.additional_kwargs[INTERNAL_KEY] == "reflection"
    assert "[contradito]" in feedback.content and "Evidência: [E1]" in feedback.content and "preço US$ 81.545,05" in feedback.content
    assert nodes_called(run) == ["generate_initial_answer", "generate_initial_answer", "reflect", "revise_answer"]
    assert calls == [("get_market_data", "BTC")]  # a revisão usou a observação já obtida
    assert run.answer.startswith("BTC está em US$ 81.545,05") and run.original_answer == "BTC está em US$ 90.000."
    meta = run.metadata["reflexion"]
    assert meta["selected"] == "revision_1" and meta["statuses"] == ["contradicted", "verified"]
    assert meta["issues_by_origin"] == {"verifier": 1, "rule": 0, "reflection": 0} and meta["answer_changed"]
    v = run.verification
    assert v.correction_attempted and v.corrected_passed and v.original_status == "contradicted"


def test_reflection_finds_what_verification_misses_and_revision_fetches_the_missing_data():
    calls: list = []
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), "BTC está em US$ 81.545,05 (CoinPaprika).",
                   tool_call("get_market_data", {"asset": "ETH"}, "c2"),
                   "BTC US$ 81.545,05 e ETH US$ 2.426,11 (CoinPaprika); ETH teve a maior alta em 24h (+7,27%).")
    verifier = ScriptedVerifier(result("verified"), result("verified"))
    reflection = {"issues": [{"kind": "needs_data", "problem": "a pergunta também pede o ETH, que não foi respondido",
                              "evidence_ids": [], "fix": "consulte o ETH e compare", "tool": "get_market_data"}]}
    run = run_reflexion(graph(llm, verifier, critic(reflection), calls), "Compare BTC e ETH em 24h.")

    assert calls == [("get_market_data", "BTC"), ("get_market_data", "ETH")]
    assert [c[2] for c in verifier.calls] == [1, 2]  # a nova observação entrou na evidência da avaliação final
    (feedback,) = feedback_messages(run)
    assert "[falta dado] a pergunta também pede o ETH" in feedback.content and "(ferramenta: get_market_data)" in feedback.content
    assert "ETH US$ 2.426,11" in run.answer
    meta = run.metadata["reflexion"]
    assert meta["issues_by_origin"]["reflection"] == 1 and meta["selected"] == "revision_1" and meta["answer_changed"]
    assert [s.tool for s in run.steps] == ["get_market_data", "get_market_data"]


def test_agent_failure_rules_of_the_baseline_feed_the_reflection():
    llm = scripted(tool_call("get_market_data", {"asset": "BTC"}, "c1"), "", "BTC US$ 81.545,05 (CoinPaprika).")
    verifier = ScriptedVerifier(result("verified"), result("verified"))
    run = run_reflexion(graph(llm, verifier, critic(NO_ISSUES)), "Preço do BTC?")
    record = run.metadata["reflexion"]
    assert record["issues_by_origin"]["rule"] == 1 and "agent_failure" in record["issue_kinds"]
    assert run.answer == "BTC US$ 81.545,05 (CoinPaprika)."


def test_worse_revision_is_not_delivered():
    llm = scripted("BTC está em US$ 81.545,05 (CoinPaprika).", "BTC está em US$ 95.000.")
    reflection = {"issues": [{"kind": "missing_source", "problem": "falta o horário", "fix": "inclua o horário"}]}
    verifier = ScriptedVerifier(result("verified"), result("contradicted"))
    run = run_reflexion(graph(llm, verifier, critic(reflection)), "Preço do BTC?")
    assert run.answer == "BTC está em US$ 81.545,05 (CoinPaprika)."
    assert run.metadata["reflexion"]["selected"] == "initial" and not run.metadata["reflexion"]["answer_changed"]
    assert run.verification.status == "verified" and run.status == "complete"


def test_empty_initial_answer_loses_to_unsupported_revision_which_is_delivered_cautiously():
    llm = scripted("", "O BTC custava US$ 63.000 no halving.")
    unsupported = result("unsupported", claims=[claim("O BTC custava US$ 63.000 no halving", "neutral")])
    run = run_reflexion(graph(llm, ScriptedVerifier(result("verified"), unsupported), critic(NO_ISSUES)),
                        "Preço do BTC no halving?")
    assert run.metadata["reflexion"]["selected"] == "revision_1"
    assert "(não confirmado pelas fontes consultadas)" in run.answer and "Aviso:" in run.answer


# --------------------------------------------------------------------------- fundamentação da crítica do modelo


def test_llm_critique_cannot_invent_evidence_or_tools():
    evidence = {e.id: e for e in build_evidence([OBS_BTC])}
    output = ReflectionOutput.model_validate({"issues": [
        {"kind": "contradicted", "problem": "preço errado", "evidence_ids": ["E99"]},
        {"kind": "contradicted", "problem": "variação errada", "evidence_ids": ["E1", "E7"]},
        {"kind": "needs_data", "problem": "falta o volume", "tool": "get_bloomberg_quote"},
        {"kind": "style", "problem": "x" * 900},
        {"kind": "logic", "problem": "ignorado: acima do limite de 3"},
    ]})
    issues, stats = ground_llm_issues(output, evidence, {"get_market_data"})

    assert [i.kind for i in issues] == ["unsupported", "contradicted", "needs_data"]
    assert issues[0].evidence_ids == [] and issues[1].evidence_ids == ["E1"] and issues[2].tool is None
    assert stats == {"dropped_evidence_refs": 2, "invalid_tools": 1, "downgraded_contradictions": 1, "duplicates": 0,
                     "unfounded_missing_source": 0}
    assert all(i.origin == "reflection" for i in issues)


def test_unknown_kind_and_long_text_are_normalized():
    output = ReflectionOutput.model_validate({"issues": [{"kind": "style", "problem": "y" * 900, "evidence_ids": "E1"}]})
    evidence = {e.id: e for e in build_evidence([OBS_BTC])}
    (issue,), _ = ground_llm_issues(output, evidence, set())
    assert issue.kind == "incomplete" and len(issue.problem) == 400 and issue.evidence_ids == ["E1"]


def test_critique_repeating_a_known_finding_is_dropped():
    known = ["unsupported_conclusion: A afirmação 'PoS é usado pelo Ethereum desde 2022' não é derivada do texto."]
    output = ReflectionOutput.model_validate({"issues": [
        {"kind": "logic", "problem": "A afirmação 'PoS é usado pelo Ethereum desde 2022' não é derivada do texto."},
        {"kind": "incomplete", "problem": "a pergunta pede as críticas ao PoS e elas não foram citadas"}]})
    issues, stats = ground_llm_issues(output, {}, set(), known=known)
    assert [i.kind for i in issues] == ["incomplete"] and stats["duplicates"] == 1


def test_missing_source_is_dropped_only_when_provider_and_time_are_already_cited():
    evidence = {e.id: e for e in build_evidence([OBS_BTC])}
    output = ReflectionOutput.model_validate({"issues": [
        {"kind": "missing_source", "problem": "fonte não confirmada", "evidence_ids": ["E1"]}]})
    cited = "BTC está em US$ 81.545,05 (CoinPaprika, 05/11/2026 00:51 UTC)."
    issues, stats = ground_llm_issues(output, evidence, set(), answer=cited)
    assert issues == [] and stats["unfounded_missing_source"] == 1
    for answer in ("BTC está em US$ 81.545,05 (CoinPaprika).", "BTC está em US$ 81.545,05 às 00:51."):
        issues, _ = ground_llm_issues(output, evidence, set(), answer=answer)
        assert [i.kind for i in issues] == ["missing_source"]


def test_verifier_warnings_do_not_trigger_revision_but_reach_the_critic():
    warning = LogicalFinding(kind="unsupported_conclusion", severity="warning", method="llm",
                             description="o preço não decorre da explicação")
    reflection_llm = critic(NO_ISSUES)
    run = run_reflexion(graph(scripted("BTC US$ 81.545,05 (CoinPaprika)."), ScriptedVerifier(
        result("verified", findings=[warning])), reflection_llm), "Preço do BTC?")
    assert run.metadata["reflexion"]["revisions"] == 0
    assert "[aviso] unsupported_conclusion: o preço não decorre da explicação" in reflection_llm.seen[0][1].content


def test_feedback_distinguishes_contradicted_from_unsupported():
    from app.graph.reflexion import ReflectionIssue

    evidence = {e.id: e for e in build_evidence([OBS_BTC])}
    text = reflection_feedback([
        ReflectionIssue(kind="contradicted", origin="verifier", problem="preço", evidence_ids=["E1"], fix="corrija"),
        ReflectionIssue(kind="unsupported", origin="verifier", problem="halving", fix="remova"),
    ], evidence, 1)
    assert "1. [contradito] preço" in text and "2. [não sustentado] halving" in text
    assert "não invente preços, registros históricos nem trechos de documentos" in text


def test_invalid_reflection_falls_back_to_verifier_findings():
    llm = scripted("BTC está em US$ 90.000.", "BTC está em US$ 81.545,05 (CoinPaprika).")
    verifier = ScriptedVerifier(result("contradicted", claims=[claim("BTC está em US$ 90.000", "contradiction")]),
                                result("verified"))
    run = run_reflexion(graph(llm, verifier, critic("isto não é json")), "Preço do BTC?")
    meta = run.metadata["reflexion"]
    assert meta["llm_errors"] and meta["llm_errors"][0].startswith("reflexão inválida")
    assert meta["selected"] == "revision_1" and meta["issues_by_origin"]["verifier"] == 1


def test_unavailable_reflection_without_findings_delivers_initial_answer():
    llm = scripted("BTC está em US$ 81.545,05 (CoinPaprika).")
    run = run_reflexion(graph(llm, ScriptedVerifier(result("verified")), critic(error="Ollama caiu")), "Preço do BTC?")
    meta = run.metadata["reflexion"]
    assert meta["llm_errors"] == ["reflexão indisponível: RuntimeError: Ollama caiu"] and meta["revisions"] == 0
    assert run.answer == "BTC está em US$ 81.545,05 (CoinPaprika)."


# --------------------------------------------------------------------------- limites


def test_one_reflection_by_default_then_cautious_answer():
    llm = scripted("BTC está em US$ 90.000.", "BTC está em US$ 95.000.")
    found = [claim("BTC está em US$ 90.000", "contradiction")]
    verifier = ScriptedVerifier(result("contradicted", claims=found), result("contradicted", claims=found))
    run = run_reflexion(graph(llm, verifier, critic(NO_ISSUES, NO_ISSUES)), "Preço do BTC?")
    assert len(verifier.calls) == 2 and nodes_called(run).count("reflect") == 1
    assert "Aviso: a verificação automática não confirmou toda a resposta." in run.answer
    assert run.status == "partial"


def test_max_reflections_two_allows_a_second_cycle_only_while_not_verified():
    llm = scripted("v1", "v2", "v3")
    bad = result("contradicted", findings=[LogicalFinding(kind="calculation", severity="error", method="rule",
                                                          description="conta errada")])
    verifier = ScriptedVerifier(bad, bad, result("verified"))
    run = run_reflexion(graph(llm, verifier, critic(NO_ISSUES, NO_ISSUES), max_reflections=2), "Preço do BTC?",
                        config=reflexion_config(6, max_reflections=2))
    assert nodes_called(run).count("reflect") == 2 and len(verifier.calls) == 3
    assert run.answer == "v3" and run.metadata["reflexion"]["selected"] == "revision_2"


def test_zero_reflections_is_generate_and_evaluate_only():
    run = run_reflexion(graph(scripted("ok"), ScriptedVerifier(result("contradicted")), critic(), max_reflections=0),
                        "Preço do BTC?", config=reflexion_config(6, max_reflections=0))
    assert nodes_called(run) == ["generate_initial_answer"] and run.metadata["reflexion"]["reflections"] == 0


def test_negative_limit_is_rejected():
    with pytest.raises(ValueError):
        graph(scripted("ok"), ScriptedVerifier(), critic(), max_reflections=-1)


def test_step_limit_covers_full_tool_loops_in_both_passes():
    def loops(prefix: str, n: int) -> list:
        return [calls_msg(("get_market_data", {"asset": "BTC"})) for _ in range(n)] + [f"{prefix} BTC US$ 81.545,05."]

    llm = scripted(*loops("inicial", 3), *loops("revisada", 3))
    found = [claim("x", "neutral")]
    verifier = ScriptedVerifier(result("partially_verified", claims=found), result("verified"))
    run = run_reflexion(graph(llm, verifier, critic(NO_ISSUES)), "Preço do BTC?", config=reflexion_config(3))
    assert run.answer.startswith("revisada")

    # além do limite (com folga: sem prefetch sobra 1 passo) → GraphRecursionError
    llm = scripted(*loops("inicial", 3), *loops("revisada", 5))
    verifier = ScriptedVerifier(result("partially_verified", claims=found), result("verified"))
    with pytest.raises(GraphRecursionError):
        run_reflexion(graph(llm, verifier, critic(NO_ISSUES)), "Preço do BTC?", config=reflexion_config(3))


# --------------------------------------------------------------------------- threads


def test_reflexion_thread_is_separate_and_turn_fields_reset(tmp_path):
    saver = open_checkpointer(tmp_path / "cp.sqlite3")
    try:
        llm = scripted("BTC está em US$ 90.000.", "BTC está em US$ 81.545,05.", "ETH está em US$ 2.426,11.")
        verifier = ScriptedVerifier(result("contradicted", claims=[claim("BTC está em US$ 90.000", "contradiction")]),
                                    result("verified"), result("verified"))
        g = graph(llm, verifier, critic(NO_ISSUES, NO_ISSUES), checkpointer=saver)
        config = reflexion_config(6, thread_id_for("s1", "reflexion"))
        assert config["configurable"]["thread_id"] == "s1:reflexion" and config["metadata"]["architecture"] == "reflexion"
        first = run_reflexion(g, "Preço do BTC?", config=config, session_id="s1")
        second = run_reflexion(g, "E o ETH?", config=config, session_id="s1")

        assert first.metadata["reflexion"]["revisions"] == 1
        state = g.get_state(config).values
        assert len(state["reflections"]) == 1 and len(state["candidates"]) == 1  # zerados no 2º turno
        assert second.metadata["reflexion"]["revisions"] == 0 and second.original_answer is None
        # o 2º turno vê a resposta entregue do 1º, não o rascunho nem a reflexão
        ai = [m.content for m in second.messages if isinstance(m, AIMessage)]
        assert "BTC está em US$ 81.545,05." in ai and "BTC está em US$ 90.000." in ai  # checkpoint guarda tudo
        react = build_react_graph(scripted("ok"), tools(), checkpointer=saver)
        run_react(react, "Oi", config=graph_config(6, thread_id_for("s1")))
        assert len(g.get_state(config).values["messages"]) == len(state["messages"])  # threads isoladas
    finally:
        close_checkpointer(saver)
