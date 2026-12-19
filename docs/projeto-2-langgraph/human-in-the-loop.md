# Human-in-the-loop (Stage 3)

Código: [app/graph/multi_agent/human_review.py](../../app/graph/multi_agent/human_review.py), pergunta e opções
em [review_question.py](../../app/graph/multi_agent/review_question.py), ligação no
[supervisor.py](../../app/graph/multi_agent/supervisor.py), serviço em
[service.py](../../app/graph/multi_agent/service.py), painel em [ui/app.py](../../ui/app.py). Testes:
[test_stage3_hitl_streaming.py](../../tests/unit/test_stage3_hitl_streaming.py),
[test_hitl_question_options.py](../../tests/unit/test_hitl_question_options.py),
[test_stage3_api.py](../../tests/unit/test_stage3_api.py).

## 1. Onde o humano entra

```
plan → (single_agent | research → verification → review → compose) → human_review ⇄ reverify_edit → finalize
                                                                     └→ human_retry → research (ou manage_history)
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

Desde 2026-12-19 o payload traz também `review_question`: a dúvida que motivou a pausa em forma de pergunta, com
opções definidas. O revisor não precisa deduzir o problema a partir dos motivos crus.

| Campo | Conteúdo |
|---|---|
| `kind` | tipo da dúvida principal, por prioridade: `injection_question`, `research_failed`, `verification_failed`, `contradiction`, `stale`, `injection_evidence`, `uncertain`, `partial`, `edit_review`, `confirm` |
| `title` | a pergunta (ex.: "A verificação encontrou 1 afirmação(ões) contradita(s) pelos dados. Como seguir?") |
| `details` | os trechos que causaram a dúvida (afirmações contraditas, evidência desatualizada, falha da pesquisa) |
| `also` | outros motivos de escalonamento, fora da pergunta principal |
| `options` | 2 a 4 opções `{id, action, label, description, recommended}`; ids `retry`, `deliver`, `discard` |
| `allow_instruction` | se o revisor pode escrever a própria instrução para uma nova pesquisa (opção `instruction`) |

| Tipo | Recomendado | Opções |
|---|---|---|
| `contradiction` | pesquisar de novo | pesquisar de novo focando nos pontos contraditos · entregar sem as afirmações contraditas · descartar |
| `stale` | buscar dados atualizados | buscar dados atualizados (sem a evidência anterior) · entregar com a data visível · descartar |
| `research_failed` | tentar de novo | tentar a pesquisa de novo (do zero) · entregar o que foi possível · descartar |
| `verification_failed` | pesquisar e verificar de novo | idem · entregar marcada como não verificada · descartar |
| `injection_question` | não responder | entregar a resposta · não responder (sem nova pesquisa nem instrução livre) |
| `injection_evidence`, `uncertain`, `partial` | entregar | pesquisar de novo · entregar · descartar |
| `edit_review`, `confirm` | entregar | entregar · descartar (mais a instrução livre) |

Quando o limite de novas pesquisas do turno acaba (`HITL_MAX_RETRIES`, padrão 1), a opção `retry` e a instrução
livre somem e a recomendação passa a ser entregar.

**Quem vê o payload.** Ele não é restrito ao revisor: vai no evento `human_review_required` do SSE de quem fez a
pergunta e é lido sem token em `GET /multi-agent/threads/{id}/review` (no Agent Server, o dono da thread lê o estado).
A revisão controla o que é **entregue e registrado** como resposta, mas o solicitante já viu a proposta, inclusive
uma que o revisor depois rejeita. Aberto desde a revisão de 2026-12-17
([code-review-2026-12-17.md](code-review-2026-12-17.md)).

## 3. Decisões

`HumanDecision`: `review_id`, `option_id` (opção de `review_question`) ou `action ∈ {approve, reject, edit, retry}`
(contrato anterior, ainda aceito pela avaliação e pelo smoke), `instruction` (obrigatória na opção `instruction`),
`reviewer_id` (preenchido pelo servidor a partir do token), `edited_answer` (obrigatório em `edit`), `comment`. Com
`option_id` e `action` juntos, os dois precisam concordar; opção inexistente ou ação fora de `allowed_actions` → a
API responde 409 `review_mismatch` e o nó mantém a pausa.

| Ação | Efeito |
|---|---|
| `approve` | entrega a resposta proposta. Se havia motivos de escalonamento, acrescenta "Aviso: resposta aprovada por revisor humano apesar de: ...". |
| `reject` | entrega o texto fixo de rejeição; nenhuma análise é entregue; `CryptoReport.status = UNAVAILABLE`. |
| `retry` | nova pesquisa com a instrução da opção (ou a escrita pelo revisor). Rota delegada: nova tentativa da mesma tarefa, com a instrução no bloco de revisão (dado não confiável); `stale`, `research_failed` e `injection_evidence` começam sem a evidência anterior. Rota direta: o turno passa para os especialistas e a instrução vai no contexto da conversa, nunca nas restrições do supervisor. O resultado volta a `human_review`: no modo `on_risk`, sai sem nova pausa se vier completo e verificado. A decisão anterior fica em `review.earlier` e no `decision_summary`. |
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
