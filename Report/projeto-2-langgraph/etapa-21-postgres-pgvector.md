# Etapa 21 — Vector store de produção: PostgreSQL + pgvector

| | |
|---|---|
| **Período** | 2026-12-05 a 2026-12-06 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose em CPU: `postgres` (`pgvector/pgvector:0.8.2-pg17`), `ollama` (`nomic-embed-text`), `app`, `research-agent`, `agent-server` |
| **Versões** | langchain-postgres 0.0.19, psycopg 3.3.9, pgvector 0.8.2, PostgreSQL 17 |

## 1. Objetivo

Levar a base de conhecimento (RAG) para um vector store de produção sem mudar o comportamento da recuperação: mesmos
trechos, mesma escala de distância e os mesmos limiares do Retrieval Agent.

## 2. Implementação

- Seletor de backend em `KnowledgeSettings`: `VECTOR_BACKEND=chroma|pgvector` e `PGVECTOR_DSN`. A configuração é
  validada: backend desconhecido ou `pgvector` sem DSN falham na inicialização.
- `app/knowledge/pgvector_store.py`: `langchain_postgres.PGVector` com distância de cosseno e `use_jsonb`. O
  manifesto (modelo de embeddings, chunking, hash dos arquivos) fica no `cmetadata` da coleção. A reindexação recria a
  coleção (`pre_delete_collection`).
- `app/knowledge/store.py`: `build_index`, `load_index` e `check_manifest` atendem os dois backends; `search` recebe
  qualquer `VectorStore`.
- O rótulo da fonte nos relatórios acompanha o backend (`provider_label`).
- Scripts: `scripts/ingest_knowledge.py` (`make ingest-pg`) e `scripts/vector_backend_compare.py`
  (`make vector-compare`).
- Compose: `VECTOR_BACKEND=pgvector` em `app`, `research-agent` e `agent-server`. Mem0, conversas, auditoria e
  snapshots de mercado continuam onde estavam (Chroma/SQLite), fora do escopo.

## 3. Decisão: Postgres puro em vez de Supabase

A primeira versão usou a imagem `supabase/postgres:17.12.0.006`, como sugeria o enunciado. Depois da validação, o
usuário decidiu ficar só com o PostgreSQL. Todos os recursos da plataforma Supabase (Auth, Storage, Realtime,
PostgREST, Studio) ficariam sem uso, e o projeto só precisa do Postgres com pgvector.

Mudanças:
- serviço `supabase-db` → `postgres`, com a imagem `pgvector/pgvector:0.8.2-pg17`;
- volume `postgres_data`;
- porta do host `5433`;
- DSNs apontando para `postgres:5432`;
- o init (`deploy/postgres/init-crypto.sql`) ficou com `CREATE DATABASE knowledge`, `CREATE DATABASE langgraph` e
  `CREATE EXTENSION vector`. O ajuste de papéis que a imagem Supabase exigia (§5, erro 1) deixou de ser necessário.

O código de acesso não mudou: um projeto Supabase, ou outro Postgres gerenciado com pgvector, continua sendo uma
troca de DSN. O registro completo da decisão está em
[docs/vector-store-decision.md §10](../../docs/vector-store-decision.md).

O volume antigo (`crypto-intelligent-agent_supabase_db`) e o container parado `supabase-db-1` não foram apagados.
Remoção: `docker compose down --remove-orphans` e `docker volume rm crypto-intelligent-agent_supabase_db`.

## 4. Resultados (Postgres puro, 2026-12-06 UTC)

| Verificação | Resultado |
|---|---|
| Init | bancos `knowledge` e `langgraph`; extensão `vector` 0.8.2 |
| Ingestão | 34 trechos, 9 arquivos, 8,0 s ([evidência](../../docs/evidence/langgraph/etapa-21-ingest-pgvector.json)) |
| Chroma × pgvector (9 consultas, k=3) | top-k idêntico em 9/9; maior diferença de distância 1e-6 ([evidência](../../docs/evidence/langgraph/etapa-21-vector-backend-compare.json)). Limiares 0,33/0,38 sem ajuste |
| Teste de integração `test_pgvector_ingest_search_and_idempotent_rebuild` | passed ([log](../../docs/evidence/langgraph/etapa-21-pgvector-integration-test.log)) |
| API (`/health`, `/knowledge/search`) | `knowledge_index: true`; a busca responde pelo pgvector |
| Agent Server no mesmo Postgres (banco `langgraph`) | smoke da Etapa 20 aprovado de novo ([log](../../docs/evidence/langgraph/etapa-20-agent-server-smoke.log)) |

## 5. Erros encontrados e correções

1. **`permission denied for schema public`** no Agent Server, ainda com a imagem Supabase. Os scripts de init
   rodavam como `supabase_admin`, então os bancos não pertenciam ao papel `postgres`. A primeira correção foi
   `OWNER postgres` + `ALTER SCHEMA public OWNER TO postgres`. Com o Postgres puro, o problema deixou de existir.
2. **Coleção de teste vazia: 0 resultados no teste de integração.** No PGVector o `id` do trecho é chave primária da
   tabela inteira, valendo para todas as coleções, e o upsert não troca a coleção de uma linha existente. A coleção de
   teste, com os mesmos arquivos, "roubava" as linhas da principal. Correção: `scoped_ids` (`"<coleção>:<arquivo>#<n>"`),
   com teste de regressão `test_pgvector_ids_are_scoped_by_collection`, e reingestão da coleção principal.
3. **Ordem esperada errada no teste de integração.** O teste foi corrigido para o top-k real medido na comparação
   (`solana.md`, `ethereum-staking.md`, `blockchain-basics.md`), que é o mesmo do Chroma.
4. Uma linha de log ("Collection not found") foi parar no JSON de evidência da ingestão. Ela foi removida e o arquivo
   foi regenerado só com a saída JSON.

## 6. Pendências e limitações

- Sem pooler de conexões nem backups gerenciados: é ambiente local.
- Mem0 continua no Chroma, porque a memória de longo prazo não faz parte do requisito do vector store da base.
