# Crypto Intelligence Agent

Aplicação HTTP (FastAPI) com LangChain e Ollama para análise de criptoativos, com interface Streamlit.

## Dois projetos sobre o mesmo código

| | Projeto 1 — LangChain (Fases 1 a 5) | Projeto 2 — LangGraph (Etapas 0 a 25) |
|---|---|---|
| O que é | O agente descrito abaixo: chain, ferramentas, memória, SQL/RAG, agente integrado verificado | Evolução do agente para `StateGraph` explícito, checkpointer, gestão de histórico e Reflexion × ReAct; Stage 2: supervisor hierárquico com agentes de pesquisa e verificação; Stage 3: A2A, SSE, revisão humana, governança; Stage 4: Agent Server, pgvector, LangSmith, monitoramento |
| Código | `app/` (exceto `app/graph/`, `app/a2a/`, `app/governance/` e `app/platform/`) | `app/graph/`, `app/a2a/`, `app/governance/`, `app/platform/`, importando ferramentas, verificação e memória do projeto 1 |
| Diário | [Report/projeto-1-langchain/](Report/projeto-1-langchain/) | [Report/projeto-2-langgraph/](Report/projeto-2-langgraph/) |
| Documentação | [docs/](docs/) | [docs/projeto-2-langgraph/](docs/projeto-2-langgraph/) |
| Relatório final | `docs/final-report.md` + PDF (`make report`) | `docs/projeto-2-langgraph/final-report.md` + PDF (`make report-p2`) |
| Status | Encerrado | Encerrado até o Stage 4, na branch `feature/langgraph-multi-agent-supervisor`; Stage 5 planejado |

Índice dos diários: [Report/README.md](Report/README.md). O restante deste README descreve o projeto 1 (a aplicação
em uso). O supervisor multiagente do projeto 2 está nas rotas `/multi-agent/...` (Stage 3) e no Agent Server (Stage 4);
o grafo Reflexion está implementado e testado, mas não é selecionável pela API.

### Projeto 2, Stage 2: composição multiagente

```text
pergunta → supervisor.plan ─┬─ simples → grafo ReAct de agente único (inalterado)
                            └─ complexa → pesquisa (subgrafo: ferramentas, evidência)
                                          → verificação (subgrafo: NLI local, lógica, idade, lacunas)
                                          → revisão (no máximo 1) → composição com ressalvas
```

Supervisor com checkpointer SQLite (thread `<sessão>:multi_agent`); especialistas em subgrafos com persistência por
invocação, comunicação só por contratos Pydantic, estado privado (mensagens, chamadas de ferramenta, contexto do RAG)
fora do estado compartilhado. Mesmo Ollama, ferramentas e verificador do agente único. No Stage 2 a API e o Streamlit
não mudaram (a exposição veio no Stage 3); o Mem0 só entra quando o grafo é montado com `memory=`, não na API
`/multi-agent` nem no Agent Server. Código em `app/graph/multi_agent/`; documentação em
[docs/projeto-2-langgraph/multi-agent-architecture.md](docs/projeto-2-langgraph/multi-agent-architecture.md),
[agent-cooperation-protocol.md](docs/projeto-2-langgraph/agent-cooperation-protocol.md),
[orchestrator-comparison-autogen.md](docs/projeto-2-langgraph/orchestrator-comparison-autogen.md),
[multi-agent-evaluation.md](docs/projeto-2-langgraph/multi-agent-evaluation.md) e no relatório
[multi-agent-evolution-final-report.md](docs/projeto-2-langgraph/multi-agent-evolution-final-report.md).

```bash
docker compose run --rm --no-deps app pytest tests/unit/test_multi_agent.py           # offline (sem modelo)
docker compose run --rm app pytest -m "integration or network" tests/integration/test_multi_agent_live.py -v -s
                                                                                     # avaliação A/B/C real
```

### Projeto 2, Stage 3: interoperabilidade, confiabilidade e governança

```text
Streamlit / cliente ──SSE──▶ API (:8000) /multi-agent/threads/{sessão}/runs/stream
                              supervisor: plan → research ══A2A══▶ research-agent (:8001, serviço próprio)
                                          → verification → compose → human_review (interrupt) ⇄ reverify_edit
                     ◀──SSE── eventos públicos … final (CryptoReport)
revisor ──X-Reviewer-Token──▶ POST /multi-agent/threads/{sessão}/review  (approve | reject | edit) → Command(resume)
```

- **A2A** (SDK oficial `a2a-sdk` 1.4.0): Agent Card, tarefas com `task_id`/`context_id`, status assíncrono, artefato
  validado; falha de delegação escala para humano. **ACP não é implementado** (decisão registrada).
