# Implantação no LangGraph Agent Server

Como o supervisor multiagente roda no LangGraph Agent Server (Stage 4). Histórico, erros e evidências:
[Etapa 20](../../Report/projeto-2-langgraph/etapa-20-agent-server.md).

## 1. Serviços

| Serviço (Compose) | Papel | Porta no host |
|---|---|---|
| `agent-server` | API de assistants, threads e runs; executa o grafo `crypto_supervisor` | 8123 |
| `postgres` | banco `langgraph` (threads, runs, checkpoints) e banco `knowledge` (pgvector) | 5433 |
| `redis` | fila e pub/sub do runtime | — |
| `research-agent` | agente de pesquisa, em outro processo, por A2A | 8001 |
| `ollama` | `gemma4:e2b` e `nomic-embed-text` | 11434 |
| `ui-platform` | interface Streamlit sobre o Agent Server | 8502 |

A API FastAPI (`app`, porta 8000) continua existindo. As duas montam o grafo pelo mesmo
[wiring.py](../../app/graph/multi_agent/wiring.py), mas não compartilham conversas: as da API ficam em SQLite, as do
Agent Server nas threads dele.

## 2. Do `langgraph.json` ao grafo

[langgraph.json](../../langgraph.json) declara o grafo (`app/platform/graphs.py:make_supervisor`) e a autenticação
(`app/platform/auth.py:auth`). A fábrica lê a configuração do assistant e compila um grafo por configuração. O
checkpointer é o do servidor (PostgreSQL), e é nele que ficam a pausa da revisão humana e a retomada.

A pergunta entra em `messages`. O nó `intake` valida o texto, recusa pedidos fora do escopo sem chamar o modelo e zera
os campos do turno.

## 3. Assistants

O mesmo grafo com configurações diferentes, no catálogo [assistants.py](../../app/platform/assistants.py):

| Assistant | Rota | Revisão humana | Verificação | Quem usa |
|---|---|---|---|---|
| `supervisor-on-risk` (padrão) | `auto` | só com risco | sim | clientes |
| `supervisor-always-review` | `auto` | sempre | sim | clientes |
| `single-agent` | `direct` | só com risco | sim | clientes |
| `supervisor-no-verification` | `delegate` | desligada | não | só revisores (comparação) |

## 4. Autenticação e autorização

| Regra | Como |
|---|---|
| Identidade | `Authorization: Bearer <token>`; tokens em `PLATFORM_API_TOKENS` (clientes) e `REVIEWER_TOKENS` (revisores), no formato `nome:token`. Sem token válido: 401 |
| Isolamento | a thread pertence a quem a criou; outro cliente recebe 404 |
| Revisão humana | só revisor retoma a pausa; o `reviewer_id` vem do token, não do corpo |
| Configuração | a do assistant é imposta em cada run de cliente; `command` e escrita direta no estado dão 403 |
| Assistants | só revisores criam ou alteram |
| `store` e `crons` | negados |

O dono da thread consegue ler o estado dela, inclusive a resposta proposta durante a revisão. A revisão controla a
entrega, não esconde o rascunho de quem consulta a API.

Os tokens de cliente e de revisor precisam ser **diferentes**: `resolve_user` confere `REVIEWER_TOKENS` primeiro, então
um token presente nas duas listas vira revisor. Até a revisão de 2026-12-17 o `.env.example` usava o mesmo valor
nas duas, e quem o copiava dava permissão de revisor a todo cliente. O servidor não recusa essa configuração.

Um cliente ainda pode alterar `metadata.owner` de uma thread própria e o assistant padrão (`{}`) segue `HITL_MODE`
(com `off`, sem revisão). Ver [code-review-2026-12-17.md](code-review-2026-12-17.md).

## 5. Concorrência

Os clientes deste repositório (interface, `platform_smoke.py`, `production_traffic.py`) usam
`multitask_strategy="reject"`: um segundo run numa thread ocupada recebe 409, a mesma regra da API do Stage 3
([concurrency-policy.md](concurrency-policy.md)). A estratégia é escolha do cliente: `enforce_client_run`
(`app/platform/auth.py`) não a impõe, então outro cliente pode pedir outra.

## 6. Como subir

```bash
# .env: LANGSMITH_API_KEY, PLATFORM_API_TOKENS=cliente:<token>, REVIEWER_TOKENS=revisor:<token>
make platform-up        # Agent Server + PostgreSQL + Redis + Research Agent
make ingest-pg          # base de conhecimento no pgvector (1ª vez)
make platform-setup     # cria ou confere os assistants
make platform-smoke     # teste real: auth, stream, 409, pausa, retomada, recusa
make platform-ui        # interface em http://localhost:8502
```

`DEPLOYMENT_ENVIRONMENT=production` marca os traces do ambiente; o padrão é `dev`. `make platform-dev` sobe o servidor
em memória, sem PostgreSQL nem Redis, para desenvolvimento.

## 7. Limites

- A imagem de produção valida a licença com a `LANGSMITH_API_KEY`; sem ela, só o modo `platform-dev`.
- Tudo roda numa máquina, com um modelo local em CPU. Não houve teste de carga nem com várias réplicas.
- Não há backup nem pooler de conexões para o PostgreSQL.
- Os tokens são estáticos, sem expiração.
- O PostgreSQL é publicado no host (`POSTGRES_HOST_PORT`, padrão 5433, em todas as interfaces) com o superusuário
  `postgres` e senha padrão `troque-esta-senha`; quem alcança a porta lê e altera threads e checkpoints sem passar
  pela autorização do servidor. O Research Agent (A2A, porta 8001) também é publicado e não exige autenticação.
- O contêiner do Agent Server roda como root e todos os serviços recebem o `.env` inteiro (`env_file`).
