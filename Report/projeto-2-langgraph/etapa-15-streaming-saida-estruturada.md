# Etapa 15 — Eventos estruturados, SSE e `CryptoReport`

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU |
| **Versões** | langgraph 1.2.20 (`get_stream_writer`, `stream_mode=["custom","updates","values"]`), FastAPI 0.150 (`fastapi.sse`), Streamlit do projeto 1 |

## 1. Objetivo

Expor o supervisor na API com streaming de eventos de status, progresso, resultados intermediários e erros, manter o
`CryptoReport` como resposta final e mostrar o progresso na interface, sem vazar mensagens privadas nem raciocínio.

## 2. Solução implementada

- `events.py`: `ExecutionEvent` + `emit()` no canal `custom` (no-op fora do stream: `run_multi_agent` do Stage 2
  intacto). Chaves privadas (`PRIVATE_KEYS`) recusadas.
- `streaming.py`: `stream_multi_agent` converte o stream do LangGraph em eventos, a pausa `__interrupt__` em
  `human_review_required` e o fim em `final` com `CryptoReport` (`report.py`, `to_crypto_report`).
- `app/api/multi_agent_routes.py`: rotas `/multi-agent/...` com `StreamingResponse` + `format_sse_event`.
- `service.py` (`MultiAgentService`): persistência da pergunta e da resposta na conversa, auditoria, fallback seguro.
- `ui/backend.py` (cliente SSE, `parse_sse`) e `ui/app.py` (toggle "Modo multiagente", `st.status` ao vivo, relatório,
  painel de revisão). Caminho do agente integrado inalterado.

Referência: [streaming-structured-output.md](../../docs/projeto-2-langgraph/streaming-structured-output.md).

## 3. Decisões técnicas

| Decisão | Motivo |
|---|---|
| Eventos emitidos pelos nós (canal `custom`) em vez de derivar de `updates` | O nó sabe o que é público; derivar do estado arriscaria vazar campos privados |
| `final` carrega `CryptoReport` | Contrato único com o agente integrado |
| SSE com `StreamingResponse` (sem `EventSourceResponse`) | Controle do `finally` que libera o lease da thread (Etapa 17) |

## 4. Problemas encontrados

| Problema | Solução |
|---|---|
| `emit()` recebia `status` duas vezes (o resumo da verificação também tem `status`) | Remover `status` do resumo antes de emitir |

## 5. Evidências

Testes: `test_stream_emits_public_structured_events_and_a_crypto_report`, `test_events_reject_private_fields`,
`test_execution_event_schema`, `test_run_timeout_is_raised_between_events`
([test_stage3_hitl_streaming.py](../../tests/unit/test_stage3_hitl_streaming.py)); API em
[test_stage3_api.py](../../tests/unit/test_stage3_api.py); cliente da UI em
[test_stage3_ui_client.py](../../tests/unit/test_stage3_ui_client.py) (4 testes). Stream real: Etapa 19.

## 6. Limitações

A UI Streamlit não teve teste automatizado de interface; ver Etapa 19 sobre a conferência manual.
