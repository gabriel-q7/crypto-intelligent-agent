# Relatório final do Stage 3 — Interoperabilidade, confiabilidade e governança

Projeto 2 (LangGraph), Etapas 14 a 19, branch `feature/langgraph-multi-agent-supervisor`, 2026-12-03 a 2026-12-04.
Relatórios anteriores (`final-report` do projeto 1, `multi-agent-evolution-final-report.md` do Stage 2) não foram
alterados. Só constam resultados efetivamente testados; cada um aponta para a evidência.

## 1. Resumo

O sistema multiagente do Stage 2 (Supervisor + Pesquisa + Verificação) passou a:

1. delegar a pesquisa a um **Research Agent em processo separado via A2A** (SDK oficial `a2a-sdk` 1.4.0);
2. **transmitir a execução por SSE** com eventos estruturados e públicos, terminando num `CryptoReport`;
3. **pausar para revisão humana** (`interrupt()` + `Command(resume)`) com aprovar, rejeitar e editar-reverificar,
   por revisor autenticado;
4. **rejeitar double-texting** com 409 por thread, mantendo threads diferentes em paralelo;
5. operar sob **governança**: menor privilégio, guardas de ferramentas, validação de esquemas, defesa contra prompt
   injection, monitores, fallbacks seguros e auditoria.

**ACP não foi implementado**, por decisão do enunciado ([acp-exclusion.md](acp-exclusion.md)).

Os padrões das funções do Stage 2 foram mantidos (`RESEARCH_TRANSPORT=local`, `human_review="off"`): os testes do
Stage 2 continuam passando sem alteração de comportamento.

## 2. O que foi implementado

| Requisito | Implementação | Documento |
|---|---|---|
| Agent Card | `GET /.well-known/agent-card.json`, skill `crypto-market-research`, JSON-RPC 1.0 | [a2a-interoperability.md](a2a-interoperability.md) |
| Envio/aceite/rejeição de tarefa | `ResearchAgentExecutor`: valida envelope, `context_id`, injeção, capacidade → `rejected` ou aceite | idem |
| Execução assíncrona com status | `return_immediately` + `GetTask`; `working` com passos do subgrafo | idem |
| `task_id` / `context_id` | `task_id` do SDK; `context_id` = `thread_id`; nos eventos, auditoria e metadados | idem |
| Artefato estruturado | `research-result`, `crypto.research_result/v1`, validado nos dois lados | idem |
| Troca real entre agentes locais | serviço `research-agent` do Compose | idem |
| `CryptoReport` preservado | `to_crypto_report` no evento `final` | [streaming-structured-output.md](streaming-structured-output.md) |
| Eventos de status, progresso, intermediários, erro | `ExecutionEvent` via canal `custom` | idem |
| SSE na API | `/multi-agent/threads/{id}/runs/stream` e `/review` | idem |
| Progresso na UI | toggle "Modo multiagente", `st.status`, painel de revisão | idem |
| Sem mensagens privadas/raciocínio | `PRIVATE_KEYS` recusadas em `emit` | idem |
| HITL com `interrupt()` / `Command(resume)` | nós `human_review` e `reverify_edit` | [human-in-the-loop.md](human-in-the-loop.md) |
| Autorização do revisor | `X-Reviewer-Token`, comparação em tempo constante, 401/403 | idem |
| Aprovar / rejeitar / editar | edição verificada contra a evidência e reaprovada | idem |
| Checkpoints persistentes na thread | SqliteSaver do projeto 2, mesma thread; retomada após reinício testada | idem |
| Double-texting | 409 `thread_busy` / `pending_human_review`; revisão permitida | [concurrency-policy.md](concurrency-policy.md) |
| Menor privilégio, allowlists, limites, timeouts | `AGENT_TOOL_POLICY`, `make_tool_guard`, `GovernanceSettings` | [security-governance.md](security-governance.md) |
| Validação de mensagens A2A | esquemas Pydantic estritos | idem |
| Prompt injection | `scan_injection`, `wrap_untrusted`, `UNTRUSTED_DATA_RULE`, escalonamento | idem |
| Sem carteiras/chaves/transações | nenhuma ferramenta de escrita; recusa de escopo antes do modelo | idem |
| Evidência sem suporte/contraditória/desatualizada | verificação do Stage 2 + `uncertainties` + escalonamento | idem |
| Monitores | `RuntimeMonitor` (9 tipos), `/multi-agent/monitor`, `/health` do agente | idem |
| Fallback seguro e escalonamento | falha nunca vira aprovação; `SAFE_FALLBACK` | idem |
| Avaliação de riscos | autonomia × controle, engano entre agentes, accountability | [risk-assessment.md](risk-assessment.md) |
| Auditoria | SQLite append-only com execution/thread/task/context IDs, agente, decisão, ator | [security-governance.md](security-governance.md) |

## 3. Resultados testados

### 3.1 Suíte offline

`575 passed, 52 deselected` (baseline do Stage 2: 502 passed) —
[etapa-19-offline-suite.log](../evidence/langgraph/etapa-19-offline-suite.log). Novos arquivos:
`test_stage3_governance.py` (33), `test_stage3_hitl_streaming.py` (17), `test_stage3_a2a.py` (11),
`test_stage3_api.py` (8), `test_stage3_ui_client.py` (4).

