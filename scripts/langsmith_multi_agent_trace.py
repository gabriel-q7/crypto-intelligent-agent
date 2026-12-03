"""Exporta do LangSmith a árvore de um trace do supervisor multiagente (Stage 2) como evidência.

Procura o trace raiz ``multi_agent_supervisor`` mais recente com ``metadata.case`` e ``metadata.config`` pedidos e
grava a árvore de spans (nome, tipo, profundidade, latência, tags, metadados de agente/tentativa) — sem entradas nem
saídas — em ``docs/evidence/langgraph/etapa-12-langsmith-<case>-<config>.{txt,json}``.

Uso (no container, que já tem o ``.env`` e o SDK ``langsmith``):
    docker compose run --rm --no-deps -v ./scripts:/app/scripts -v ./docs:/app/docs \\
        app python scripts/langsmith_multi_agent_trace.py injected-wrong-price C
"""

import json
import os
import sys
from pathlib import Path

from langsmith import Client

OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "evidence" / "langgraph"


def main(case: str, config: str) -> None:
    client = Client()
    project = os.environ.get("LANGSMITH_PROJECT", "default")
    roots = client.list_runs(project_name=project, is_root=True, limit=50,
                             filter='eq(name, "multi_agent_supervisor")')
    root = next((r for r in roots if (r.extra or {}).get("metadata", {}).get("case") == case
                 and (r.extra or {}).get("metadata", {}).get("config") == config), None)
    if root is None:
        sys.exit(f"nenhum trace multi_agent_supervisor com case={case} config={config} em {project}")
    runs = list(client.list_runs(project_name=project, trace_id=root.trace_id))
    by_id = {r.id: r for r in runs}

    def depth(run) -> int:
        d = 0
        while run.parent_run_id and run.parent_run_id in by_id:
            run, d = by_id[run.parent_run_id], d + 1
        return d

    runs.sort(key=lambda r: (r.dotted_order or ""))
    rows = []
    for r in runs:
        meta = (r.extra or {}).get("metadata", {})
        latency = (r.end_time - r.start_time).total_seconds() if r.end_time and r.start_time else None
        rows.append({"depth": depth(r), "name": r.name, "run_type": r.run_type, "latency_s": latency,
                     "status": r.status, "tags": [t for t in (r.tags or []) if not t.startswith("graph:step")],
                     "agent": meta.get("agent"), "attempt": meta.get("attempt"),
                     "langgraph_node": meta.get("langgraph_node"), "total_tokens": r.total_tokens})
    stem = OUT_DIR / f"etapa-12-langsmith-{case}-{config}"
    stem.with_suffix(".json").write_text(json.dumps({"trace_id": str(root.trace_id), "project": project,
                                                     "root_start": root.start_time.isoformat(), "runs": rows},
                                                    ensure_ascii=False, indent=1, default=str))
    lines = [f"trace {root.trace_id} ({project}) — {root.start_time.isoformat()}"]
    lines += [f"{'  ' * x['depth']}{x['name']} [{x['run_type']}] "
              f"{'' if x['latency_s'] is None else f'{x['latency_s']:.2f}s'}"
              f"{f' agent={x['agent']}' if x['agent'] else ''}{f' attempt={x['attempt']}' if x['attempt'] else ''}"
              for x in rows]
    stem.with_suffix(".txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:80]))
    print(f"... {len(rows)} spans → {stem}.txt/.json")


if __name__ == "__main__":
    main(*(sys.argv[1:3] if len(sys.argv) >= 3 else ("injected-wrong-price", "C")))