- **Double-texting**: nova pergunta numa thread ativa ou com revisão pendente → 409; threads diferentes em paralelo.
- **Governança**: allowlist de ferramentas por agente, limites e timeouts, defesa contra prompt injection, recusa de
  pedidos de transação/carteira, monitores (`GET /multi-agent/monitor`) e auditoria
  (`GET /multi-agent/threads/{sessão}/audit`).

```bash
export REVIEWER_TOKENS="revisor:<token>" REVIEWER_TOKEN="<token>"   # sem tokens, ninguém revisa (fail-closed)
make up && make agent-card                                          # padrão HITL_MODE=on_risk: revisão só com risco
HITL_MODE=always docker compose up -d app                           # a demonstração espera revisão em toda resposta
python3 scripts/stage3_demo.py --token <token>                       # demonstração real (evidência em docs/evidence/langgraph/)
```

Documentação: [a2a-interoperability.md](docs/projeto-2-langgraph/a2a-interoperability.md),
[acp-exclusion.md](docs/projeto-2-langgraph/acp-exclusion.md),
[streaming-structured-output.md](docs/projeto-2-langgraph/streaming-structured-output.md),
[human-in-the-loop.md](docs/projeto-2-langgraph/human-in-the-loop.md),
[concurrency-policy.md](docs/projeto-2-langgraph/concurrency-policy.md),
[security-governance.md](docs/projeto-2-langgraph/security-governance.md),
[risk-assessment.md](docs/projeto-2-langgraph/risk-assessment.md); relatório
[interoperability-governance-final-report.md](docs/projeto-2-langgraph/interoperability-governance-final-report.md).

### Projeto 2, Stage 4: produção, testes e monitoramento

- **LangGraph Agent Server** (`:8123`): o mesmo supervisor como assistants, threads e runs, com autenticação por token e
  revisão humana que o cliente não consegue desligar.
- **PostgreSQL + pgvector** para a base de conhecimento e o estado do servidor.
- **LangSmith**: um trace por execução, inclusive através do A2A; avaliação em três granularidades; monitor de produção.

```bash
# .env: LANGSMITH_API_KEY (exigida pela imagem do Agent Server); tokens e senha: make env
make platform-up && make ingest-pg && make platform-setup   # servidor, Postgres, Redis, base pgvector e assistants
make platform-ui                           # interface ligada ao Agent Server (http://localhost:8502)
make platform-smoke                        # threads, stream, interrupt/resume, 409 e autorização (evidência datada)
make eval-ma PREFIX=minha-avaliacao        # avaliação multiagente no LangSmith
make monitor ARGS="--environment production --hours 24 --name resumo"
```

Documentação: [deployment-agent-server.md](docs/projeto-2-langgraph/deployment-agent-server.md),
[langsmith-observability.md](docs/projeto-2-langgraph/langsmith-observability.md),
[multi-agent-evaluation-stage4.md](docs/projeto-2-langgraph/multi-agent-evaluation-stage4.md),
[production-incident.md](docs/projeto-2-langgraph/production-incident.md); relatório
[production-evaluation-final-report.md](docs/projeto-2-langgraph/production-evaluation-final-report.md).

## Projeto 1: o que a aplicação faz

- **Fase 1 — análise estruturada:** interpreta a pergunta e devolve um plano de análise + resposta mínima em JSON validado, sem dados externos.
- **Fase 2 — agente com ferramentas:** agente ReAct clássico e chains roteadas que consultam **dados reais da CoinPaprika**, buscam conceitos numa **base de conhecimento local (Chroma)**, mantêm **memória de conversa limitada** e devolvem um `CryptoReport` validado, com fontes, horários e incertezas.
- **Fase 3 — conversa com memória:** sessões persistentes (SQLite) com janela, resumo incremental e memória episódica/semântica (Mem0 sobre Chroma); interpreta continuações, correções e referências a resultados anteriores.
- **Fase 4 — ferramentas externas e RAG existente:** banco SQLite de **snapshots reais da CoinPaprika** consultado por **Text-to-Query** (SQL validado, somente leitura), **Retrieval Agent** com **Query Rewriting** sobre a coleção Chroma existente e ferramenta de cálculo determinístico, todos integrados ao agente ReAct.
- **Fase 5 — agente integrado e verificado:** um agente com tool calling nativo (`create_agent`, LangChain 1.x) que combina API, SQL, RAG e cálculo, usa o histórico persistente da Fase 3 (SQLite + Mem0), **verifica cada resposta** (afirmações × evidência real com NLI local + coerência lógica) e faz no máximo **uma correção**. Rastreamento e avaliação com **LangSmith** e interface **Streamlit**.

Regra central: **nenhum valor de mercado é inventado.** Achados, fontes e horários vêm das respostas reais das ferramentas; valores da resposta sem correspondência nos dados são removidos; falhas viram status explícito (`failed`, `partial`, `unavailable`).

## Estrutura

