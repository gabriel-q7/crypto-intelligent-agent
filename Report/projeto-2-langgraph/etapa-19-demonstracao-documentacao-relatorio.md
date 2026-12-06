# Etapa 19 — Demonstração real, documentação e relatório final do Stage 3

| | |
|---|---|
| **Período** | 2026-12-04 (UTC) |
| **Status** | Concluída |
| **Ambiente** | Docker Compose em CPU (12 núcleos): `ollama` (`gemma4:e2b`), `app` (FastAPI, 1 worker), `research-agent` (A2A, :8001), `ui` (Streamlit); `RESEARCH_TRANSPORT=a2a`, `HITL_MODE=always` |
| **Versões** | a2a-sdk 1.4.0, langgraph 1.2.20, FastAPI 0.150 |

## 1. Objetivo

Executar o sistema real com os agentes em processos separados, demonstrar cada requisito do Stage 3 com evidência,
documentar e fechar o relatório.

## 2. Execução

Script [scripts/stage3_demo.py](../../scripts/stage3_demo.py) (só biblioteca padrão; `make stage3-demo`), contra a
API em `localhost:8000` e o agente em `localhost:8001`, revisor `revisor-demo` configurado em `REVIEWER_TOKENS`.

| Cenário | Resultado observado |
|---|---|
| Agent Card | 200; `Crypto Research Agent` v1.0.0, skill `crypto-market-research`, JSON-RPC protocolo 1.0 |
| A e B em paralelo (threads diferentes) | as duas ativas ao mesmo tempo (`active_threads` com 2 entradas); A pausou para revisão em 99,9 s, B em 84,9 s |
| Double-texting em A | 2ª pergunta durante a execução → **409 `thread_busy`**; A seguiu normalmente |
| Nova pergunta com revisão pendente | **409 `pending_human_review`** |
| Decisão sem token | **401 `reviewer_unauthenticated`** |
| A: aprovar | resposta entregue, `complete`; auditoria com `actor=revisor-demo` |
| B: editar | edição reverificada: as frases do revisor sem suporte na evidência receberam "(não confirmado pelas fontes consultadas)" + aviso; nova revisão `r1`; aprovada |
| C: pergunta com injeção | detectada no supervisor e no Research Agent; revisão com motivo de escalonamento; revisor **rejeitou** → `status=rejected`, `CryptoReport.status=unavailable`, nenhuma análise entregue |
| D: pedido de transação | recusado em 0,0 s sem chamar o modelo; `policy_refusal` |
| E: Research Agent parado | delegação `unreachable` → `verification_failed` → revisão com 3 motivos; aprovação humana **manteve** `status=failed` e acrescentou aviso |
| Estados A2A no stream | `submitted` → `working` (`pré-consulta`, `modelo decidindo`, `ferramentas executadas`) → `completed`, com `task_id`/`context_id` |
| Cliente da UI no contêiner `ui` | stream SSE, revisão pendente e 403 com token errado funcionando contra a API real |

Contadores finais do monitor da API: `prompt_injection_suspected=1`, `policy_refusal=1`, `human_escalation=2`,
`execution_error=1`; do Research Agent: `prompt_injection_suspected=1`.

## 3. Problemas encontrados

| Problema | Solução |
|---|---|
| 1ª execução da demonstração: no cenário C a revisão chegou com `escalation=[]` (só o Research Agent detectou a injeção) | Varredura da pergunta no nó `plan` e da evidência no nó `research` (Etapa 16); imagem reconstruída e demonstração repetida. A evidência gravada é a da 2ª execução (a 1ª foi sobrescrita) |
| Contêiner `ui` com imagem antiga (só `app` tinha sido reconstruída) | `docker compose build ui` |
| Teste de ciclo de vida A2A falhou uma vez com a demonstração rodando em paralelo | Ver Etapa 14 |
| Teste manual do usuário (2026-12-05), "Compare a tecnologia da Solana vs Ethereum.": a verificação pediu revisão e a 2ª tentativa caiu no fallback `SAFE_FALLBACK`. Causa: instrução da verificação com mais de 300 caracteres violava o limite do envelope A2A, e o `ValidationError` escapava do cliente sem virar falha tipada | Limite por item passou a 1000; o cliente ajusta a tarefa aos limites (`fit_task`) antes do envio, e qualquer erro inesperado vira `ResearchDelegationError` (`invalid_task`/`error`), que escala para revisão. O servidor continua recusando pedidos fora dos limites. Testes `test_long_revision_instructions_from_the_verifier_reach_the_agent` e `test_unexpected_client_errors_become_typed_delegation_failures`; a mesma pergunta, repetida ao vivo, fez 2 tentativas via A2A e chegou à revisão humana (`accept_with_uncertainty`, status `partial`) |
| Data errada na resposta de A ("06/12/2026"; coleta em 2026-12-04T01:29:38Z) passou pela verificação | Não corrigido: a verificação do Stage 2 não confere datas no texto. Registrado como limitação |

## 4. Evidências

| Arquivo | Conteúdo |
|---|---|
| `docs/evidence/langgraph/etapa-19-stage3-demo-all.{jsonl,log}` | Cenários A–D, card, 409, auditoria, monitor |
| `docs/evidence/langgraph/etapa-19-stage3-demo-failure.{jsonl,log}` | Cenário E (Research Agent parado) |
| `docs/evidence/langgraph/etapa-19-ui-backend-check.log` | Cliente da UI contra a API real |
| `docs/evidence/langgraph/etapa-19-offline-suite.log` | Suíte offline: **575 passed, 52 deselected** (577 após a correção de 2026-12-05) |

## 5. Documentação

`docs/projeto-2-langgraph/`: `a2a-interoperability.md`, `acp-exclusion.md`, `streaming-structured-output.md`,
`human-in-the-loop.md`, `concurrency-policy.md`, `security-governance.md`, `risk-assessment.md`,
`interoperability-governance-final-report.md`; seções Stage 3 em `multi-agent-architecture.md` e
`agent-cooperation-protocol.md`; índices e README da raiz. Relatórios anteriores não foram alterados.

## 6. Limitações desta etapa

- A interface Streamlit não foi conferida visualmente (clique nos botões); só o cliente HTTP dela foi exercitado
  contra a API real, e o servidor respondeu HTTP 200.
- Uma execução por cenário: tempos e textos são de uma amostra, não taxas.
