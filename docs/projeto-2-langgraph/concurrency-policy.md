# Política de concorrência e double-texting (Stage 3)

Código: [app/governance/concurrency.py](../../app/governance/concurrency.py) (`ThreadRunRegistry`),
[service.py](../../app/graph/multi_agent/service.py). Testes:
[test_stage3_governance.py](../../tests/unit/test_stage3_governance.py),
[test_stage3_api.py](../../tests/unit/test_stage3_api.py).

## Regras

| Situação | Resposta |
|---|---|
| Nova pergunta numa thread com execução ativa | **409** `{"error": "thread_busy"}` — a execução em curso não é cancelada nem alterada |
| Nova pergunta numa thread com revisão humana pendente | **409** `{"error": "pending_human_review"}` — a thread só avança com a decisão |
| Decisão de revisão enquanto a thread está pausada | permitida (é a única operação que avança a thread) |
| Duas decisões simultâneas na mesma thread | a segunda recebe **409** `thread_busy` |
| Decisão sem revisão pendente / `review_id` antigo | **409** `no_pending_review` / `review_mismatch` |
| Perguntas em threads (conversas) diferentes | executam em paralelo |

Política escolhida: **rejeitar** (não enfileirar, não interromper, não fundir mensagens). Motivo: a execução em curso
já tem uma pergunta e, possivelmente, uma tarefa A2A aceita pelo agente de pesquisa; interromper ou fundir criaria
estado parcial no checkpoint. A UI mostra a mensagem e o usuário reenviará quando a resposta chegar.

## Como funciona

- `ThreadRunRegistry.acquire(thread_id, op)` é não bloqueante: devolve um `Lease` ou levanta `ThreadBusyError`
  (registrado na auditoria como `request_rejected`).
- O lease cobre todo o ciclo de vida do gerador SSE e é liberado no `finally`, inclusive se o cliente desconecta.
- Leases expiram (`RUN_TIMEOUT_S` + folga) para que uma falha inesperada não trave a thread para sempre.
- O estado do grafo só é modificado por quem tem o lease; as escritas no checkpoint SQLite já são serializadas pelo
  `SqliteSaver`.
- Threads diferentes não compartilham lease; o paralelismo real fica limitado pela capacidade do Research Agent
  (`A2A_MAX_CONCURRENT_TASKS`) e do Ollama.

## Limitação

O registro vive na memória do processo: vale com **um worker** do uvicorn (configuração atual do Dockerfile/Compose).
Com vários workers ou réplicas seria preciso um lock distribuído (ex.: linha com lease no SQLite/Postgres ou Redis).
