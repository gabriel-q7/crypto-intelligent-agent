"""Projeto 2, Stage 4: seleção do vector store (Chroma × PostgreSQL/pgvector).

Offline: configuração, despacho por backend, manifesto e rótulo da fonte. A ingestão e a busca reais no Postgres
ficam no teste ``integration`` abaixo (exige o serviço ``postgres`` e Ollama) e em
docs/evidence/langgraph/etapa-21-*.
"""

import dataclasses
import os

import pytest

from app.config import KnowledgeSettings, get_knowledge_settings
from app.knowledge import store
from app.knowledge.store import KnowledgeIndexError, check_manifest, provider_label


def test_backend_and_dsn_are_validated(monkeypatch):
    monkeypatch.setenv("VECTOR_BACKEND", "faiss")
    with pytest.raises(ValueError):
        get_knowledge_settings()
    monkeypatch.setenv("VECTOR_BACKEND", "pgvector")
    monkeypatch.delenv("PGVECTOR_DSN", raising=False)
    with pytest.raises(ValueError, match="PGVECTOR_DSN"):
        get_knowledge_settings()
    monkeypatch.setenv("PGVECTOR_DSN", "postgresql+psycopg://u:p@db:5432/knowledge")
    assert get_knowledge_settings().vector_backend == "pgvector"
    monkeypatch.delenv("VECTOR_BACKEND")
    assert get_knowledge_settings().vector_backend == "chroma"  # padrão fora do Compose


def test_source_label_follows_the_backend():
    assert provider_label(KnowledgeSettings()) == "base de conhecimento local (Chroma)"
    assert provider_label(KnowledgeSettings(vector_backend="pgvector")) == \
        "base de conhecimento (PostgreSQL/pgvector)"


def test_load_and_build_dispatch_to_pgvector(monkeypatch):
    from app.knowledge import pgvector_store

    calls = []
    monkeypatch.setattr(pgvector_store, "load_pgvector", lambda k, e: calls.append(("load", k.collection)) or "pg")
    monkeypatch.setattr(pgvector_store, "build_pgvector",
                        lambda k, e, chunks, ids, manifest: calls.append(("build", len(chunks), ids[0],
                                                                          manifest["vector_store"])) or ("pg", manifest))
    knowledge = KnowledgeSettings(vector_backend="pgvector", pgvector_dsn="postgresql+psycopg://x")
    assert store.load_index(knowledge, embeddings=object()) == "pg"
    _, manifest = store.build_index(knowledge, embeddings=object())
    (_, (kind, chunks, first_id, backend)) = calls
    assert kind == "build" and chunks == manifest["chunks"] > 0 and backend == "pgvector"
    assert first_id.endswith("#0")  # mesmos IDs determinísticos do Chroma


def test_pgvector_ids_are_scoped_by_collection():
    # Regressão (2026-12-06, teste de integração): IDs globais no PGVector faziam a coleção de teste ficar vazia.
    from app.knowledge.pgvector_store import scoped_ids

    assert scoped_ids("crypto_knowledge", ["bitcoin.md#0"]) == ["crypto_knowledge:bitcoin.md#0"]
    assert scoped_ids("a", ["x#0"]) != scoped_ids("b", ["x#0"])


def test_manifest_checks_are_shared_by_both_backends():
    knowledge = KnowledgeSettings()
    with pytest.raises(KnowledgeIndexError, match="não encontrada"):
        check_manifest(None, knowledge, "pgvector:crypto_knowledge")
    with pytest.raises(KnowledgeIndexError, match="reindexe"):
        check_manifest({"embedding_model": "outro", "files": {}}, knowledge, "x")


@pytest.mark.integration
def test_pgvector_ingest_search_and_idempotent_rebuild():
    dsn = os.getenv("PGVECTOR_DSN")
    if not dsn:
        pytest.skip("PGVECTOR_DSN não configurado")
    knowledge = dataclasses.replace(get_knowledge_settings(), vector_backend="pgvector", pgvector_dsn=dsn,
                                    collection="crypto_knowledge_test")
    _, first = store.build_index(knowledge)
    _, second = store.build_index(knowledge)  # reindexação recria: mesma contagem, sem duplicar
    loaded = store.load_index(knowledge)
    hits = store.search(loaded, "Explique como funciona proof of stake.", 3)
    assert first["chunks"] == second["chunks"] and len(hits) == 3
    # mesmo top-k do Chroma (etapa-21-vector-backend-compare.json): solana.md, ethereum-staking.md, blockchain-basics.md
    assert [h.source for h in hits] == ["solana.md", "ethereum-staking.md", "blockchain-basics.md"]
    assert hits[0].score < 0.38
    loaded.delete_collection()
