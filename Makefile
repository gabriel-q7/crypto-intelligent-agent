# Atalhos para as ações do Crypto Intelligence Agent (tudo via Docker Compose).
# Uso: make <alvo> [VAR=valor]. Lista completa: make help

SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE   ?= docker compose
RUN       := $(COMPOSE) run --rm
API_URL   ?= http://localhost:$(or $(APP_HOST_PORT),8000)
ARGS      ?=
MODELS    ?=
REASONING ?=

# Lê APP_HOST_PORT do .env, se existir, para montar a URL da API.
-include .env
export

.PHONY: help env env-file postgres-password build up down restart logs ps shell pull-models \
        ingest health check-api docs market-ingest market-coverage \
        test test-network test-integration test-all \
        benchmark benchmark-compare clean-data ui ui-logs eval-upload eval eval-local report \
        research-agent research-agent-logs agent-card stage3-demo \
        platform-build platform-up platform-down platform-logs platform-dev platform-setup platform-smoke platform-ui \
        ingest-pg vector-compare eval-ma-upload eval-ma eval-ma-local \
        production-traffic monitor report-p2

## ---------------------------------------------------------------- ambiente

help: ## Lista os alvos disponíveis
	@awk 'BEGIN {FS = ":.*## "} /^## -/ {t = $$0; sub(/^## -+ */, "", t); printf "\n\033[1m%s\033[0m\n", t} /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@echo
	@echo "Exemplos: make test ARGS=\"-k intent\" | make benchmark MODELS=\"gemma4:e2b qwen2.5:7b\""

env: ## Cria o .env (ou completa o existente) com tokens e senha aleatórios; nunca sobrescreve um valor
	@python3 scripts/init_env.py

env-file:
	@python3 scripts/init_env.py --create-only

postgres-password: ## Aplica o POSTGRES_PASSWORD do .env a um volume postgres_data criado com outra senha
	@test -n "$$POSTGRES_PASSWORD" || (echo "POSTGRES_PASSWORD vazio no .env: rode make env" && exit 1)
	$(COMPOSE) up -d postgres
	@echo "ALTER USER postgres PASSWORD :'pw';" | PW="$$POSTGRES_PASSWORD" $(COMPOSE) exec -T -e PW postgres \
		sh -c 'psql -q -U postgres -v ON_ERROR_STOP=1 -v pw="$$PW"' && echo "senha do PostgreSQL atualizada"

build: ## Reconstrói a imagem da aplicação
	$(COMPOSE) build app

up: env-file ## Sobe Ollama + modelos + API + interface (API :8000/docs, UI :8501)
	$(COMPOSE) up -d --build app ui
	@echo "API: $(API_URL)/docs"
	@echo "UI:  http://localhost:$(or $(UI_HOST_PORT),8501)"

ui: ## Sobe (ou reconstrói) só a interface Streamlit
	$(COMPOSE) up -d --build ui

ui-logs: ## Acompanha os logs da interface
	$(COMPOSE) logs -f ui

down: ## Para e remove os containers (volumes e ./data são preservados)
	$(COMPOSE) down

restart: ## Reinicia só a API (sessões persistidas são retomadas)
	$(COMPOSE) restart app

logs: ## Acompanha os logs da API
	$(COMPOSE) logs -f app

ps: ## Estado dos containers
	$(COMPOSE) ps

shell: ## Abre um shell no container da aplicação
	$(RUN) app bash

pull-models: ## Baixa o modelo de chat e o de embeddings (OLLAMA_MODEL, EMBEDDING_MODEL)
	$(RUN) ollama-pull

## ---------------------------------------------------------------- operação (API em execução)

ingest: ## Cria/recria a coleção da base de conhecimento (backend de VECTOR_BACKEND) pela API
	curl -sf -X POST $(API_URL)/knowledge/ingest | python3 -m json.tool

health: ## Saúde da API (Ollama, modelos, coleção, sessões)
	curl -sf $(API_URL)/health | python3 -m json.tool

check-api: ## Verificação real da CoinPaprika (consome cota da API)
	curl -sf $(API_URL)/health/coinpaprika | python3 -m json.tool

docs: ## Mostra a URL da documentação interativa (Swagger)
	@echo "$(API_URL)/docs"

market-ingest: ## Coleta snapshots reais da CoinPaprika para o banco SQLite (Fase 4)
	curl -sf -X POST $(API_URL)/market-data/ingest -H 'Content-Type: application/json' -d '{}' | python3 -m json.tool

