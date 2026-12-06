"""Compara Chroma × pgvector nas mesmas consultas (Stage 4): IDs do top-k e distâncias de cosseno.

Os limiares do Retrieval Agent (``REWRITE_TRIGGER_DISTANCE`` 0,33 e ``RELEVANCE_MAX_DISTANCE`` 0,38) foram calibrados
no Chroma. Se a ordem e as distâncias coincidirem nos dois backends, os limiares valem sem mudança.

    python scripts/vector_backend_compare.py --out docs/evidence/langgraph/etapa-21-vector-backend-compare.json
"""

import argparse
import dataclasses
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_knowledge_settings, get_retrieval_settings  # noqa: E402
from app.knowledge.store import build_embeddings, load_index, search  # noqa: E402

QUERIES = [
    "Explique como funciona proof of stake.",
    "Por que a recompensa dos mineradores cai pela metade?",
    "O que é halving do Bitcoin?",
    "Compare a tecnologia da Solana vs Ethereum.",
    "Qual a diferença entre proof of work e proof of stake?",
    "O que são stablecoins e quais os riscos?",
    "Como funcionam as taxas de gas no Ethereum?",
    "Qual é o preço atual do Bitcoin?",
    "Receita de bolo de chocolate",
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--out", default="docs/evidence/langgraph/etapa-21-vector-backend-compare.json")
    args = parser.parse_args()
    base = get_knowledge_settings()
    retrieval = get_retrieval_settings()
    embeddings = build_embeddings(base)
    stores = {name: load_index(dataclasses.replace(base, vector_backend=name), embeddings)
              for name in ("chroma", "pgvector")}
    rows, max_delta, same_order = [], 0.0, 0
    for query in QUERIES:
        hits = {name: search(store, query, args.k) for name, store in stores.items()}
        ids = {name: [f"{h.source}:{h.content[:40]}" for h in found] for name, found in hits.items()}
        deltas = [abs(a.score - b.score) for a, b in zip(hits["chroma"], hits["pgvector"])]
        max_delta = max([max_delta, *deltas])
        same = ids["chroma"] == ids["pgvector"]
        same_order += same
        rows.append({"query": query, "same_top_k": same,
                     "chroma": [(h.source, round(h.score, 4)) for h in hits["chroma"]],
                     "pgvector": [(h.source, round(h.score, 4)) for h in hits["pgvector"]],
                     "max_abs_delta": round(max(deltas, default=0.0), 6),
                     "best_vs_thresholds": {
                         name: {"distance": round(found[0].score, 4) if found else None,
                                "rewrite": bool(found) and found[0].score > retrieval.rewrite_trigger_distance,
                                "relevant": bool(found) and found[0].score <= retrieval.relevance_max_distance}
                         for name, found in hits.items()}})
    summary = {"queries": len(QUERIES), "k": args.k, "same_top_k": same_order, "max_abs_delta": round(max_delta, 6),
               "thresholds": {"rewrite_trigger_distance": retrieval.rewrite_trigger_distance,
                              "relevance_max_distance": retrieval.relevance_max_distance},
               "embedding_model": base.embedding_model, "rows": rows}
    Path(args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, ensure_ascii=False))
    for row in rows:
        print(f"{'=' if row['same_top_k'] else '≠'} Δ={row['max_abs_delta']:.6f} {row['query']}")


if __name__ == "__main__":
    main()