```
app/
  main.py            aplicação FastAPI (uvicorn app.main:app)
  api/               rotas HTTP, modelos de requisição e contêiner de dependências
  config.py          configuração por variáveis de ambiente (.env)
  schemas/           Fase 1 (CryptoQuestion, CryptoAnalysisRequest) e Fase 2 (CryptoReport)
  prompts/           prompts da Fase 1 e PTCF + few-shot da Fase 2
  chains/            Fase 1 (LCEL e @chain) e Fase 2 (sequencial, paralela, conhecimento, roteamento)
  agents/            execução do agente ReAct e fábricas
  legacy/            APIs legadas isoladas: initialize_agent/ZERO_SHOT_REACT_DESCRIPTION e RouterChain
  tools/             cliente e ferramentas CoinPaprika; busca de conhecimento; cálculo; Text-to-Query (Fase 4)
  knowledge/         ingestão do corpus e coleção Chroma
  market_data/       Fase 4: banco de snapshots (SQLite), coleta, validação SQL e Text-to-Query
  retrieval/         Fase 4: Retrieval Agent e Query Rewriting
  persistence/ intent/ conversation/   Fase 3: conversas, intenção e contexto
  integrated/        Fase 5: agente integrado (create_agent), ferramentas estruturadas, histórico, turno
  verification/      Fase 5: afirmações, evidência, NLI, coerência lógica, política de correção
  evaluation/        Fase 5: alvo, avaliadores (resposta e trajetória) e runner LangSmith
  graph/             projeto 2: StateGraph ReAct e Reflexion, checkpointer, gestão do histórico
    multi_agent/     projeto 2, Stage 2: supervisor, agentes de pesquisa e verificação, contratos; Stage 3: HITL, eventos, serviço
  a2a/               projeto 2, Stage 3: Agent Card, servidor e cliente A2A do Research Agent
  platform/          projeto 2, Stage 4: grafo, assistants e autorização do Agent Server
  governance/        projeto 2, Stage 3: políticas, injeção, monitor, auditoria, concorrência, autorização
  memory/            memória de conversa limitada
  observability/     callbacks de rastreamento e logging; projeto 2: metadados de trace do LangSmith
  services/          LLM, validação, grounding, verificação da CoinPaprika, benchmark
ui/                  Streamlit: sobre a API (app.py, :8501) ou sobre o Agent Server (agent_server.py, :8502)
evaluation/          dataset de avaliação versionado (phase5_dataset.json)
deploy/postgres/     projeto 2, Stage 4: inicialização dos bancos knowledge (pgvector) e langgraph
scripts/             ingestão, demonstração do Stage 3, setup/smoke do Agent Server, tráfego, monitor, relatórios
redteam/garak/       projeto 2: piloto de red team (prompt injection) contra o agente integrado
langgraph.json       projeto 2, Stage 4: grafos e autenticação do Agent Server (imagem: Dockerfile.agent-server)
knowledge/corpus/    corpus local (conceitos, sem preços)
benchmarks/          perguntas e resultados do benchmark de modelos
tests/unit/          offline (LLM falso, API simulada)
tests/integration/   Ollama (marcador integration) e internet (marcador network)
docs/                projeto 1: arquitetura, decisões, prompts, confiabilidade, evidências
  projeto-2-langgraph/   projeto 2: grafo, persistência, histórico, Reflexion, multiagente, A2A, HITL, governança, Agent Server, LangSmith
Report/
  projeto-1-langchain/   diário por fase (Fases 1 a 5) e capítulos do relatório final
  projeto-2-langgraph/   diário por etapa (Etapas 0 a 25) e capítulos do relatório final
```

## Executar

```bash
make env                              # .env com tokens, senha do PostgreSQL e segredo A2A aleatórios
docker compose up -d --build app      # sobe Ollama, PostgreSQL/pgvector e o Research Agent, baixa os modelos (1ª vez) e inicia a API
curl -X POST localhost:8000/knowledge/ingest   # cria a coleção de conhecimento (1ª vez) no backend de VECTOR_BACKEND
curl -X POST localhost:8000/market-data/ingest -H 'Content-Type: application/json' -d '{}'   # snapshots de mercado (Fase 4)
```

No Compose o padrão é `VECTOR_BACKEND=pgvector` (coleção no PostgreSQL, volume `postgres_data`); com `VECTOR_BACKEND=chroma`
a coleção fica em `./data/chroma`. Um `docker compose up` sem nome de serviço sobe também o Agent Server, o Redis e a
interface `ui-platform` (desde o commit 5beeca8 não há mais perfil `platform`).

