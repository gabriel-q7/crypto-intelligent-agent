# Interoperabilidade A2A: Supervisor ↔ Research Agent (Stage 3)

No Stage 2 o supervisor chamava o subgrafo de pesquisa no mesmo processo (`run_research`). No Stage 3 o **Research
Agent** passa a ser um agente A2A independente, em processo e serviço do Compose próprios (`research-agent`, porta
8001), e o supervisor delega a pesquisa a ele pelo protocolo **Agent2Agent (A2A)**, usando o SDK oficial
`a2a-sdk` 1.4.0 (protocolo 1.0, binding JSON-RPC). A verificação continua local ao supervisor.

| Peça | Arquivo |
|---|---|
| Agent Card | [app/a2a/card.py](../../app/a2a/card.py) |
| Esquemas das mensagens e do artefato | [app/a2a/messages.py](../../app/a2a/messages.py) |
| Servidor (executor A2A + app FastAPI) | [app/a2a/server.py](../../app/a2a/server.py) |
| Cliente usado pelo supervisor | [app/a2a/client.py](../../app/a2a/client.py) |
| Ponto de troca local × A2A | [app/graph/multi_agent/delegation.py](../../app/graph/multi_agent/delegation.py) |
| Testes | [tests/unit/test_stage3_a2a.py](../../tests/unit/test_stage3_a2a.py) |

## 1. Agent Card

Servido em `GET /.well-known/agent-card.json` pelas rotas do SDK (`create_agent_card_routes`).

| Campo | Valor |
|---|---|
| `name` / `version` | `Crypto Research Agent` / `1.0.0` |
| `supportedInterfaces` | `{url: RESEARCH_A2A_URL, protocolBinding: JSONRPC, protocolVersion: "1.0"}` |
| `capabilities` | `streaming: true`, `pushNotifications: false` |
| `securitySchemes` / `securityRequirements` | `bearer` (HTTP `Authorization: Bearer`, segredo `A2A_AUTH_TOKEN`) |
| `defaultInputModes` / `defaultOutputModes` | `application/json` |
| `skills` | uma: `crypto-market-research` (tags incluem `read-only`, exemplos de pergunta) |
| `description` | Escopo e limites: dados públicos de mercado, somente leitura; não acessa carteiras, chaves nem transações |

O cliente baixa o card (`A2ACardResolver`) e o valida antes de enviar qualquer tarefa (`validate_card`): a skill
`crypto-market-research` e a interface JSON-RPC precisam existir, e toda interface anunciada precisa apontar para
`RESEARCH_A2A_URL`. Sem essa última regra, um card falso desviaria a tarefa (e o token) para outro host. Card inválido ou ausente vira falha tipada
`invalid_card`/`unreachable`, nunca uma chamada às cegas.

## 2. Mensagens e artefato

O JSON viaja como `Part(text=<json>, media_type="application/json")`. O `DataPart` do SDK usa
`google.protobuf.Value`, que converte inteiros em `float`; isso alteraria a evidência comparada pela verificação
(ex.: `rank: 1` → `1.0`). O teste `test_numbers_survive_the_a2a_round_trip` cobre esse ponto.

| Mensagem | Esquema | Conteúdo |
|---|---|---|
| Pedido (mensagem do usuário A2A) | `crypto.research_task/v1` → `ResearchTaskEnvelope` | `skill`, `execution_id`, `thread_id`, `task: ResearchTask` (contrato do Stage 2) |
| Resultado (artefato `research-result`) | `crypto.research_result/v1` → `ResearchResultEnvelope` | `execution_id`, `result: ResearchResult` |

Validação estrita nos dois lados (Pydantic, `extra="forbid"`, limites de tamanho, padrão dos IDs). O resultado só é
aceito se todas as ferramentas declaradas em `tools_used` estiverem na allowlist do agente de pesquisa; o próprio
servidor recusa publicar um artefato fora do esquema (tarefa vai para `failed`).

## 3. Ciclo de vida da tarefa

```
supervisor (nó research)                       research-agent (ResearchAgentExecutor)
  │ GET agent-card ─────────────────────────────▶ card
  │ SendMessage(return_immediately) ────────────▶ enfileira a Task (submitted)
  │                                               decodifica/valida envelope ── inválido ──▶ rejected (+monitor invalid_message)
  │                                               context_id == thread_id? injeção? capacidade? ─ não ─▶ rejected
  │ ◀── Task(submitted, task_id, context_id)      audit a2a_task_accepted
  │ GetTask (polling A2A_POLL_INTERVAL_S) ──────▶ working: "modelo decidindo", "ferramentas executadas", ...
  │   …status repassado como evento SSE…          run_research (subgrafo real do Stage 2) em thread, timeout
  │ ◀── completed + artefato research-result      audit a2a_task_completed
  │ valida artefato, execution_id, attempt
  │ prazo do cliente esgotado ─▶ CancelTask ────▶ canceled
```

