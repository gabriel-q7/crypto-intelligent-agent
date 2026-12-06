# Etapa 17 — Concorrência e double-texting

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; uvicorn com 1 worker |

## 1. Objetivo

Impedir modificação concorrente do estado de uma thread: nova pergunta numa thread ativa → 409; threads diferentes em
paralelo; decisão de revisão permitida numa thread pausada.

## 2. Solução implementada

`ThreadRunRegistry` ([concurrency.py](../../app/governance/concurrency.py)): lease não bloqueante por `thread_id`,
mantido durante todo o gerador SSE e liberado no `finally`; expira em `RUN_TIMEOUT_S + 60 s`. O serviço traduz em
409 `thread_busy`, `pending_human_review`, `no_pending_review`, `review_mismatch` e audita `request_rejected`.

Referência: [concurrency-policy.md](../../docs/projeto-2-langgraph/concurrency-policy.md).

## 3. Decisões técnicas

| Decisão | Motivo |
|---|---|
| Rejeitar (409) em vez de enfileirar/interromper | Interromper deixaria checkpoint e tarefa A2A pela metade; fila esconderia do usuário que a resposta anterior ainda não chegou |
| Revisão pendente bloqueia nova pergunta | A thread só avança pela decisão; evita responder sobre um turno não entregue |
| Registro em memória | Um worker na imagem atual; distribuído fica como limitação documentada |

## 4. Evidências

Testes: `test_same_thread_double_text_is_409_and_other_threads_run_concurrently`,
`test_new_message_while_review_is_pending_is_409`, `test_concurrent_decisions_on_the_same_review_resume_only_once`
([test_stage3_api.py](../../tests/unit/test_stage3_api.py)) e testes do registro em
[test_stage3_governance.py](../../tests/unit/test_stage3_governance.py). Execução real: Etapa 19 (409 durante a
execução de A enquanto B rodava em paralelo; 409 com revisão pendente).

## 5. Limitações

Não vale para várias réplicas/workers.
