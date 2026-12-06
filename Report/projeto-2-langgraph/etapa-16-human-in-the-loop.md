# Etapa 16 — Human-in-the-loop (`interrupt()` + `Command(resume)`)

| | |
|---|---|
| **Período** | 2026-12-03 a 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU; checkpointer SQLite do projeto 2 |
| **Versões** | langgraph 1.2.20, langgraph-checkpoint-sqlite 3.1.3 |

## 1. Objetivo

Antes da entrega, pausar a execução para um revisor humano autorizado aprovar, rejeitar ou editar a resposta, com o
estado persistido na thread existente e retomada por `Command(resume=...)`.

## 2. Solução implementada

- `human_review.py`: nós `human_review` (chama `interrupt`) e `reverify_edit`; `HumanDecision`; modos
  `always`/`on_risk`/`off`.
- Ligação: `compose`/`single_agent` → `human_review` ⇄ `reverify_edit` → `finalize`. Padrão `off` em
  `build_supervisor_graph` (grafo do Stage 2 inalterado); serviço usa `HITL_MODE=always`.
- Autorização: `ReviewerAuthorizer` (`X-Reviewer-Token`, `REVIEWER_TOKENS`, `hmac.compare_digest`, fail-closed).
- Edição: texto do revisor verificado contra a evidência do turno; contradições retiradas; volta para aprovação.

Referência: [human-in-the-loop.md](../../docs/projeto-2-langgraph/human-in-the-loop.md).

## 3. Decisões técnicas

| Decisão | Motivo |
|---|---|
| Edição = editar texto + nova verificação (decisão do usuário, 2026-12-03) | O revisor não pode reintroduzir alegação contradita sem que isso apareça |
| `review_id` determinístico (`<turn_id>:r<rodada>`) | O nó interrompido reexecuta do início ao retomar; um id aleatório mudaria |
| Nada de auditoria/eventos antes do `interrupt()` no nó | Evitar duplicação na reexecução; o serviço audita o pedido de revisão |
| Decisão inválida repete o `interrupt`; 3 inválidas → rejeição | Fail-closed |
| Aprovação de resposta escalada acrescenta aviso no texto | O leitor final sabe que houve liberação humana apesar de alertas |
| Pergunta com padrão de prompt injection escala a revisão (supervisor) | Ver problema 2 abaixo |

## 4. Problemas encontrados

| Problema | Solução |
|---|---|
| Falha de delegação quebrava o `compose` (`VerificationResult.model_validate({})`) | Relatório `verification_failed` com `result` válido |
| Na 1ª demonstração real (2026-12-04), a pergunta com injeção (cenário C) chegou ao revisor com `escalation=[]`: só o Research Agent detectou o padrão (monitor dele = 1) | O nó `plan` passou a varrer a pergunta (`scan_injection`) e o nó `research` a checar o campo `security` da evidência; ambos acrescentam motivo de escalonamento e registram no monitor. Teste `test_injection_attempt_in_the_question_forces_review_even_on_risk_mode`; demonstração repetida |

## 5. Evidências

12 testes de HITL em [test_stage3_hitl_streaming.py](../../tests/unit/test_stage3_hitl_streaming.py) (pausa e
aprovação, rejeição, edição reverificada, edição contradita, verificação falha nunca aprovada, `on_risk`, decisão
inválida, retomada após reinício, rota direta, falha de delegação, injeção na pergunta) e fluxo pela API em
[test_stage3_api.py](../../tests/unit/test_stage3_api.py). Demonstração real: Etapa 19.

## 6. Mudança posterior (2026-12-05)

A pedido do usuário, o padrão do serviço passou de `always` para `on_risk` (`compose.yaml`, `.env.example`,
`GovernanceSettings`): respostas verificadas, `complete` e sem escalonamento saem sem pausa; as demais continuam
exigindo revisor. A demonstração da Etapa 19 foi feita com `always` e segue reproduzível com `HITL_MODE=always`.

## 7. Limitações

Tokens de revisor estáticos por ambiente; o revisor pode aprovar sem ler (o sistema registra, não impede).
