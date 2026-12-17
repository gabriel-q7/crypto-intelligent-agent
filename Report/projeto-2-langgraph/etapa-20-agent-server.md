# Etapa 20 — Implantação no LangGraph Agent Server (assistants, threads, runs)

| | |
|---|---|
| **Período** | 2026-12-05 a 2026-12-06 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose em CPU: `agent-server` (imagem `langchain/langgraph-api:0.19.3-py3.12`), `postgres` (runtime, banco `langgraph`), `redis:7.4.12`, `research-agent` (A2A), `ollama` (`gemma4:e2b`) |
| **Versões** | langgraph 1.2.20, langgraph-api 0.19.3, langgraph-cli 0.4.45, langgraph-sdk 0.4.14 |

## 1. Objetivo

Implantar o supervisor multiagente num runtime de produção com o modelo assistants/threads/runs, mantendo as
garantias do Stage 3:
- revisão humana com `interrupt()`/`Command(resume)`;
- identidade do revisor autenticada;
- recusa de escopo sem chamar o modelo;
- double-texting recusado.

## 2. Implementação

- **`langgraph.json`**: grafo `crypto_supervisor` → `app/platform/graphs.py:make_supervisor`; autenticação em
  `app/platform/auth.py:auth`.
- **Fábrica** (`app/platform/graphs.py`):
  - `PlatformOptions` (congelado, `extra=forbid`) lê só as chaves de configuração do assistant: `routing`,
    `human_review`, `verify`, `research_transport`, `max_revisions`.
  - Um grafo compilado por configuração (`lru_cache`). As dependências pesadas são criadas uma vez por processo.
- **Montagem única** (`app/graph/multi_agent/wiring.py`): API, Research Agent e Agent Server montam o mesmo grafo
  (`compile_supervisor`, `build_runtime_parts`, `research_runner_for`).
- **Entrada por `messages`**: o nó `intake` (`app/graph/multi_agent/intake.py`) replica o que o serviço da API faz
  antes do grafo:
  - validação da pergunta (vazia ou com mais de 1000 caracteres);
  - recusa de escopo (`check_request_scope`) com registro no monitor e na auditoria;
  - reset dos campos do turno (`turn_reset`);
  - `execution_id = exec-<run_id>`.
- **Checkpointer do runtime**: `build_supervisor_graph(runtime_checkpointer=True)` permite a revisão humana sem
  passar checkpointer. O Agent Server injeta o dele (Postgres).
- **Autenticação e autorização** (`langgraph_sdk.Auth`):
  - token Bearer → identidade: revisor (`ask`, `review`) ou cliente (`ask`). Token ausente ou desconhecido → 401;
  - threads têm dono (`metadata.owner`) e cada cliente só vê as suas;
  - só revisor retoma uma revisão; o `reviewer_id` é sobrescrito com a identidade do token;
  - assistants só podem ser alterados por operador; `store` e `crons` são negados.
- **Assistants** (`scripts/platform_setup.py`, IDs UUID5 idempotentes): `supervisor-on-risk`,
  `supervisor-always-review`, `supervisor-no-verification` e `single-agent`. É o mesmo grafo com configurações
  diferentes.
- **Double-texting**: `multitask_strategy="reject"` → 409 numa thread ocupada.
- **Imagem e Compose**:
  - `Dockerfile.agent-server` instala os requisitos sobre a imagem oficial, com as restrições de `/api/constraints.txt`.
  - Perfil `platform`: `agent-server` + `redis`.
  - Alvos `platform-build`, `platform-up`, `platform-dev` (em memória), `platform-setup` e `platform-smoke`.

## 3. Licença do runtime

A imagem de produção valida a licença com a `LANGSMITH_API_KEY` do `.env`. O servidor subiu com Postgres + Redis e a
validação passou. `langgraph dev` (em memória, "noop license") ficou como alternativa de desenvolvimento
([evidência](../../docs/evidence/langgraph/etapa-20-agent-server-dev-smoke.log)).

## 4. Resultados (servidor de produção, runtime no PostgreSQL puro, 2026-12-06 UTC)

`scripts/platform_smoke.py` ([log](../../docs/evidence/langgraph/etapa-20-agent-server-smoke.log)):

| Passo | Resultado |
|---|---|
| Assistants | 4 criados/conferidos |
| Sem token | 401 |
| Thread do cliente | `owner=user:cliente-a` |
| Run em streaming no `supervisor-always-review` | eventos `custom`/`updates`; terminou em 75,2 s |
| 2º run na thread ocupada | 409 "Thread is already running a task" |
| Pausa da revisão | payload lido em `get_state`, `next=['human_review']` |
| Cliente tentando decidir | 403 |
| Outro cliente lendo a thread | 404 |
| Revisor aprova com `reviewer_id` forjado no corpo | `status=complete`, revisor registrado = `revisor-demo` (do token) |
| Pedido de transação no `supervisor-on-risk` | `status=refused` sem chamar o modelo |

