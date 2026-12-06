"""Vector store de produção (Stage 4): PostgreSQL + pgvector via ``langchain_postgres.PGVector``.

Tabelas criadas pela biblioteca no banco ``knowledge``: ``langchain_pg_collection`` (nome, ``cmetadata`` = manifesto)
e ``langchain_pg_embedding`` (vetor, documento, ``cmetadata`` = source/title, ``id`` =
``"<coleção>:<arquivo>#<n>"``).
Distância de cosseno, como no Chroma: ``similarity_search_with_score`` devolve distância (menor = mais relevante),
então os limiares do Retrieval Agent continuam na mesma escala (conferido em scripts/vector_backend_compare.py).
"""

import logging

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_postgres import PGVector
from langchain_postgres.vectorstores import DistanceStrategy
from sqlalchemy import create_engine, text

from app.config import KnowledgeSettings

logger = logging.getLogger(__name__)


def _store(knowledge: KnowledgeSettings, embeddings: Embeddings, *, manifest: dict | None = None,
           recreate: bool = False) -> PGVector:
    return PGVector(embeddings=embeddings, connection=knowledge.pgvector_dsn, collection_name=knowledge.collection,
                    collection_metadata=manifest, distance_strategy=DistanceStrategy.COSINE, use_jsonb=True,
                    pre_delete_collection=recreate, create_extension=True)


def read_manifest(knowledge: KnowledgeSettings) -> dict | None:
    """Manifesto da coleção ou None (coleção ou tabelas ainda inexistentes)."""
    engine = create_engine(knowledge.pgvector_dsn)
    try:
        with engine.connect() as conn:
            exists = conn.execute(text("select to_regclass('langchain_pg_collection')")).scalar()
            if not exists:
                return None
            row = conn.execute(text("select cmetadata from langchain_pg_collection where name = :name"),
                               {"name": knowledge.collection}).first()
            return dict(row[0]) if row and row[0] else None
    finally:
        engine.dispose()


def scoped_ids(collection: str, ids: list[str]) -> list[str]:
    """No PGVector o ``id`` do trecho é chave primária da tabela inteira (todas as coleções) e o upsert não muda a
    coleção de uma linha existente. Sem o prefixo, uma segunda coleção com os mesmos arquivos (teste, staging)
    "roubaria" as linhas da primeira e ficaria vazia. Prefixar com a coleção mantém os IDs determinísticos."""
    return [f"{collection}:{i}" for i in ids]


def build_pgvector(knowledge: KnowledgeSettings, embeddings: Embeddings, chunks: list[Document], ids: list[str],
                   manifest: dict) -> tuple[PGVector, dict]:
    # Reindexação recria a coleção (pre_delete_collection): sem trechos duplicados nem órfãos.
    store = _store(knowledge, embeddings, manifest=manifest, recreate=True)
    store.add_documents(chunks, ids=scoped_ids(knowledge.collection, ids))
    logger.info("knowledge collection (pgvector) built chunks=%d collection=%s", len(chunks), knowledge.collection)
    return store, manifest


def load_pgvector(knowledge: KnowledgeSettings, embeddings: Embeddings) -> PGVector:
    from app.knowledge.store import check_manifest

    check_manifest(read_manifest(knowledge), knowledge, f"pgvector:{knowledge.collection}")
    return _store(knowledge, embeddings)