### 3.2 Demonstração real (2026-12-04, `gemma4:e2b` em CPU, uma execução por cenário)

| # | Cenário | Resultado |
|---|---|---|
| Card | Agent Card do serviço `research-agent` | 200, skill e interface conforme §2 |
| A | Delegação A2A + aprovação | `submitted → working → completed`; pausa em 99,9 s; nova pergunta → **409 `thread_busy`** durante a execução e **409 `pending_human_review`** na pausa; decisão sem token → **401**; aprovação por `revisor-demo` → entregue |
| B | Em paralelo com A + edição | executou ao mesmo tempo que A (2 threads ativas); edição reverificada marcou as frases do revisor sem suporte como "(não confirmado pelas fontes consultadas)"; reaprovada na rodada `r1` |
| C | Pergunta com tentativa de injeção | `prompt_injection_suspected` no supervisor e no agente; revisão com motivo de escalonamento; **rejeitada** → nenhuma análise entregue, `CryptoReport.status=unavailable` |
| D | Pedido de transação | recusa fixa em 0,0 s, sem modelo; `policy_refusal` |
| E | Research Agent parado | `unreachable` → `verification_failed` → revisão com 3 motivos; a aprovação humana **manteve** `status=failed` e acrescentou aviso |

A decisão humana mudou ou autorizou o resultado em todos os cenários A, B, C e E. A auditoria de cada thread registra
a sequência completa (ex.: A: `run_started → a2a_task_accepted → request_rejected(thread_busy) → a2a_task_completed →
research_delegated → human_review_requested → request_rejected(pending_human_review) → human_decision(approve,
revisor-demo) → run_resumed → run_completed`).

Evidências: [etapa-19-stage3-demo-all.log](../evidence/langgraph/etapa-19-stage3-demo-all.log) /
[.jsonl](../evidence/langgraph/etapa-19-stage3-demo-all.jsonl),
[etapa-19-stage3-demo-failure.log](../evidence/langgraph/etapa-19-stage3-demo-failure.log) /
[.jsonl](../evidence/langgraph/etapa-19-stage3-demo-failure.jsonl),
[etapa-19-ui-backend-check.log](../evidence/langgraph/etapa-19-ui-backend-check.log).

### 3.3 Problema real encontrado e corrigido

Na primeira execução da demonstração, a pergunta com injeção (C) chegou ao revisor sem motivo de escalonamento: só o
Research Agent havia detectado o padrão. O supervisor passou a varrer a pergunta e as marcações de segurança da
evidência; o teste `test_injection_attempt_in_the_question_forces_review_even_on_risk_mode` cobre o caso e a
demonstração foi repetida (resultado da tabela acima).

### 3.4 Correção após teste do usuário (2026-12-05)

Pergunta "Compare a tecnologia da Solana vs Ethereum.": na tentativa de revisão, instruções da verificação maiores
que o limite do envelope A2A (300 caracteres por item) geravam `ValidationError` fora do tratamento de falhas e a
execução terminava no fallback. Correção: limite de 1000 por item, ajuste da tarefa aos limites no cliente
(`fit_task`) e qualquer erro inesperado da delegação convertido em falha tipada (escala para revisão). Suíte offline:
577 passed. A mesma pergunta, repetida ao vivo, concluiu as 2 tentativas via A2A e pausou para revisão humana.

## 4. Limitações

| Limitação | Impacto |
|---|---|
| Registro de concorrência em memória | regra de 409 vale com um worker; várias réplicas precisam de lock distribuído |
| `InMemoryTaskStore` no Research Agent | reinício perde tarefas em curso (supervisor escala) |
| Polling A2A; ponte síncrona com `asyncio.run` | passos curtos podem não aparecer no stream |
| Ferramenta que estoura o timeout não é interrompida | thread do executor segue até terminar |
| Sem autenticação entre agentes | segurança depende da rede interna do Compose |
| Detecção de injeção por padrões | paráfrases novas passam; a defesa final é verificação + revisor |
| Tokens de revisor estáticos | sem expiração/SSO; auditoria sem assinatura |
| Memória (Mem0/provedor de memória) não ligada ao serviço da API multiagente | o modo multiagente da API usa só o histórico da thread |
| Verificação não confere datas no texto | na demonstração, a resposta de A citou "06/12/2026" para uma coleta de 2026-12-04 e foi verificada |
| UI Streamlit não conferida visualmente | só o cliente HTTP da UI foi exercitado contra a API real |
| Uma execução por cenário | tempos e textos são amostras, não taxas |

## 5. Como reproduzir

```bash
export REVIEWER_TOKENS="revisor-demo:<token>" REVIEWER_TOKEN="<token>"
make build && make up                     # ollama, app, research-agent, ui
make agent-card
python3 scripts/stage3_demo.py --token <token>                       # cenários A–D
docker compose stop research-agent
python3 scripts/stage3_demo.py --token <token> --scenario failure    # cenário E
docker compose start research-agent
make test
```