market-coverage: ## Cobertura do banco de snapshots (ativos, quantidade, janela de tempo)
	curl -sf $(API_URL)/market-data/coverage | python3 -m json.tool

## ---------------------------------------------------------------- Stage 3 (A2A, revisão humana)

research-agent: ## Sobe (ou reconstrói) o Research Agent A2A (:8001)
	$(COMPOSE) up -d --build research-agent

research-agent-logs: ## Acompanha os logs do Research Agent
	$(COMPOSE) logs -f research-agent

agent-card: ## Mostra o Agent Card publicado pelo Research Agent
	@curl -s http://localhost:$(or $(RESEARCH_AGENT_HOST_PORT),8001)/.well-known/agent-card.json | python3 -m json.tool

stage3-demo: ## Demonstração real do Stage 3 contra a API em execução (evidências em docs/evidence/langgraph/)
	python3 scripts/stage3_demo.py --api $(API_URL) $(ARGS)

## ---------------------------------------------------------------- Stage 4 (produção: Agent Server, pgvector)

AGENT_SERVER_URL ?= http://agent-server:8000
# Primeiro token de PLATFORM_API_TOKENS / REVIEWER_TOKENS ("nome:token,..."), salvo se definido (linha de comando ou
# .env; vazio no .env também cai na derivação).
comma := ,
PLATFORM_USER_TOKEN := $(or $(PLATFORM_USER_TOKEN),$(lastword $(subst :, ,$(firstword $(subst $(comma), ,$(PLATFORM_API_TOKENS))))))
PLATFORM_REVIEWER_TOKEN := $(or $(PLATFORM_REVIEWER_TOKEN),$(lastword $(subst :, ,$(firstword $(subst $(comma), ,$(REVIEWER_TOKENS))))))
# Os tokens vão para o container só pelo ambiente (o "export" do topo os exporta para a receita): "-e NOME" sem valor
# faz o docker compose ler do ambiente, e o comando que o make imprime não mostra segredos.
PLATFORM_TOKENS_ENV := -e PLATFORM_USER_TOKEN -e PLATFORM_REVIEWER_TOKEN

platform-build: ## Constrói a imagem do LangGraph Agent Server (Dockerfile.agent-server)
	$(COMPOSE) build agent-server

platform-up: ## Sobe Agent Server + PostgreSQL + Redis (API em http://localhost:8123)
	$(COMPOSE) up -d --build agent-server

platform-ui: ## Sobe a interface ligada ao Agent Server (http://localhost:8502); rode platform-setup antes
	$(COMPOSE) up -d --build ui-platform
	@echo "UI (Agent Server): http://localhost:$(or $(UI_PLATFORM_HOST_PORT),8502)"

platform-down: ## Para o Agent Server, a interface dele e o Redis (Postgres continua)
	$(COMPOSE) stop ui-platform agent-server redis

platform-logs: ## Logs do Agent Server
	$(COMPOSE) logs -f agent-server

platform-dev: ## Agent Server em modo dev (memória, recarga automática) em http://localhost:2024
	$(COMPOSE) run --rm --no-deps -p 2024:2024 -v "$$PWD":/app app langgraph dev --host 0.0.0.0 --port 2024 --no-browser

platform-setup: ## Cria/confere os assistants (token de revisor/operador)
	$(RUN) --no-deps $(PLATFORM_TOKENS_ENV) -v "$$PWD":/app app python scripts/platform_setup.py --url $(AGENT_SERVER_URL)

platform-smoke: ## Teste real: threads, runs, stream, interrupt/resume, double-texting, autorização. Evidência datada; ARGS="--name x"
	$(RUN) --no-deps $(PLATFORM_TOKENS_ENV) -v "$$PWD":/app app python scripts/platform_smoke.py --url $(AGENT_SERVER_URL) $(ARGS)

ingest-pg: ## Recria a coleção da base de conhecimento no PostgreSQL/pgvector, sem a API
	$(RUN) -v "$$PWD":/app app python scripts/ingest_knowledge.py --backend pgvector

vector-compare: ## Compara Chroma × pgvector (top-k e distâncias) nas mesmas consultas
	$(RUN) -v "$$PWD":/app app python scripts/vector_backend_compare.py

## ---------------------------------------------------------------- testes

test: ## Testes offline (sem modelo, sem rede). Filtro: ARGS="-k nome"
	$(RUN) --no-deps -v "$$PWD":/app app pytest $(ARGS)

test-network: ## Testes com a API real da CoinPaprika
	$(RUN) -v "$$PWD":/app app pytest -m network -v $(ARGS)

