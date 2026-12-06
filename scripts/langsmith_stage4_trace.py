"""Etapa 22 (Stage 4): turno real pela API com tracing e exportação do trace do LangSmith como evidência.

    python scripts/langsmith_stage4_trace.py --api http://app:8000 --reviewer-token <token> [--question ...]
    python scripts/langsmith_stage4_trace.py --execution-id exec-<uuid>     # só exporta um turno já executado

1. cria uma conversa e roda a pergunta no supervisor (``/multi-agent/threads/{id}/runs/stream``);
2. se houver revisão humana, aprova com o token de revisor (vira feedback ``human_review``);
3. espera o LangSmith ingerir e exporta TODOS os runs dos traces do turno (metadado ``execution_id``):
   árvore de spans com processo de origem (``runtime``/``agent``), latência e status — sem entradas nem saídas;
4. confere: run raiz com ``run_id`` = UUID do ``execution_id``; ``research_agent.a2a_task`` (outro processo) no
   MESMO trace, filho de ``a2a.delegate_research``; feedback ``human_review`` no run raiz.

Saída: ``docs/evidence/langgraph/etapa-22-trace-<rótulo>.{txt,json}``.
"""

import argparse
import json
import sys
import time
from pathlib import Path

from langsmith import Client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage3_demo import request, stream  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "evidence" / "langgraph"
QUESTION = "Explique o que é Proof of Stake e qual é o preço atual do ETH."


def run_turn(api: str, token: str | None, question: str) -> str:
    status, body = request("POST", f"{api}/conversations", {"title": None})
    assert status == 201, (status, body)
    sid = body["session_id"]
    status, events = stream(f"{api}/multi-agent/threads/{sid}/runs/stream", {"question": question})
    assert status == 200 and isinstance(events, list), (status, events)
    execution_id = events[0]["execution_id"]
    print(f"turno {execution_id}: {[e['type'] for e in events]}")
    review = next((e for e in events if e["type"] == "human_review_required"), None)
    if review and token:
        status, decided = stream(f"{api}/multi-agent/threads/{sid}/review",
                                 {"review_id": review["data"]["review_id"], "action": "approve",
                                  "comment": "evidência etapa 22"}, {"X-Reviewer-Token": token})
        print(f"revisão aprovada: {status} {[e['type'] for e in decided] if isinstance(decided, list) else decided}")
    return execution_id


def collect(client: Client, project: str, execution_id: str, wait_s: float) -> list:
    flt = f'and(eq(metadata_key, "execution_id"), eq(metadata_value, "{execution_id}"))'
    deadline, runs = time.monotonic() + wait_s, []
    while time.monotonic() < deadline:
        tagged = list(client.list_runs(project_name=project, filter=flt, limit=100))
        trace_ids = {r.trace_id for r in tagged}
        runs = [r for t in trace_ids for r in client.list_runs(project_name=project, trace_id=t)]
        names = {r.name for r in runs}
        if {"multi_agent_supervisor", "research_agent.a2a_task"} <= names and all(r.end_time for r in runs):
            break
        time.sleep(5)
    return runs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://app:8000")
    parser.add_argument("--reviewer-token", default=None)
    parser.add_argument("--question", default=QUESTION)
    parser.add_argument("--execution-id", default=None)
    parser.add_argument("--label", default="a2a-hitl")
    parser.add_argument("--project", default=None)
    parser.add_argument("--wait", type=float, default=180)
    args = parser.parse_args()

    execution_id = args.execution_id or run_turn(args.api, args.reviewer_token, args.question)
    client = Client()
    import os

    project = args.project or os.environ.get("LANGSMITH_PROJECT", "default")
    runs = collect(client, project, execution_id, args.wait)
    if not runs:
        sys.exit(f"nenhum run com execution_id={execution_id} em {project}")
    by_id = {r.id: r for r in runs}

    def depth(run) -> int:
        d = 0
        while run.parent_run_id and run.parent_run_id in by_id:
            run, d = by_id[run.parent_run_id], d + 1
        return d

    runs.sort(key=lambda r: (str(r.trace_id), r.dotted_order or ""))
    rows = []
    for r in runs:
        meta = (r.extra or {}).get("metadata", {})
        latency = (r.end_time - r.start_time).total_seconds() if r.end_time and r.start_time else None
        rows.append({"trace_id": str(r.trace_id), "run_id": str(r.id), "depth": depth(r), "name": r.name,
                     "run_type": r.run_type, "status": r.status, "latency_s": latency,
                     "runtime": meta.get("runtime"), "agent": meta.get("agent"),
                     "langgraph_node": meta.get("langgraph_node"), "environment": meta.get("environment"),
                     "tags": [t for t in (r.tags or []) if not t.startswith("graph:step")]})

    names = {r.name: r for r in runs}
    roots = [r for r in runs if r.name == "multi_agent_supervisor" and r.parent_run_id is None]
    # raiz do turno = run_id igual ao UUID do execution_id; as retomadas da revisão abrem traces próprios
    root = next((r for r in roots if str(r.id) == execution_id.removeprefix("exec-")), roots[0] if roots else None)
    remote, delegate = names.get("research_agent.a2a_task"), names.get("a2a.delegate_research")
    feedback = list(client.list_feedback(run_ids=[root.id])) if root else []
    checks = {
        "root_run_id_matches_execution_id": bool(root) and str(root.id) == execution_id.removeprefix("exec-"),
        "remote_research_in_same_trace": bool(remote and root) and remote.trace_id == root.trace_id,
        "remote_research_child_of_delegation": bool(remote and delegate) and remote.parent_run_id == delegate.id,
        "root_has_stage4_metadata": bool(root) and {"environment", "model", "hitl_mode", "research_transport"}
        <= set((root.extra or {}).get("metadata", {})),
        "human_review_feedback": [{"key": f.key, "score": f.score, "value": f.value} for f in feedback],
    }
    out = {"execution_id": execution_id, "project": project, "traces": sorted({x["trace_id"] for x in rows}),
           "root_url": client.get_run_url(run=root, project_name=project) if root else None,
           "checks": checks, "runs": rows}
    stem = OUT_DIR / f"etapa-22-trace-{args.label}"
    stem.with_suffix(".json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    lines = [f"execution_id {execution_id} ({project}) — {len(rows)} runs em {len(out['traces'])} trace(s)",
             f"raiz: {out['root_url']}", f"verificações: {json.dumps(checks, ensure_ascii=False)}", ""]
    trace = None
    for x in rows:
        if x["trace_id"] != trace:
            trace = x["trace_id"]
            lines.append(f"trace {trace}")
        extra = " ".join(f"{k}={x[k]}" for k in ("runtime", "agent") if x[k])
        latency = "" if x["latency_s"] is None else f"{x['latency_s']:.2f}s"
        lines.append(f"{'  ' * (x['depth'] + 1)}{x['name']} [{x['run_type']}] {latency} {x['status']} {extra}".rstrip())
    stem.with_suffix(".txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:3]))
    print(f"... {len(rows)} spans → {stem}.txt/.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