Todas as portas são publicadas só em `127.0.0.1` (`HOST_BIND=0.0.0.0` expõe na rede; a API FastAPI não tem
autenticação). O PostgreSQL fica sempre local e não tem senha padrão. `make env` gera os segredos que faltam num `.env`
existente sem sobrescrever nada; se o volume `postgres_data` foi criado com a senha padrão antiga
(`troque-esta-senha`), aplique a nova com `make postgres-password`. Tokens de exemplo (`troque-...`) e o mesmo token
em `REVIEWER_TOKENS` e `PLATFORM_API_TOKENS` são recusados na partida.

API em `http://localhost:8000`; documentação interativa (Swagger) em **`http://localhost:8000/docs`**. Interface: **`http://localhost:8501`** (serviço `ui`, sobe com `make up` ou `docker compose up -d --build app ui`).

Streamlit fora do Docker: `pip install -r ui/requirements.txt && BACKEND_URL=http://localhost:8000 streamlit run ui/app.py --client.toolbarMode=minimal` (a flag esconde o botão Deploy; no container ela já vem em `ui/.streamlit/config.toml` e no `CMD`).

Interface sobre o **LangGraph Agent Server** (threads, runs e assistants em vez da API FastAPI): `make env` grava no `.env` os tokens de cliente e revisor (`PLATFORM_API_TOKENS`, `REVIEWER_TOKENS`, formato `nome:token`) e os tokens puros que as interfaces enviam (`PLATFORM_USER_TOKEN`, `REVIEWER_TOKEN`); depois `make platform-up`, `make platform-setup` e `make platform-ui`. Abre em **`http://localhost:8502`** e convive com a interface normal. "Acesso negado pelo Agent Server: confira PLATFORM_USER_TOKEN" significa `PLATFORM_USER_TOKEN` vazio ou fora de `PLATFORM_API_TOKENS`: rode `make env` e `docker compose up -d --force-recreate ui-platform`. As conversas ficam nas threads do servidor; as da API (SQLite) não aparecem.

O `ollama-pull` baixa o modelo de chat (`OLLAMA_MODEL`) e o de embeddings (`EMBEDDING_MODEL`) para o volume `ollama_models`; o download acontece uma vez. A aplicação acessa o Ollama pelo nome do serviço (`http://ollama:11434`).

### Atalhos (Makefile)

```bash
make help              # lista todos os alvos
make env               # cria o .env ou completa os segredos que faltam (tokens, senha, A2A), sem sobrescrever
make postgres-password # aplica o POSTGRES_PASSWORD do .env a um volume criado com outra senha
make up                # .env (se faltar) + Ollama + modelos + API + interface (:8501)
make ingest            # cria a coleção de conhecimento (1ª vez)
make market-ingest     # coleta snapshots reais para o banco SQLite (Fase 4; repita para formar histórico)
make market-coverage   # o que o banco de snapshots cobre
make health            # saúde da API
make test              # testes offline   (make test ARGS="-k intent")
make test-integration  # Ollama + Mem0 + CoinPaprika reais
make benchmark MODELS="gemma4:e2b qwen2.5:7b" REASONING=off
make eval PREFIX=fase5   # experimento no LangSmith (exige LANGSMITH_API_KEY) | make eval-local
make logs | make restart | make down
make clean-data CONFIRM=yes   # apaga conversas, checkpoints, memórias, snapshots e coleção Chroma em ./data
                              # (a coleção pgvector e data/audit.sqlite3 ficam)

# Projeto 2
make research-agent | make agent-card | make stage3-demo        # Stage 3: Research Agent A2A e demonstração
make platform-up | platform-setup | platform-ui | platform-smoke | platform-down   # Stage 4: Agent Server
make ingest-pg | make vector-compare                            # base de conhecimento no pgvector
make eval-ma PREFIX=... | make eval-ma-local | make production-traffic | make monitor
make report-p2                                                  # relatório consolidado do projeto 2
```

## Endpoints

