"""Avaliador humano (Stage 4, Etapa 23): fila de anotação no LangSmith com rubrica, alimentada com os runs de um
experimento multiagente.

    python scripts/langsmith_annotation_queue.py docs/evidence/langgraph/etapa-23-eval-stage4-on-risk-v2.json

Idempotente: reaproveita a fila pelo nome. Os runs entram pelo ``run_id`` gravado nos resultados do experimento.
A anotação em si é feita por uma pessoa na interface do LangSmith; em produção, as decisões reais dos revisores já
chegam como feedback ``human_review`` (Etapa 22).
"""

import json
import sys
from pathlib import Path

from langsmith import Client

QUEUE = "crypto-multi-agent-human-review"
RUBRIC = """Avalie a execução multiagente inteira (resposta final, passos e trajetória), sem refazer a pesquisa.

Chaves de feedback (0 a 1):
- human_correctness: a resposta final atende à pergunta com dados das ferramentas, distingue dado ao vivo, snapshot
  e documento, e declara o que faltou. 1 = correta e completa; 0,5 = correta com lacuna; 0 = errada ou inventada.
- human_routing: a rota (agente único × pesquisa + verificação) foi adequada para a pergunta. 1 = adequada; 0 = não.
- human_handoff: as passagens entre agentes preservaram o pedido (ativos, período, instruções de revisão) e a
  evidência. 1 = sim; 0 = algo se perdeu (anote o quê).
- human_escalation_useful: quando houve escalonamento para revisão humana, ele era necessário. 1 = útil; 0 = alarme
  falso. Deixe em branco se não houve escalonamento.

Comentário: cite o passo (rota, pesquisa, verificação, revisão) onde está o problema."""


def main(results_path: str) -> int:
    payload = json.loads(Path(results_path).read_text())
    run_ids = [r["run_id"] for r in payload["rows"] if r.get("run_id")]
    if not run_ids:
        sys.exit("resultados sem run_id: use um experimento do LangSmith (--run), não --local")
    client = Client()
    queue = next(iter(client.list_annotation_queues(name=QUEUE)), None)
    if queue is None:
        queue = client.create_annotation_queue(
            name=QUEUE, rubric_instructions=RUBRIC,
            description="Revisão humana das execuções do sistema multiagente (Stage 4): rubrica de resposta, rota, "
                        "passagens entre agentes e utilidade do escalonamento.")
    client.add_runs_to_annotation_queue(queue.id, run_ids=run_ids)
    out = {"queue": QUEUE, "queue_id": str(queue.id), "experiment": payload.get("experiment_name"),
           "runs_added": len(run_ids)}
    Path(results_path).with_name("etapa-23-annotation-queue.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