- `task_id`: gerado pelo SDK no servidor; volta no protocolo, nos eventos, na auditoria e nos metadados da resposta.
- `context_id`: igual ao `thread_id` do supervisor (`<session_id>:multi_agent`); o servidor rejeita divergência.
- Execução assíncrona: `return_immediately=True`, o supervisor acompanha por `GetTask`. Push notifications não são
  usadas (`pushNotifications: false`).
- Rejeição: payload sem esquema, campos extras, skill desconhecida, `context_id` divergente, capacidade esgotada
  (`A2A_MAX_CONCURRENT_TASKS`) → estado `TASK_STATE_REJECTED`.
- Falha: exceção ou timeout do lado do servidor (`A2A_TASK_TIMEOUT_S`) → `failed` com motivo.

## 4. Falhas do lado do supervisor

Toda falha vira `ResearchDelegationError(kind)`:

| `kind` | Causa |
|---|---|
| `unreachable` | serviço fora do ar / erro de rede / 401 (token A2A ausente ou diferente) |
| `invalid_card` | card sem a skill ou interface esperada, ou com interface fora de `RESEARCH_A2A_URL` |
| `rejected` / `failed` / `canceled` | estado terminal da tarefa A2A |
| `timeout` | prazo do cliente esgotado (tarefa cancelada no servidor) |
| `invalid_task` | tarefa do supervisor não cabe no esquema mesmo após o ajuste aos limites (`fit_task`) |
| `error` | erro inesperado no cliente |
| `invalid_artifact` | artefato ausente, fora do esquema ou de outra execução |

O nó `research` não propaga a exceção: produz um `ResearchResult` vazio com `missing_information`, registra
`execution_error` no monitor e marca **escalonamento**. A verificação desse turno vira `verification_failed` e a
resposta vai obrigatoriamente para revisão humana (ver [human-in-the-loop.md](human-in-the-loop.md)). Falha de
delegação nunca é tratada como aprovação.

## 5. Configuração e execução

| Variável | Padrão | Uso |
|---|---|---|
| `RESEARCH_TRANSPORT` | `local` (Compose: `a2a`) | `local` mantém a chamada em processo do Stage 2 |
| `RESEARCH_A2A_URL` | `http://localhost:8001` (Compose: `http://research-agent:8001`) | endereço do agente |
| `A2A_TASK_TIMEOUT_S` | 600 | prazo da tarefa (cliente e servidor) |
| `A2A_POLL_INTERVAL_S` | 1 | intervalo do `GetTask` |
| `A2A_MAX_CONCURRENT_TASKS` | 2 | capacidade do agente; excedente é rejeitado |
| `A2A_AUTH_TOKEN` | vazio (`make env` gera) | segredo compartilhado; o agente não sobe sem ele e o cliente o envia em todo pedido |

```bash
make up                 # app + research-agent + ollama + ui
make agent-card         # imprime o Agent Card
make research-agent-logs
```

## 6. Limitações

- `InMemoryTaskStore`: tarefas do agente se perdem se o `research-agent` reiniciar no meio da execução (o supervisor
  recebe falha tipada e escala).
- Acompanhamento por polling: o supervisor vê só o estado mais recente a cada `GetTask`, então passos mais curtos
  que `A2A_POLL_INTERVAL_S` podem não aparecer no stream; o SDK oferece streaming, mas o supervisor é síncrono e chama o cliente assíncrono via
  `asyncio.run` dentro do nó.
- Autenticação entre agentes (desde 2026-12-17): segredo compartilhado `A2A_AUTH_TOKEN`, enviado como
  `Authorization: Bearer` e comparado em tempo constante; só o Agent Card e `/health` são públicos. Antes disso o
  JSON-RPC não tinha autenticação e a porta 8001 era publicada em todas as interfaces do host. Limites: o token é
  estático, igual para todo cliente e trafega em HTTP sem TLS dentro da rede do Compose; mTLS ou OAuth2 seriam o
  passo seguinte fora de uma máquina só. A porta é publicada só em `127.0.0.1` (`HOST_BIND`).
