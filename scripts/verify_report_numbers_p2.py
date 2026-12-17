#!/usr/bin/env python3
"""Confere os números dos capítulos do relatório do projeto 2 contra as evidências versionadas.

Mesma ideia de ``verify_report_numbers.py`` (projeto 1): o valor é lido da evidência bruta, as grandezas derivadas são
recalculadas e o resultado, formatado como no texto, precisa aparecer no capítulo. Só biblioteca padrão.

    python3 scripts/verify_report_numbers_p2.py
"""

import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHAPTERS = ROOT / "Report" / "projeto-2-langgraph" / "relatorio-final"
EVIDENCE = ROOT / "docs" / "evidence" / "langgraph"
FUNDACAO, MULTIAGENTE = CHAPTERS / "04-fundacao.md", CHAPTERS / "05-multiagente.md"
PRODUCAO, CONCLUSAO = CHAPTERS / "07-producao.md", CHAPTERS / "09-conclusao.md"

failures: list[str] = []
checked = 0


def br(value: float, decimals: int) -> str:
    return f"{value:.{decimals}f}".replace(".", ",")


def check(condition: bool, message: str) -> None:
    global checked
    checked += 1
    if not condition:
        failures.append(message)


def expect(path: Path, needle: str, what: str) -> None:
    check(needle in path.read_text(encoding="utf-8"), f"{path.relative_to(ROOT)}: esperado '{needle}' ({what})")


def rows(name: str) -> list[dict]:
    return [json.loads(line) for line in (EVIDENCE / name).read_text(encoding="utf-8").splitlines() if line.strip()]


def load(name: str) -> dict:
    return json.loads((EVIDENCE / name).read_text(encoding="utf-8"))


def verify_foundation() -> None:
    turns = rows("etapa-04-memory-live.jsonl")
    expect(FUNDACAO, f"conversa real de {len(turns)} turnos", "turnos da conversa longa")
    tokens = max(t["first_call_input_tokens"] for t in turns)
    expect(FUNDACAO, f"{tokens:,}".replace(",", ".") + " tokens", "maior entrada da conversa longa")
    first = rows("etapa-05-reflexion-live-v1.jsonl")
    expect(FUNDACAO, f"**{len(first)} de {len(first)}** respostas", "respostas revisadas na 1ª execução da Reflexion")


def verify_stage2() -> None:
    data = rows("etapa-12-multi-agent-eval.jsonl")
    natural = {c: [r for r in data if r["config"] == c and "injected" not in r["case"]] for c in "ABC"}
    cells = {
        "Respostas aprovadas pelo juiz": [f"{sum(r['judge']['status'] == 'verified' for r in v)}/{len(v)}" for v in natural.values()],
        "Afirmações sem apoio, sem ressalva": [str(sum(r["judge"]["unsupported_unflagged"] for r in v)) for v in natural.values()],
        "Seleção de ferramentas": [br(statistics.fmean(r["scores"]["tool_selection"] for r in v), 2) for v in natural.values()],
        "Tempo médio": [br(statistics.fmean(r["elapsed_s"] for r in v), 1) + " s" for v in natural.values()],
    }
    for label, values in cells.items():
        expect(MULTIAGENTE, f"| {label} | " + " | ".join(values) + " |", f"{label}: A, B, C")
    injected = {r["config"]: r["judge"]["status"] for r in data if "injected" in r["case"]}
    check(injected == {"A": "verified", "B": "contradicted", "C": "verified"}, f"caso controlado do Stage 2: {injected}")


def verify_evaluation() -> None:
    names = {"v1": "etapa-23-eval-stage4-on-risk", "v2": "etapa-23-eval-stage4-on-risk-v2",
             "v3": "etapa-23-eval-stage4-on-risk-v3", "sem verificação": "etapa-23-eval-stage4-no-verification-v2"}
    for label, name in names.items():
        result = load(f"{name}.json")
        scores = result["summary"]["by_granularity"]
        check(not any(r["error"] for r in result["rows"]), f"{name}: exemplo com erro de execução")
        expect(PRODUCAO, " | ".join(br(scores[k], 3) for k in ("answer", "step", "trajectory")) + " |", f"avaliação {label}")


def verify_monitoring() -> None:
    before, after = load("etapa-24-monitor-before.json")["summary"], load("etapa-24-monitor-after.json")["summary"]
    expect(PRODUCAO, f"{before['turns']} perguntas", "turnos do tráfego")
    check(before["turns"] == after["turns"], "tráfego antes e depois com número diferente de turnos")
    for label, group, key in (("Status `complete`", "status", "complete"), ("Verificação `verified`", "verification", "verified"),
                              ("Verificação `contradicted`", "verification", "contradicted"),
                              ("Verificação `unsupported`", "verification", "unsupported")):
        expect(PRODUCAO, f"| {label} | {before[group].get(key, 0)} | {after[group].get(key, 0)} |", label)
    paused = [len([r for r in rows(f"{n}.jsonl") if r.get("review")]) for n in ("etapa-24-traffic", "etapa-24-traffic-after")]
    expect(PRODUCAO, f"| Pausas para revisão humana | {paused[0]} | {paused[1]} |", "pausas para revisão")


def verify_tests() -> None:
    log = (EVIDENCE / "etapa-25-offline-suite.log").read_text(encoding="utf-8")
    match = re.search(r"(\d+) passed", log)
    check(match is not None and "failed" not in log, "suíte offline final sem resumo ou com falha")
    if match:
        expect(CONCLUSAO, f"{match.group(1)} testes", "contagem final da suíte offline")
    compare = load("etapa-21-vector-backend-compare.json")
    expect(PRODUCAO, f"{compare['same_top_k']} de {compare['queries']} consultas", "Chroma × pgvector")


def main() -> int:
    for step in (verify_foundation, verify_stage2, verify_evaluation, verify_monitoring, verify_tests):
        try:
            step()
        except FileNotFoundError as e:
            failures.append(f"arquivo ausente: {Path(e.filename).name}")
    if failures:
        print(f"{len(failures)} verificações falharam ({checked} feitas):")
        print("\n".join(f"  - {f}" for f in failures))
        return 1
    print(f"{checked} verificações de números: todas conferem com as evidências.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
