"""Monitoramento do sistema multiagente a partir dos traces do LangSmith (Etapa 24, Stage 4).

    python scripts/langsmith_monitor.py --environment production --hours 24 --name etapa-24-monitor-summary

Lê os traces do período, junta o turno e a retomada da revisão humana (mesmo ``execution_id``) e resume:
- status, rota, escalonamentos e feedback ``human_review``;
- latência p50/p95 do turno, de cada agente, do modelo e de cada ferramenta;
- erros por span. As ferramentas devolvem a falha como observação (``ok=false``) e o span termina com sucesso, então o
  erro é lido da saída do span, não só do status dele;
- turnos que pedem investigação, com os sinais de cada um e o link do trace.

``--trace <execution_id> --name <arquivo>`` exporta a árvore de um turno em ``.txt``, com o resultado de cada ferramenta
e o rótulo que a verificação deu a cada afirmação.
"""

import argparse
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from langsmith import Client

ROOT = "multi_agent_supervisor"
AGENT_SPANS = {"single_agent", "research", "research_agent.a2a_task", "verification", "human_review"}
REFUSED = {"refused", "invalid_request"}


def percentile(values: list[float], q: float) -> float | None:
    """Percentil pelo posto mais próximo."""
    if not values:
        return None
    return round(sorted(values)[max(0, math.ceil(q * len(values)) - 1)], 2)


def latency(run) -> float | None:
    return (run.end_time - run.start_time).total_seconds() if run.end_time and run.start_time else None


def metadata(run) -> dict:
    return (run.extra or {}).get("metadata") or {}


def observation(run) -> dict | None:
    """Observação JSON devolvida por uma ferramenta, ou None se a saída não tiver esse formato."""
    output = (run.outputs or {}).get("output")
    content = output.get("content", (output.get("kwargs") or {}).get("content")) if isinstance(output, dict) else output
    try:
        data = json.loads(content) if isinstance(content, str) else content
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def span_error(run) -> str | None:
    """Erro do span. ``GraphInterrupt`` é a pausa da revisão humana, não uma falha."""
    return None if not run.error or run.error.startswith("GraphInterrupt") else run.error.splitlines()[0][:200]


def outermost(spans: list) -> list:
    """Sem os spans repetidos: nó e subgrafo (ou ferramenta e função) com o mesmo nome, um dentro do outro."""
    names = {s.id: s.name for s in spans}
    return [s for s in spans if names.get(s.parent_run_id) != s.name]


def tool_error(run) -> str | None:
    if run.error:
        return run.error.splitlines()[0][:200]
    obs = observation(run)
    if obs is None or obs.get("ok", True):
        return None
    error = obs.get("error") or {}
    return f"{error.get('kind') or error.get('type')}: {error.get('message')}"[:200] if isinstance(error, dict) else str(error)[:200]


def execution_of(root) -> str:
    return (root.outputs or {}).get("execution_id") or metadata(root).get("execution_id") or f"exec-{root.id}"


def question_of(root) -> str | None:
    inputs = root.inputs or {}
    if inputs.get("user_query"):
        return inputs["user_query"]
    human = [m for m in inputs.get("messages") or [] if isinstance(m, dict) and m.get("content")]
    return human[-1]["content"] if human else None


def summarize_turn(execution_id: str, roots: list, spans: list, feedback: list) -> dict:
    """Um turno: raízes em ordem de início (pergunta e, se houve, a retomada) e todos os spans delas."""
    roots = sorted(roots, key=lambda r: r.start_time)
    state = roots[-1].outputs or {}
    spans = outermost(spans)
    meta = state.get("execution_metadata") or {}
    tools = [{"tool": s.name, "error": tool_error(s), "latency_s": latency(s)} for s in spans if s.run_type == "tool"]
    verification = (state.get("verification") or (state.get("single_agent") or {}).get("verification") or {}).get("status")
    turn = {
        "execution_id": execution_id, "at": roots[0].start_time.isoformat(),
        "question": (question_of(roots[0]) or "")[:200], "route": meta.get("route"), "status": meta.get("status"),
        "verification": verification, "escalation": meta.get("escalation") or [],
        "paused": len(roots) > 1 or meta.get("status") is None,
        # Soma dos runs: o tempo parado à espera do revisor não é latência do sistema.
        "latency_s": round(sum(latency(r) or 0 for r in roots), 2),
        "tools": [{k: v for k, v in t.items() if k != "latency_s"} for t in tools],
        "span_errors": [f"{s.name}: {error}" for s in spans if (error := span_error(s))],
        "human_review": [f.value for f in feedback], "answer_chars": len(state.get("final_response") or ""),
    }
    turn["signals"] = signals(turn)
    return turn


def signals(turn: dict) -> list[str]:
    """Motivos para abrir o trace. Recusa de escopo é comportamento esperado."""
    if turn["status"] in REFUSED:
        return []
    found = ["span_error"] if turn["span_errors"] else []
    found += [f"tool_error:{t['tool']}" for t in turn["tools"] if t["error"]]
    found += [f"status:{turn['status']}"] if turn["status"] not in {"complete", None} else []
    found += [f"verification:{turn['verification']}"] if turn["verification"] not in {"verified", None} else []
    found += ["no_tool_called"] if not turn["tools"] else []
    found += ["escalated"] if turn["escalation"] or turn["paused"] else []
    found += ["rejected_by_human"] if "reject" in turn["human_review"] else []
    return list(dict.fromkeys(found))


