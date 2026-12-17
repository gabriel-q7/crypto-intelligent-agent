# Human-in-the-loop (Stage 3)

Código: [app/graph/multi_agent/human_review.py](../../app/graph/multi_agent/human_review.py), ligação no
[supervisor.py](../../app/graph/multi_agent/supervisor.py), serviço em
[service.py](../../app/graph/multi_agent/service.py). Testes:
[test_stage3_hitl_streaming.py](../../tests/unit/test_stage3_hitl_streaming.py),
[test_stage3_api.py](../../tests/unit/test_stage3_api.py).

## 1. Onde o humano entra

```
plan → (single_agent | research → verification → review → compose) → human_review ⇄ reverify_edit → finalize
```

O nó `human_review` chama `interrupt(payload)` do LangGraph. A execução para, o estado fica no checkpointer SQLite
(`GraphSettings.checkpoint_db_path`) na **mesma thread** (`<session_id>:multi_agent`) e a API devolve o evento
`human_review_required`. A retomada usa `graph.stream(Command(resume=decision), config)` com o mesmo `thread_id`,
inclusive depois de reiniciar a API (teste `test_pending_review_survives_a_restart`).

| `HITL_MODE` | Comportamento |
|---|---|
| `on_risk` (padrão do serviço desde 2026-12-05) | só pausa quando há escalonamento ou status diferente de `complete`; caso contrário, `auto_approved` |
| `always` | toda resposta passa pelo revisor (usado na demonstração `scripts/stage3_demo.py`) |
| `off` (padrão de `build_supervisor_graph`) | grafo idêntico ao do Stage 2 |

## 2. Payload da revisão

`review_id` (determinístico `<turn_id>:r<rodada>`, porque o nó reexecuta ao retomar), resposta proposta, status,
resumo da verificação (alegações suportadas, sem suporte, contraditas, evidência desatualizada), limitações,
`escalation` e motivos (`verification_failed`, falha de delegação, contradição, evidência desatualizada, edição que
falhou na nova verificação).

**Quem vê o payload.** Ele não é restrito ao revisor: vai no evento `human_review_required` do SSE de quem fez a
pergunta e é lido sem token em `GET /multi-agent/threads/{id}/review` (no Agent Server, o dono da thread lê o estado).
A revisão controla o que é **entregue e registrado** como resposta, mas o solicitante já viu a proposta, inclusive
uma que o revisor depois rejeita. Aberto desde a revisão de 2026-12-17
([code-review-2026-12-17.md](code-review-2026-12-17.md)).

## 3. Decisões

`HumanDecision`: `review_id`, `action ∈ {approve, reject, edit}`, `reviewer_id` (preenchido pelo servidor a partir
do token), `edited_answer` (obrigatório em `edit`), `comment`.

| Ação | Efeito |
|---|---|
| `approve` | entrega a resposta proposta. Se havia motivos de escalonamento, acrescenta "Aviso: resposta aprovada por revisor humano apesar de: ...". |
| `reject` | entrega o texto fixo de rejeição; nenhuma análise é entregue; `CryptoReport.status = UNAVAILABLE`. |
| `edit` | o texto do revisor vai para `reverify_edit`: a verificação roda **contra a evidência já coletada** no turno; alegações contraditas são retiradas pela política cautelosa do Stage 2; volta para `human_review` com a versão verificada. O revisor precisa aprovar essa nova versão. Contradição ou `verification_failed` na edição → escalonamento. Limite de `HITL_MAX_EDIT_ROUNDS` (2) rodadas. |

Decisão inválida (review_id errado, ação desconhecida) → o nó repete o `interrupt()`; depois de 3 tentativas
inválidas, rejeição (fail-closed).

**Regra de segurança:** verificação que falhou, delegação que falhou ou timeout nunca viram aprovação automática;
só um revisor autenticado pode liberar essas respostas, e a liberação fica registrada com o aviso no texto.

## 4. Autorização no nível da aplicação

- Header `X-Reviewer-Token`; tokens em `REVIEWER_TOKENS` (`revisor:token,revisor2:token2`).
- Comparação em tempo constante (`hmac.compare_digest`); sem token → 401; token desconhecido → 403; sem tokens
  configurados → ninguém revisa (fail-closed).
- A identidade do revisor vem do token, nunca do corpo da requisição; vai para `HumanDecision.reviewer_id`, para a
  auditoria (`human_decision`, `actor`) e para o `decision_summary`.
- Só decide quem aponta o `review_id` pendente: sem revisão pendente → 409 `no_pending_review`; `review_id`
  diferente → 409 `review_mismatch`.

## 5. Demonstração real

Ver [interoperability-governance-final-report.md](interoperability-governance-final-report.md) §3 e as evidências
`docs/evidence/langgraph/etapa-19-stage3-demo-*.{jsonl,log}`: aprovação, edição com nova verificação, rejeição e
aprovação consciente de resposta escalada por falha de delegação.
