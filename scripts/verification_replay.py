"""Reaplica a checagem numérica sobre as entradas gravadas nos traces, com a seleção de evidência antiga e a atual (Etapa 24).

    git show 0ac38b9:app/verification/evidence.py > data/evidence_before.py
    python scripts/verification_replay.py --baseline data/evidence_before.py --name etapa-24-replay \
        --traffic etapa-24-traffic etapa-24-traffic-after

O tráfego ao vivo não isola o efeito de uma correção, porque o modelo responde diferente a cada execução. Aqui pergunta,
resposta e observações são as mesmas nos dois lados, e só o código muda. Não chama o modelo: cobre as afirmações numéricas,
que são as decididas por ``numeric_check``.
"""

import argparse
import importlib.util
import json
import os
from pathlib import Path

from langsmith import Client

from app.verification import evidence as current
from app.verification.claims import extract_claims
from app.verification.nli import numeric_check


def load_module(path: str):
    spec = importlib.util.spec_from_file_location("evidence_baseline", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def label(module, claim, observations) -> str | None:
    result = numeric_check(claim, module.select_evidence(claim, module.build_evidence(observations)))
    return result.label if result else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", required=True, help="cópia do evidence.py anterior à correção")
    parser.add_argument("--traffic", nargs="+", required=True, help="arquivos .jsonl do tráfego, sem extensão")
    parser.add_argument("--dir", default="docs/evidence/langgraph")
    parser.add_argument("--name", default="etapa-24-replay")
    args = parser.parse_args()
    baseline, client, project = load_module(args.baseline), Client(), os.environ["LANGSMITH_PROJECT"]

    checks, numeric, changed = 0, 0, []
    for name in args.traffic:
        for line in (Path(args.dir) / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
            turn = json.loads(line)
            trace = turn["execution_id"].removeprefix("exec-")
            for run in client.list_runs(project_name=project, trace_id=trace, filter='eq(name, "verification.verify")'):
                checks += 1
                for claim in extract_claims(run.inputs["answer"]):
                    before, after = (label(m, claim, run.inputs["observations"]) for m in (baseline, current))
                    numeric += before is not None
                    if before != after:
                        changed.append({"traffic": name, "execution_id": turn["execution_id"], "question": turn["question"],
                                        "claim": claim.text, "before": before, "after": after})
    result = {"verifications": checks, "numeric_claims": numeric, "changed": changed}
    path = Path(args.dir) / f"{args.name}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