def summarize(turns: list[dict], spans: list) -> dict:
    times = defaultdict(list)
    for span in outermost(spans):
        key = (f"tool:{span.name}" if span.run_type == "tool" else "llm" if span.run_type == "llm"
               else f"agent:{span.name}" if span.name in AGENT_SPANS else None)
        if key and latency(span) is not None:
            times[key].append(latency(span))
    answered = [t for t in turns if t["status"] not in REFUSED]
    errors = Counter(f"{t['tool']}: {t['error']}" for turn in turns for t in turn["tools"] if t["error"])
    return {
        "turns": len(turns), "answered": len(answered),
        "status": dict(Counter(str(t["status"]) for t in turns)), "route": dict(Counter(str(t["route"]) for t in turns)),
        "verification": dict(Counter(str(t["verification"]) for t in answered)),
        "review_rate": round(sum(t["paused"] for t in answered) / len(answered), 3) if answered else None,
        "human_review": dict(Counter(v for t in turns for v in t["human_review"])),
        "turn_latency_s": {"p50": percentile([t["latency_s"] for t in answered], 0.5),
                           "p95": percentile([t["latency_s"] for t in answered], 0.95)},
        "span_latency_s": {k: {"n": len(v), "p50": percentile(v, 0.5), "p95": percentile(v, 0.95)}
                           for k, v in sorted(times.items())},
        "tool_errors": dict(errors.most_common()), "span_errors": dict(Counter(e for t in turns for e in t["span_errors"])),
        "signals": dict(Counter(s for t in turns for s in t["signals"]).most_common()),
    }


def span_detail(run) -> str:
    """O que interessa no diagnóstico: resultado da ferramenta, chamadas do modelo, rótulos da verificação."""
    if error := span_error(run) or (run.run_type == "tool" and tool_error(run)):
        return f"ERRO {error}"
    outputs = run.outputs or {}
    if run.run_type == "tool":
        data = (observation(run) or {}).get("data")
        return json.dumps(data, ensure_ascii=False)[:160] if data is not None else ""
    if run.name == "agent":
        message = (outputs.get("messages") or [{}])[-1]
        calls = [f"{c['name']}({json.dumps(c['args'], ensure_ascii=False)})" for c in message.get("tool_calls") or []]
        return "chama " + ", ".join(calls) if calls else f"responde {str(message.get('content'))[:200]!r}"
    if result := outputs.get("verification_result"):
        claims = [f"{c['label']} via {c['method']} com {','.join(c['evidence_ids'])} ({c['rationale']})"
                  for c in result.get("claims") or []]
        return f"status={result['status']}; " + " | ".join(claims)
    if run.name == "finalize" and outputs.get("execution_metadata"):
        return f"status={outputs['execution_metadata'].get('status')}"
    return ""


def trace_tree(spans: list) -> str:
    """Árvore do trace, sem os spans internos de roteamento e os repetidos."""
    shown = [s for s in outermost(spans) if not s.name.startswith(("route_", "tools_condition", "Chat", "Json"))]
    lines = []
    for span in sorted(shown, key=lambda s: s.dotted_order):
        seconds = f"{latency(span):.2f}s" if latency(span) is not None else "?"
        lines.append(f"{'  ' * span.dotted_order.count('.')}{span.name} [{span.run_type}] {seconds} "
                     f"{span_detail(span)}".rstrip())
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", default=os.environ.get("LANGSMITH_PROJECT", "default"))
    parser.add_argument("--environment", default="production")
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--since", type=datetime.fromisoformat, default=None, help="ISO 8601 com fuso; vence --hours")
    parser.add_argument("--out", default="docs/evidence/langgraph")
    parser.add_argument("--name", default="etapa-24-monitor-summary")
    parser.add_argument("--trace", default=None, help="execution_id: exporta só a árvore desse turno")
    args = parser.parse_args()
    since = args.since or datetime.now(UTC) - timedelta(hours=args.hours)

    client = Client()
    if args.trace:
        spans = list(client.list_runs(project_name=args.project, trace_id=args.trace.removeprefix("exec-")))
        if not spans:
            sys.exit(f"trace não encontrado: {args.trace}")
        root = next(s for s in spans if s.parent_run_id is None)
        path = Path(args.out) / f"{args.name}.txt"
        path.write_text(f"pergunta: {question_of(root)}\n{args.trace}\n"
                        f"{client.get_run_url(run=root, project_name=args.project)}\n\n{trace_tree(spans)}", encoding="utf-8")
        print(path.read_text(encoding="utf-8"))
        return 0
    roots = [r for r in client.list_runs(project_name=args.project, is_root=True, start_time=since,
                                         filter=f'eq(name, "{ROOT}")')
             if metadata(r).get("environment") == args.environment]
    if not roots:
        sys.exit(f"nenhum trace de {ROOT} com environment={args.environment} desde {since.isoformat()}")
    by_execution = defaultdict(list)
    for root in roots:
        by_execution[execution_of(root)].append(root)
    feedback = defaultdict(list)
    for item in client.list_feedback(run_ids=[r.id for r in roots], feedback_key=["human_review"]):
        feedback[item.run_id].append(item)

    turns, spans = [], []
    for execution_id, group in by_execution.items():
        traces = {r.trace_id for r in group}
        own = [s for t in traces for s in client.list_runs(project_name=args.project, trace_id=t)]
        turn = summarize_turn(execution_id, group, own, [f for r in group for f in feedback[r.id]])
        turn["url"] = client.get_run_url(run=min(group, key=lambda r: r.start_time), project_name=args.project)
        turns.append(turn)
        spans += own
    turns.sort(key=lambda t: t["at"])
    result = {"project": args.project, "environment": args.environment, "since": since.isoformat(),
              "generated_at": datetime.now(UTC).isoformat(), "summary": summarize(turns, spans), "turns": turns}
    path = Path(args.out) / f"{args.name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=1))
    for turn in turns:
        if turn["signals"]:
            print(f"- {turn['question'][:80]!r}: {', '.join(turn['signals'])}")
    print(f"→ {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
