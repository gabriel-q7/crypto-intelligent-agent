"""Ingestão da base de conhecimento no backend configurado (``VECTOR_BACKEND``), sem depender da API.

    VECTOR_BACKEND=pgvector PGVECTOR_DSN=postgresql+psycopg://... python scripts/ingest_knowledge.py
    python scripts/ingest_knowledge.py --backend chroma

Recria a coleção (idempotente: mesmos IDs ``<arquivo>#<n>``) e imprime o manifesto.
"""

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_knowledge_settings  # noqa: E402
from app.knowledge.store import build_index  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend", choices=["chroma", "pgvector"], default=None)
    args = parser.parse_args()
    knowledge = get_knowledge_settings()
    if args.backend:
        knowledge = dataclasses.replace(knowledge, vector_backend=args.backend)
    started = time.perf_counter()
    _, manifest = build_index(knowledge)
    print(json.dumps({**manifest, "elapsed_s": round(time.perf_counter() - started, 2)}, ensure_ascii=False,
                     indent=2))


if __name__ == "__main__":
    main()