| Método e rota | Fase | Descrição |
|---|---|---|
| `GET /health` | — | Ollama acessível, modelos baixados, coleção de conhecimento, sessões ativas |
| `GET /health/coinpaprika` | 2 | Verificação **real** da integração (ticker, OHLCV, perfil, global e os erros esperados) |
| `POST /analyze` | 1 | Plano de análise + resposta mínima (`composition`: `lcel` ou `imperative`) |
| `POST /analyze/batch` | 1 | Várias perguntas; falhas isoladas por item |
| `POST /analyze/stream` | 1 | NDJSON com objetos parciais e o objeto final validado |
| `POST /agent` | 2 | Agente ReAct com ferramentas; `session_id` mantém memória; `include_trace` devolve o rastro |
| `DELETE /agent/sessions/{id}` | 2 | Apaga a memória de uma sessão |
| `POST /conversations` | 3 | Cria uma conversa persistente (devolve `session_id`) |
| `GET /conversations` | 5 | Lista as conversas (mais recentes primeiro, com o título gerado pelo modelo após o 1º turno); usado pela barra lateral da interface |
| `GET /conversations/{id}` | 3 | Consulta/retoma a conversa (também após reinício da API) |
| `POST /conversations/{id}/messages` | 3 | Envia uma mensagem: intenção, contexto, execução e resposta com evidências |
| `GET /conversations/{id}/messages` | 3 | Histórico ordenado (`after_seq`, `limit`) |
| `GET /conversations/{id}/summary` | 3 | Resumo incremental da sessão e fatos preservados |
| `DELETE /conversations/{id}` | 3 | Apaga a conversa (SQLite) e suas memórias (Chroma); os checkpoints do LangGraph da sessão não são apagados |
| `POST /route` | 2 | Roteamento: mercado (sequencial), comparação (paralela), conhecimento ou DeFi (indisponível); `router`: `modern` ou `legacy` |
| `GET /knowledge/search?q=` | 2 | Busca semântica na base local |
| `POST /knowledge/ingest` | 2 | Recria a coleção de conhecimento (Chroma ou pgvector, conforme `VECTOR_BACKEND`) a partir de `knowledge/corpus` |
| `POST /market-data/ingest` | 4 | Coleta snapshots reais da CoinPaprika para o SQLite (`{"assets": [...]}` ou lista padrão) |
| `GET /market-data/coverage` | 4 | Ativos, quantidade de snapshots e janela de tempo coberta |
| `GET /market-data/snapshots` | 4 | Snapshots armazenados (`symbol`, `limit`) |
| `POST /market-data/query` | 4 | Text-to-Query: pergunta → SQL validado → linhas reais, com SQL, parâmetros e status |
| `POST /conversations/{id}/agent` | 5 | Agente integrado: ferramentas (API/SQL/RAG/cálculo), histórico persistente, verificação e até 1 correção; `include_trace` devolve as saídas das ferramentas |
| `POST /multi-agent/threads/{id}/runs/stream` | P2 S3 | Supervisor multiagente (A2A + revisão humana) em SSE; 409 se a thread estiver ativa ou com revisão pendente |
| `GET /multi-agent/threads/{id}/review` | P2 S3 | Revisão humana pendente (404 se não houver), com a pergunta e as opções em `review_question` |
| `POST /multi-agent/threads/{id}/review` | P2 S3 | Decisão do revisor (`X-Reviewer-Token`): `option_id` da pergunta (`retry`, `deliver`, `discard`, `instruction`) ou ação direta (`approve`, `reject`, `edit`, `retry`); SSE da execução retomada |
| `GET /multi-agent/threads/{id}/audit` | P2 S3 | Trilha de auditoria da thread |
| `GET /multi-agent/monitor` | P2 S3 | Contadores dos monitores e threads ativas |
| `POST /knowledge/retrieve` | 4 | Retrieval Agent: busca com Query Rewriting (`mode`: `auto`, `always`, `never`) e os dois rankings |

Exemplos:

```bash
# Agente ReAct com dados reais da CoinPaprika
curl -s -X POST localhost:8000/agent -H 'Content-Type: application/json' \
  -d '{"question": "Qual o preço atual do Bitcoin?", "session_id": "minha-sessao", "include_trace": true}'

# Comparação em paralelo (rota escolhida automaticamente)
curl -s -X POST localhost:8000/route -H 'Content-Type: application/json' \
  -d '{"question": "Compare BTC, ETH e SOL nas últimas 24 horas"}'

# Fase 4: filtro no banco de snapshots (Text-to-Query)
curl -s -X POST localhost:8000/market-data/query -H 'Content-Type: application/json' \
  -d '{"question": "Quais são os 3 maiores ativos por market cap no banco?"}'

# Fase 4: Query Rewriting (pergunta sem o termo "halving")
curl -s -X POST localhost:8000/knowledge/retrieve -H 'Content-Type: application/json' \
  -d '{"question": "Por que a recompensa dos mineradores cai pela metade?"}'

# Fase 1: análise estruturada
curl -s -X POST localhost:8000/analyze -H 'Content-Type: application/json' \
  -d '{"question": "Compare BTC e ETH", "assets": ["BTC", "ETH"], "period": "últimos 30 dias"}'
```

Códigos de erro: `422` requisição inválida; `502` resposta do modelo fora do schema (Fase 1); `503` Ollama ou índice indisponível. Na Fase 2, falhas de dados **não** viram erro HTTP: o `CryptoReport` volta com `status` `failed`/`partial`/`unavailable` e a explicação.

## Conversa com memória (Fase 3)

```bash
SID=$(curl -s -X POST localhost:8000/conversations -H 'Content-Type: application/json' -d '{}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["session_id"])')
curl -s -X POST localhost:8000/conversations/$SID/messages -H 'Content-Type: application/json' -d '{"message": "Compare BTC e ETH no mercado atual"}'
curl -s -X POST localhost:8000/conversations/$SID/messages -H 'Content-Type: application/json' -d '{"message": "Considere os últimos 30 dias"}'
```