## 5. Erros encontrados e correções

1. **Dono da thread não persistido.** O handler fazia `value.get("metadata") or {}`, e um `{}` vazio é falso: o
   dicionário novo substituía o que o servidor guarda. Correção: mutar o dicionário no lugar. Regressão em
   `test_threads_are_owned_and_only_reviewers_see_everything`.
2. **"Custom auth has no handler for crons"**: o servidor exige um handler para cada recurso. Foi adicionado um
   handler que nega `crons`.
3. **Build da imagem falhou em `pip install -e .`** ("Multiple top-level packages" no layout plano). Substituído por
   `ENV PYTHONPATH=/deps/app`.
4. **`permission denied for schema public`** com a imagem Supabase. Os bancos eram de `supabase_admin`. Isso deixou
   de existir com o PostgreSQL puro (Etapa 21).
5. **Macro de token no Makefile**: `$(subst ,, ...)` não funciona. Corrigido com `comma := ,`.

## 6. Testes

`tests/unit/test_stage4_platform.py`, 12 testes:
- fábrica e configuração;
- `messages` → interrupt → resume com o checkpointer injetado pela mesma chave do servidor
  (`__pregel_checkpointer`);
- segundo turno limpo;
- recusa sem modelo;
- autenticação e autorização.

## 7. Interface Streamlit sobre o Agent Server (2026-12-16)

- **`ui/agent_server.py`**: cliente com os mesmos métodos e eventos de `ui/backend.py`, escolhido por
  `BACKEND_KIND=platform`. Conversa = thread, pergunta = run em streaming, revisão humana = `command.resume` com o
  token do revisor. O padrão continua sendo a API FastAPI.
- **Compose**: serviço `ui-platform` (perfil `platform`, porta 8502, `make platform-ui`), ao lado do `ui`. (Nota de
  2026-12-17: o perfil `platform` foi removido no commit `5beeca8`; um `docker compose up` sem serviço sobe também o
  Agent Server, o Redis e a `ui-platform`.)
- **Erro encontrado no teste real**: a thread guarda a configuração do primeiro run, e ela vence a de outro assistant
  usado depois na mesma thread. Uma conversa iniciada no `single-agent` ignorava o `supervisor-always-review` e
  entregava a resposta sem revisão. Correção no cliente: enviar a configuração do assistant em cada run. Outros
  clientes que alternem assistants na mesma thread precisam fazer o mesmo.
- **Proteção no cliente**: pergunta nova com revisão pendente é recusada antes do run.
- **Verificação**: Testes unitários com servidor simulado (`tests/unit/test_stage4_ui_agent_server.py`) e o `app.py` real contra o servidor: recusa de escopo, troca
  de modo, pausa, aprovação (`revisor-local`) e histórico. Rejeição e edição não foram exercitadas no
  servidor real.

## 8. Correção: cliente conseguia pular a revisão humana (2026-12-16)

Um cliente comum (token de `PLATFORM_API_TOKENS`) podia desligar ou contornar a revisão humana. Reproduzido num
`langgraph dev` temporário, por três caminhos:

| Caminho | Antes | Depois |
|---|---|---|
| `config.configurable` ou `context` com `human_review: "off"` | aceito | a configuração do assistant é imposta |
| `command` com `goto`/`update` | texto forjado entregue pelo `finalize` | 403 |
| Configuração guardada na thread por um run anterior | valia nos runs seguintes | sobrescrita em cada run de cliente |

- **`app/platform/auth.py`**: `enforce_client_run` impõe a configuração e recusa `command`; `guard_state_write` recusa
  a escrita direta no estado da thread (403), por precaução. Revisores continuam livres.
- **`app/platform/assistants.py`**: catálogo único dos assistants, usado pela autorização e pelo `platform_setup.py`.
- **Mudança de comportamento**: clientes só usam assistants do catálogo que tenham revisão humana, mais o padrão
  `crypto_supervisor`. `supervisor-no-verification` e assistants criados fora do catálogo são só para revisores (403).
- **Limite**: o dono da thread ainda lê o estado, inclusive a resposta proposta enquanto a revisão está pendente. A
  revisão controla a entrega, não esconde o rascunho de quem consulta a API.
- **Verificação**: testes em `tests/unit/test_stage4_platform.py` e repetição dos ataques e do fluxo da interface no
  servidor temporário (em memória). Depois, com a imagem de produção reconstruída (PostgreSQL + Redis), os ataques
  foram repetidos com o mesmo resultado e o `make platform-smoke` passou, com a rota A2A
  ([log](../../docs/evidence/langgraph/etapa-20-agent-server-smoke-auth-fix.log)).
