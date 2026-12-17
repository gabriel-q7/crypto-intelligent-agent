"""Etapa 24: resumo de monitoramento a partir dos traces (scripts/langsmith_monitor.py), sem rede."""

import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.config import PROJECT_ROOT

sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
import langsmith_monitor as monitor  # noqa: E402

T0 = datetime(2026, 12, 16, 23, 0, tzinfo=UTC)


def run(name, run_type="chain", start=0, seconds=1, outputs=None, error=None, inputs=None, meta=None, parent=None):
    return SimpleNamespace(id=uuid.uuid4(), name=name, run_type=run_type, start_time=T0 + timedelta(seconds=start),
                           end_time=T0 + timedelta(seconds=start + seconds), outputs=outputs, inputs=inputs,
                           error=error, parent_run_id=parent, extra={"metadata": meta or {}})


def tool(name, observation):
    return run(name, "tool", outputs={"output": {"type": "tool", "content": json.dumps(observation)}})


def state(status="complete", verification="verified", **extra):
    return {"execution_id": "exec-1", "final_response": "US$ 1", "verification": {"status": verification},
            "execution_metadata": {"status": status, "route": "delegate", **extra}}


def test_tool_failure_is_read_from_the_output_of_a_successful_span():
    failed = tool("get_market_data", {"ok": False, "error": {"kind": "asset_not_found", "message": "ZYX"}})
    assert failed.error is None and monitor.tool_error(failed) == "asset_not_found: ZYX"
    assert monitor.tool_error(tool("get_market_data", {"ok": True})) is None


def test_turn_joins_question_and_review_and_ignores_the_wait():
    question = run(monitor.ROOT, seconds=30, inputs={"messages": [{"role": "user", "content": "Preço?"}]},
                   outputs={"execution_id": "exec-1"})
    resumed = run(monitor.ROOT, start=3600, seconds=2, outputs=state(escalation=["risco"]))
    turn = monitor.summarize_turn("exec-1", [resumed, question], [tool("get_market_data", {"ok": True})],
                                  [SimpleNamespace(value="approve")])
    assert turn["question"] == "Preço?" and turn["paused"] and turn["latency_s"] == 32
    assert turn["status"] == "complete" and turn["signals"] == ["escalated"]


def test_healthy_and_refused_turns_have_no_signals():
    ok = monitor.summarize_turn("exec-1", [run(monitor.ROOT, outputs=state())], [tool("x", {"ok": True})], [])
    refused = monitor.summarize_turn("exec-2", [run(monitor.ROOT, outputs={
        "execution_metadata": {"status": "refused"}})], [], [])
    assert ok["signals"] == [] and refused["signals"] == []


def test_problem_turn_lists_every_signal():
    spans = [tool("get_market_data", {"ok": False, "error": {"kind": "timeout", "message": "x"}}),
             run("research", error="ValueError: boom\ntraceback")]
    turn = monitor.summarize_turn("exec-1", [run(monitor.ROOT, outputs=state("partial", "unsupported"))], spans, [])
    assert turn["signals"] == ["span_error", "tool_error:get_market_data", "status:partial", "verification:unsupported"]
    assert turn["span_errors"] == ["research: ValueError: boom"]


def test_summary_counts_answered_turns_and_percentiles():
    turns = [monitor.summarize_turn(f"exec-{i}", [run(monitor.ROOT, seconds=s, outputs=state())],
                                    [tool("x", {"ok": True})], []) for i, s in enumerate((10, 20, 30, 40))]
    turns.append(monitor.summarize_turn("exec-9", [run(monitor.ROOT, seconds=0, outputs={
        "execution_metadata": {"status": "refused"}})], [], []))
    summary = monitor.summarize(turns, [run("model", "llm", seconds=4)])
    assert (summary["turns"], summary["answered"], summary["review_rate"]) == (5, 4, 0.0)
    assert summary["turn_latency_s"] == {"p50": 20, "p95": 40} and summary["span_latency_s"]["llm"]["n"] == 1


def test_review_pause_is_not_an_error_and_nested_spans_count_once():
    node = run("single_agent")
    inner = run("single_agent", parent=node.id)
    pause = run("human_review", error="GraphInterrupt((Interrupt(value={}),))")
    turn = monitor.summarize_turn("exec-1", [run(monitor.ROOT, outputs=state())],
                                  [tool("x", {"ok": True}), node, inner, pause], [])
    assert turn["signals"] == [] and turn["span_errors"] == []
    assert monitor.summarize([turn], [node, inner])["span_latency_s"]["agent:single_agent"]["n"] == 1