A segunda mensagem herda BTC e ETH e acrescenta o período. A resposta traz:
- a intenção e as entidades resolvidas, com a origem de cada uma (`context_sources`);
- análises anteriores referenciadas e memórias usadas;
- fontes e horários dos dados;
- limitações (ex.: 30 dias indisponíveis no plano gratuito);
- o uso do orçamento de contexto.

Memória:
- **SQLite** é a fonte da verdade (sessões, mensagens, resumos, análises);
- **Mem0 sobre Chroma** guarda memórias episódicas e semânticas por sessão;
- detalhes em [docs/memory-strategy.md](docs/memory-strategy.md).

O `session_id` **não é credencial**: não há autenticação nesta fase.

## Saída da Fase 2 (`CryptoReport`)

```json
{
  "question": "Qual o preço atual do Bitcoin e como variou nas últimas 24 horas?",
  "mode": "react_agent",
  "status": "complete",
  "answer": "Segundo a CoinPaprika (atualizado em 2026-10-20 00:55 UTC), o preço atual do Bitcoin (BTC) é de US$ 81.528,29, com uma variação de -1,11% nas últimas 24 horas.",
  "key_points": [],
  "findings": [{"statement": "Bitcoin (BTC): preço US$ 81.528,29", "source_tool": "get_market_data",
                "source_updated_at": "2026-10-20T00:55:15Z", "retrieved_at": "2026-10-20T00:59:57Z"}],
  "data_sources": [{"provider": "CoinPaprika", "tool": "get_market_data", "endpoint": "/tickers/btc-bitcoin",
                    "source_updated_at": "2026-10-20T00:55:15Z", "retrieved_at": "2026-10-20T00:59:57Z"}],
  "uncertainties": [],
  "tool_calls": [{"tool": "get_market_data", "input": "BTC", "ok": true}],
  "decision_summary": ["get_market_data input=BTC"],
  "model": "gemma4:e2b"
}
```

`status`: `complete` (dados obtidos e resposta verificada), `partial` (parte falhou), `failed` (dados essenciais não obtidos: não há análise, só a explicação), `unavailable` (capacidade fora desta fase, ex.: DeFi).

## Testes

```bash
docker compose run --rm --no-deps app pytest                         # offline (padrão)
docker compose run --rm app pytest -m network                        # API real da CoinPaprika
docker compose run --rm app pytest -m "integration or network" -v    # tudo (Ollama + modelos + internet)
docker compose run --rm app pytest -m "integration or network" tests/integration/test_phase4_live.py -v   # só Fase 4
docker compose run --rm app pytest -m "integration or network" tests/integration/test_phase5_live.py -v   # só Fase 5 (~12 min)
```

Os testes que precisam de rede ou de modelo ficam fora da execução padrão e são ignorados (`skip`) quando o recurso não está disponível.

## Trocar de modelo

`OLLAMA_MODEL` controla o modelo baixado (`ollama-pull`) e o usado pela aplicação. Edite o `.env` ou sobrescreva pelo shell (prioridade sobre o `.env`):

```bash
OLLAMA_MODEL=qwen2.5:7b docker compose up -d app
```

