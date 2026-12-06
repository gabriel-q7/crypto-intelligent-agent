"""Avaliação do sistema multiagente (projeto 2, Stage 4, Etapa 23): dataset → supervisor real → avaliadores em três
granularidades (resposta final, passo, trajetória).

Uso (no container da aplicação, com Ollama, Research Agent A2A e banco acessíveis):
    python -m app.evaluation.multi_agent_runner --upload                       # dataset no LangSmith (idempotente)
    python -m app.evaluation.multi_agent_runner --run --prefix stage4-on-risk  # experimento no LangSmith
    python -m app.evaluation.multi_agent_runner --local --prefix teste         # mesmo fluxo sem LangSmith
    ... --config no-verification     # comparação: delegação sem verificação nem revisão humana (config B, Stage 2)
    ... --ids simple-api-01 scope-01 # só alguns exemplos
    ... --no-judge                   # sem LLM-juiz

Dataset: ``evaluation/multi_agent_dataset.json``. Resultados: ``docs/evidence/langgraph/etapa-23-eval-<prefixo>.json``
(com o link do experimento quando houver).
"""

import argparse
import json
import logging
from datetime import UTC, datetime

from app.config import PROJECT_ROOT
from app.evaluation import runner
from app.evaluation.multi_agent_evaluators import GRANULARITY, multi_agent_evaluators
from app.evaluation.multi_agent_target import MultiAgentTarget

DATASET_FILE = PROJECT_ROOT / "evaluation" / "multi_agent_dataset.json"
RESULTS_DIR = PROJECT_ROOT / "docs" / "evidence" / "langgraph"
CONFIGS = {"on-risk": {"verify": True}, "no-verification": {"verify": False}}


def main() -> None:
    parser = argparse.ArgumentParser(description="Avaliação multiagente (Stage 4)")
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--prefix", default="stage4")
    parser.add_argument("--config", choices=sorted(CONFIGS), default="on-risk")
    parser.add_argument("--ids", nargs="*")
    parser.add_argument("--no-judge", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    data = runner.load_dataset(args.ids, DATASET_FILE)
    if args.upload and not (args.run or args.local):
        runner.upload(data)
        return

    from app.graph.multi_agent.wiring import build_runtime_parts

    parts = build_runtime_parts()
    target = MultiAgentTarget(parts, verify=CONFIGS[args.config]["verify"], label=args.config)
    evaluators = multi_agent_evaluators(None if args.no_judge else parts.json_llm)
    metadata = {"model": parts.model_name, "dataset_version": data["version"], "config": args.config,
                "research_transport": parts.governance.research_transport,
                "judge": None if args.no_judge else parts.model_name,
                "started_at": datetime.now(UTC).isoformat(timespec="seconds")}
    if args.run:
        payload = runner.run_langsmith(data, target, evaluators, args.prefix, metadata, GRANULARITY,
                                       description=f"Stage 4 multiagente — {args.config}")
    else:
        payload = runner.run_local(data, target, evaluators, args.prefix, GRANULARITY)
    payload.update({"prefix": args.prefix, "metadata": metadata, "dataset": runner.dataset_name(data)})
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / f"etapa-23-eval-{args.prefix}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    print(json.dumps(payload["summary"], ensure_ascii=False, indent=2))
    print(f"resultados: {path}" + (f"\nexperimento: {payload.get('experiment_url')}"
                                   if payload.get("experiment_url") else ""))


if __name__ == "__main__":
    main()