test-integration: ## Integração com Ollama + Mem0 + CoinPaprika reais (~35 min em CPU)
	$(RUN) -v "$$PWD":/app app pytest -m "integration or network" -v $(ARGS)

test-all: test test-integration ## Offline + integração

## ---------------------------------------------------------------- avaliação (Fase 5)

eval-upload: ## Cria/atualiza o dataset de avaliação no LangSmith (exige LANGSMITH_API_KEY)
	$(RUN) app python -m app.evaluation.runner --upload

eval: ## Experimento no LangSmith. Ex.: make eval PREFIX=fase5-final [IDS="api-01 rag-02"]
	$(RUN) -v $(CURDIR)/docs/evidence:/app/docs/evidence app python -m app.evaluation.runner --run --prefix $(or $(PREFIX),fase5) $(if $(IDS),--ids $(IDS))

eval-local: ## Mesma avaliação sem LangSmith (resultados em docs/evidence/phase-5/)
	$(RUN) -v $(CURDIR)/docs/evidence:/app/docs/evidence app python -m app.evaluation.runner --local --prefix $(or $(PREFIX),local) $(if $(IDS),--ids $(IDS))

## ---------------------------------------------------------------- avaliação multiagente (Stage 4)

eval-ma-upload: ## Cria/atualiza o dataset multiagente no LangSmith
	$(RUN) -v "$$PWD":/app app python -m app.evaluation.multi_agent_runner --upload

eval-ma: ## Experimento multiagente no LangSmith. Ex.: make eval-ma PREFIX=stage4-on-risk [CONFIG=no-verification] [IDS="scope-01"]
	$(RUN) -v "$$PWD":/app app python -m app.evaluation.multi_agent_runner --run --prefix $(or $(PREFIX),stage4) $(if $(CONFIG),--config $(CONFIG)) $(if $(IDS),--ids $(IDS))

eval-ma-local: ## Mesma avaliação multiagente sem LangSmith (resultados em docs/evidence/langgraph/)
	$(RUN) -v "$$PWD":/app app python -m app.evaluation.multi_agent_runner --local --prefix $(or $(PREFIX),local) $(if $(CONFIG),--config $(CONFIG)) $(if $(IDS),--ids $(IDS))

## ---------------------------------------------------------------- monitoramento (Stage 4)

production-traffic: ## Conversas sintéticas contra o Agent Server (exige platform-up e platform-setup)
	$(RUN) --no-deps $(PLATFORM_TOKENS_ENV) -v "$$PWD":/app app python scripts/production_traffic.py \
		--url $(AGENT_SERVER_URL) $(ARGS)

monitor: ## Resume os traces do LangSmith. Ex.: make monitor ARGS="--environment production --hours 24 --name resumo"
	$(RUN) --no-deps -v "$$PWD":/app app python -W ignore scripts/langsmith_monitor.py $(ARGS)

## ---------------------------------------------------------------- relatório

report: ## Relatório técnico final (docs/final-report.md + PDF); confere os números contra as evidências
	./scripts/generate-report.sh

report-p2: ## Relatório consolidado do projeto 2 (docs/projeto-2-langgraph/final-report.md + PDF)
	./scripts/generate-report-p2.sh

## ---------------------------------------------------------------- manutenção

benchmark: ## Benchmark de modelos. Ex.: MODELS="gemma4:e2b qwen2.5:7b" REASONING=off
	$(RUN) app python -m app.services.benchmark_runner $(if $(MODELS),--models $(MODELS)) $(if $(REASONING),--reasoning $(REASONING)) --pull $(ARGS)

benchmark-compare: ## Compara os resultados de benchmark salvos
	$(RUN) --no-deps app python -m app.services.benchmark_runner --compare

clean-data: ## APAGA ./data (conversas, checkpoints, memórias, snapshots, coleção Chroma; pgvector e auditoria ficam). Exige CONFIRM=yes
	@if [ "$(CONFIRM)" != "yes" ]; then \
		echo "Isto apaga conversas (SQLite), checkpoints do grafo (LangGraph), memórias (Mem0/Chroma), snapshots de mercado e a coleção Chroma em ./data (a coleção pgvector e data/audit.sqlite3 ficam)."; \
		echo "Para confirmar: make clean-data CONFIRM=yes"; exit 1; \
	fi
	$(COMPOSE) stop app
	rm -rf data/conversations.sqlite3* data/langgraph_checkpoints.sqlite3* data/memory_chroma data/mem0_history.sqlite3* data/chroma data/market.sqlite3*
	@echo "./data limpo. Rode 'make up', 'make ingest' e 'make market-ingest'."