Modelo padrão: **`gemma4:e2b` com thinking desligado**, escolhido pelo benchmark (mais rápido e 100% de acerto). Também avaliados: `qwen2.5:7b`, `gemma4:e4b`, `mistral:7b` (resultados em [docs/stage-1-evidence.md](docs/stage-1-evidence.md#9-benchmark-de-modelos)).

**Thinking:** o `gemma4` raciocina internamente antes de responder; esses tokens não aparecem na saída, mas custam tempo (1.232 contra 211 tokens na mesma pergunta; 197 s → 88 s em CPU). `OLLAMA_REASONING=false` é o padrão; `true` liga e vazio mantém o padrão do modelo.

## Benchmark de modelos (manutenção)

Não é exposto pela API (uma rodada leva de 10 a 40 min em CPU):

```bash
docker compose run --rm app python -m app.services.benchmark_runner --models gemma4:e2b qwen2.5:7b
docker compose run --rm app python -m app.services.benchmark_runner --models gemma4:e4b --reasoning off --pull
docker compose run --rm app python -m app.services.benchmark_runner --compare
```

Mede cold start, latência (média, mediana, p95), tokens e tok/s de prompt e saída, taxa de JSON válido e acerto de `answer_status`/`assets` contra [benchmarks/questions.json](benchmarks/questions.json). Resultados em `benchmarks/results/<data>_<modelo>.json`.

## Executar sem Docker (opcional)

Requer Python 3.12 e Ollama local com os modelos (`ollama pull gemma4:e2b && ollama pull nomic-embed-text`).

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
OLLAMA_BASE_URL=http://localhost:11434 uvicorn app.main:app --reload
```

O `.env.example` traz `VECTOR_BACKEND=pgvector` e `RESEARCH_TRANSPORT=a2a`, que pedem serviços do Compose. Fora dele,
defina `VECTOR_BACKEND=chroma` (ou `PGVECTOR_DSN=postgresql+psycopg://postgres:<senha>@localhost:5433/knowledge` com
`docker compose up -d postgres`) e `RESEARCH_TRANSPORT=local` (ou rode o Research Agent e aponte `RESEARCH_A2A_URL`).

## Configuração (`.env`)

| Variável | Padrão | Descrição |
|---|---|---|
| `OLLAMA_MODEL` | `gemma4:e2b` | Modelo de chat |
| `OLLAMA_BASE_URL` | `http://ollama:11434` | URL do Ollama |
| `OLLAMA_TEMPERATURE` | `0` | Temperatura |
| `OLLAMA_REQUEST_TIMEOUT` | `300` | Timeout por chamada ao modelo (s) |
| `OLLAMA_REASONING` | `false` | Thinking (`false`, `true`, vazio = padrão do modelo) |
| `OLLAMA_NUM_CTX` | `8192` | Janela de contexto (o padrão 4096 do Ollama trunca o prompt do agente) |
| `COINPAPRIKA_BASE_URL` | `https://api.coinpaprika.com/v1` | API da CoinPaprika |
| `COINPAPRIKA_API_KEY` | vazio | Opcional (planos pagos); nunca registrada em log |
| `COINPAPRIKA_TIMEOUT` / `_MAX_RETRIES` / `_MAX_RETRY_WAIT` | `15` / `2` / `10` | Timeout, retries e espera máxima por `Retry-After` |
| `AGENT_MAX_ITERATIONS` / `AGENT_MAX_EXECUTION_TIME` | `6` / `600` | Limites do agente ReAct |
| `MEMORY_MAX_TURNS` / `MEMORY_MAX_CHARS` | `4` / `3000` | Limites da memória por sessão |
| `EMBEDDING_MODEL` | `nomic-embed-text` | Embeddings da base de conhecimento |
| `KNOWLEDGE_CORPUS_DIR` / `VECTOR_STORE_DIR` / `KNOWLEDGE_COLLECTION` / `KNOWLEDGE_TOP_K` | `knowledge/corpus` / `data/chroma` / `crypto_knowledge` / `3` | Corpus, diretório e coleção do Chroma, trechos por busca |
| `LOG_LEVEL` | `INFO` | Nível de log |
| `CONVERSATION_DB_PATH` | `data/conversations.sqlite3` | SQLite das conversas |
| `MEMORY_WINDOW_MESSAGES` / `SUMMARY_TRIGGER_MESSAGES` | `10` / `4` | Janela curta e gatilho do resumo |
| `CONTEXT_BUDGET_TOKENS` | `3000` | Orçamento do contexto conversacional (tokens estimados) |
| `MEMORY_STORE_DIR` / `MEMORY_COLLECTION` / `MEMORY_HISTORY_DB` | `data/memory_chroma` / `conversation_memory` / `data/mem0_history.sqlite3` | Memória longa (Mem0 sobre Chroma) |
| `MEMORY_TOP_K` / `MEMORY_MIN_SCORE` / `MEMORY_EXTRACTION` | `3` / `0.3` / `true` | Recuperação e extração semântica |
| `STALE_AFTER_MINUTES` | `15` | Resultado anterior mais antigo é marcado como "não atual" |
| `MARKET_DB_PATH` | `data/market.sqlite3` | Banco de snapshots de mercado (Fase 4), separado das conversas |
| `MARKET_DATA_ASSETS` | 10 ids (BTC, ETH, USDT, BNB, SOL, XRP, USDC, ADA, DOGE, TRX) | Ativos coletados quando a requisição não lista nenhum |
| `TEXT_TO_SQL_MAX_ROWS` / `TEXT_TO_SQL_TIMEOUT` | `50` / `2` | Teto de linhas e tempo máximo (s) por consulta gerada |
| `RETRIEVAL_REWRITE_MODE` | `auto` | Query Rewriting: `auto`, `always` ou `never` |
| `RETRIEVAL_REWRITE_DISTANCE` / `RETRIEVAL_MAX_DISTANCE` | `0.33` / `0.38` | Distância que dispara a reescrita / máxima para um trecho contar como evidência |
| `LANGSMITH_TRACING` / `LANGSMITH_API_KEY` / `LANGSMITH_PROJECT` | `false` / vazio / `crypto-intelligence-agent` | Rastreamento e avaliação no LangSmith (opcional; a chave fica só no `.env`) |
| `VERIFICATION_COHERENCE_LLM` / `VERIFICATION_EVIDENCE_PER_CLAIM` | `true` / `3` | Checagem de coerência por LLM; evidências comparadas por afirmação |
| `UI_HOST_PORT` / `BACKEND_TIMEOUT` | `8501` / `600` | Porta da interface; timeout (s) da interface ao chamar a API |
| `OLLAMA_HOST_PORT` / `APP_HOST_PORT` | `11434` / `8000` | Portas publicadas no host |
| `VECTOR_BACKEND` / `PGVECTOR_DSN` | `chroma` (código) e `pgvector` (Compose) / vazio | Backend da base de conhecimento; DSN obrigatório com pgvector |
| `RESEARCH_TRANSPORT` / `RESEARCH_A2A_URL` | `local` (código) e `a2a` (Compose) / `http://localhost:8001` | Projeto 2: como o supervisor chama o Research Agent |
| `HITL_MODE` / `REVIEWER_TOKENS` / `REVIEWER_TOKEN` | `on_risk` / vazio / vazio | Projeto 2: revisão humana e revisores autorizados (`nome:token`) |
| `PLATFORM_API_TOKENS` / `POSTGRES_PASSWORD` / `A2A_AUTH_TOKEN` | vazio (`make env` gera) | Projeto 2: clientes do Agent Server (tokens diferentes dos revisores), senha do PostgreSQL, segredo supervisor ↔ Research Agent |
| `HOST_BIND` | `127.0.0.1` | Interface do host onde o Compose publica as portas (PostgreSQL fica sempre em `127.0.0.1`) |

As demais variáveis do projeto 2 (limites de execução, A2A, auditoria, LangSmith) estão comentadas no `.env.example`.

## Documentação

Projeto 2 (LangGraph): [docs/projeto-2-langgraph/](docs/projeto-2-langgraph/README.md). Abaixo, projeto 1.

- [docs/architecture.md](docs/architecture.md) — arquitetura, compatibilidade de dependências, legado isolado, memória, Chroma
- [docs/orchestrator-comparison.md](docs/orchestrator-comparison.md) — LangChain × LangGraph × LlamaIndex
- [docs/prompt-design.md](docs/prompt-design.md) — PTCF, few-shot, grounding
- [docs/reliability-decisions.md](docs/reliability-decisions.md) — erros, retries, observabilidade, limitações
- [docs/memory-strategy.md](docs/memory-strategy.md) — memória (CoALA, SQLite × Chroma, retenção, orçamento, isolamento)
- [docs/memory-decision.md](docs/memory-decision.md) — sem APIs depreciadas; Mem0 após spikes de LangMem, Mem0 e Letta
- [docs/memory-tools-comparison.md](docs/memory-tools-comparison.md) — LangMem × Mem0 × Letta
- [docs/conversation-evaluation.md](docs/conversation-evaluation.md) — cenários multi-turno A–H e resultados reais
- [docs/vector-store-decision.md](docs/vector-store-decision.md) — decisão FAISS → Chroma: motivação, alternativas, custos e validação
- [docs/tools-catalog.md](docs/tools-catalog.md) — catálogo de ferramentas (hardcoded, semânticas, API, Text-to-Query, retrieval)
- [docs/text-to-query.md](docs/text-to-query.md) — banco de snapshots, coleta, geração, validação e execução de SQL
- [docs/retrieval-agent.md](docs/retrieval-agent.md) — Retrieval Agent e Query Rewriting sobre a coleção existente
- [docs/phase-4-evidence.md](docs/phase-4-evidence.md) — testes e diagnóstico real de falha de recuperação
- [docs/agent-integration.md](docs/agent-integration.md) — agente integrado (create_agent), ferramentas, histórico, compatibilidade de tool calling
- [docs/response-verification.md](docs/response-verification.md) — afirmações, NLI, coerência lógica, status e correção
- [docs/langsmith-evaluation.md](docs/langsmith-evaluation.md) — tracing, dataset, avaliadores e experimentos
- [Report/projeto-1-langchain/fase-05-agente-integrado.md](Report/projeto-1-langchain/fase-05-agente-integrado.md) — diário da Fase 5: problemas, testes reais e resultados da avaliação (evidências brutas em `docs/evidence/phase-5/` e `docs/evidence/final/`)
- `make report` — gera o relatório técnico final (`docs/final-report.md` e PDF), conferindo os números contra as evidências
- [docs/composition-decision.md](docs/composition-decision.md), [docs/stage-1-evidence.md](docs/stage-1-evidence.md), [docs/stage-2-evidence.md](docs/stage-2-evidence.md) — decisões e evidências

## Fora do escopo

DeFiLlama e CoinGecko (fases futuras; a rota DeFi responde `unavailable`), agendamento automático da coleta de snapshots, Multi-Query e HyDE, e planejamento autônomo.
