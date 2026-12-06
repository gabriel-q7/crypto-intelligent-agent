# Etapa 14 — Research Agent como serviço A2A (e exclusão do ACP)

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; Ollama `gemma4:e2b`; serviço `research-agent` na porta 8001 |
| **Versões** | a2a-sdk 1.4.0 (`[http-server]`, protocolo 1.0, JSON-RPC), sse-starlette 3.7.1, langgraph 1.2.20, FastAPI 0.150 |

## 1. Objetivo

Trocar a chamada em processo do agente de pesquisa (Stage 2) por delegação A2A real entre o Supervisor e um Research
Agent hospedado em processo próprio: Agent Card, envio/aceite/rejeição de tarefa, execução assíncrona com atualizações
de status, `task_id`/`context_id` e artefato estruturado.

## 2. Escopo

Dentro: Agent Card, esquemas de pedido e artefato, executor A2A, cliente do supervisor, falhas tipadas, serviço no
Compose. Fora: ACP (decisão do enunciado, registrada em
[acp-exclusion.md](../../docs/projeto-2-langgraph/acp-exclusion.md)); verificação via A2A (continua local); push
notifications.

## 3. Solução implementada

- `app/a2a/card.py`, `messages.py`, `server.py`, `client.py` e `app/graph/multi_agent/delegation.py` (ponto de troca
  `LocalResearchRunner` × `A2AResearchRunner`, selecionado por `RESEARCH_TRANSPORT`).
- O servidor roda o **mesmo subgrafo de pesquisa do Stage 2** (`build_research_graph` + `run_research`) com as
  ferramentas filtradas pela allowlist e a guarda de ferramentas (Etapa 18).
- Ciclo: `SendMessage(return_immediately)` → `submitted` → `working` (passos do subgrafo como status) → artefato
  `research-result` → `completed`; inválido → `rejected`; erro/timeout → `failed`; prazo do cliente → `CancelTask`.
- Supervisor: `ResearchDelegationError` vira resultado vazio + escalonamento para revisão humana.
- Compose: serviço `research-agent` (mesma imagem, `uvicorn --factory app.a2a.server:create_app`, healthcheck); `app`
  com `RESEARCH_TRANSPORT=a2a`. Makefile: `research-agent`, `research-agent-logs`, `agent-card`.

Referência completa: [a2a-interoperability.md](../../docs/projeto-2-langgraph/a2a-interoperability.md).

## 4. Decisões técnicas

| Decisão | Motivo |
|---|---|
| SDK oficial `a2a-sdk` 1.4.0 | Decisão do usuário (2026-12-03); evita reimplementar JSON-RPC, task store e card |
| Research Agent em serviço separado do Compose | Decisão do usuário; troca real entre processos, não simulada |
| JSON como `Part(text, media_type=application/json)` em vez de `DataPart` | `google.protobuf.Value` transforma inteiros em float e alteraria a evidência comparada pela verificação |
| `context_id` = `thread_id` do supervisor | Liga a tarefa A2A à thread LangGraph na auditoria; divergência é rejeitada |
| Polling (`GetTask`) em vez de stream do SDK | Supervisor síncrono; o nó chama o cliente assíncrono com `asyncio.run` |
| Verificação continua local | Separação de poderes: quem pesquisa não verifica o próprio trabalho |

## 5. Problemas encontrados e como foram resolvidos

| Problema | Solução |
|---|---|
| `a2a.server.apps` (exemplos antigos) não existe no 1.x | Rotas `create_agent_card_routes` + `create_jsonrpc_routes` montadas no FastAPI |
| Inteiros viravam `1.0` no artefato | JSON como texto; teste `test_numbers_survive_the_a2a_round_trip` |
| Teste do ciclo de vida falhou uma vez sob carga (status `ferramentas executadas` não observado) | Polling só vê o estado mais recente; o teste agora mantém cada passo por mais de um intervalo; limitação documentada |

## 6. Evidências e métricas

- Testes: [tests/unit/test_stage3_a2a.py](../../tests/unit/test_stage3_a2a.py) — 11 testes (card, ciclo de vida,
  rejeição de payload inválido, falha remota, timeout no servidor e no cliente com cancelamento, limite de capacidade,
  agente inacessível, esquema do artefato, números, supervisor ↔ research via A2A). O servidor A2A real roda atrás de
  `httpx.ASGITransport`.
- Execução real entre processos: Etapa 19 (`docs/evidence/langgraph/etapa-19-stage3-demo-*.{jsonl,log}`).

## 7. Limitações conhecidas

`InMemoryTaskStore`; sem autenticação entre agentes (rede interna do Compose); passos mais curtos que o intervalo de
polling podem não aparecer no stream.

## 8. Pendências

Nenhuma para o Stage 3.
