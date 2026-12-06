-- Projeto 2, Stage 4: bancos do projeto no PostgreSQL local (imagem pgvector/pgvector, roda como "postgres").
--   knowledge: vector store de produção (pgvector) da base de conhecimento (RAG)
--   langgraph: runtime do LangGraph Agent Server (threads, runs, checkpoints; migrations do próprio servidor)
CREATE DATABASE knowledge;
CREATE DATABASE langgraph;
\connect knowledge
CREATE EXTENSION IF NOT EXISTS vector;
