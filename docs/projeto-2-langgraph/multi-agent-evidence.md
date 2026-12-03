# Evidências do Stage 2 (multiagente)

Índice do que sustenta cada afirmação de resultado do Stage 2. Todos os arquivos estão em
[docs/evidence/langgraph/](../evidence/langgraph/). Ambiente: Docker Compose, CPU, Ollama `gemma4:e2b`
(`OLLAMA_NUM_CTX=8192`), langgraph 1.2.20, langchain-core 1.7.6; datas em UTC.

## Testes offline

| Evidência | Conteúdo |
|---|---|
| Baseline (2026-11-28, antes do Stage 2) | `pytest -q` → 469 passed, 45 deselected ([Etapa 9](../../Report/projeto-2-langgraph/etapa-09-stage2-avaliacao-e-branch.md)) |
| [etapa-12-offline-suite.log](../evidence/langgraph/etapa-12-offline-suite.log) | Suíte final: **502 passed**, 52 deselected (33 novos em `tests/unit/test_multi_agent.py`; 7 novos de integração desmarcados por padrão) |
| [tests/unit/test_multi_agent.py](../../tests/unit/test_multi_agent.py) | Roteamento, especialistas, contratos, protocolo, limite de revisão, estado privado, persistência/threads, configuração B, compatibilidade da API |

Requisitos de teste do enunciado → testes:

| Requisito | Testes |
|---|---|
| Roteamento e delegação | `test_supervisor_routes_simple_requests_to_the_single_agent`, `test_routing_can_be_forced_for_the_evaluation_configurations`, `test_simple_request_goes_to_the_existing_single_agent_graph` |
| Saídas de pesquisa e verificação | `test_research_returns_structured_findings_evidence_and_sources`, `test_research_reports_uncertainties_and_missing_information`, `test_tool_calls_written_as_text_become_a_gap_not_a_finding`, `test_verification_*` (6) |
| Comunicação estruturada | `test_delegation_verification_and_one_revision_change_the_final_answer` (sequência e numeração do protocolo), contratos validados em todo `run_research`/`run_verification` |
| Limite de revisão | `test_revision_limit_is_one_and_unresolved_issues_are_communicated`, `test_max_revisions_is_validated`, `test_graph_settings_reject_more_than_one_revision` |
| Isolamento do estado privado | `test_research_keeps_retrieval_context_private`, `test_shared_state_has_no_private_specialist_history` |
| Persistência do pai e isolamento de threads | `test_parent_checkpoint_persists_conversation_per_thread` |
| Regressões agente único / ReAct | Os 469 testes anteriores (inclui `test_graph_react.py`, `test_graph_tools_evidence.py`, `test_graph_persistence.py`, `test_graph_reflexion.py`, `test_react_agent.py`) passam sem alteração |
| Compatibilidade da API | `test_api_routes_and_agent_reply_schema_are_unchanged` + suíte de API do projeto 1 |

## Execuções reais

| Arquivo | Quando | Conteúdo |
|---|---|---|
| [etapa-12-multi-agent-eval.jsonl](../evidence/langgraph/etapa-12-multi-agent-eval.jsonl) / [.log](../evidence/langgraph/etapa-12-multi-agent-eval.log) | 2026-11-29 00:42–01:02 | **Avaliação final A/B/C** (v2): 6 perguntas + caso controlado, 21 linhas (resposta, ferramentas, juiz, escores, protocolo, tentativas, relatórios). 7 passed, 1.179 s |
| [etapa-12-multi-agent-eval-v1.jsonl](../evidence/langgraph/etapa-12-multi-agent-eval-v1.jsonl) / [.log](../evidence/langgraph/etapa-12-multi-agent-eval-v1.log) | 2026-11-29 00:20–00:36 | 1ª execução: pesquisa escreveu chamadas de ferramenta como texto em 5 de 6 perguntas (registro do problema) |
| [etapa-12-research-prompt-probe.jsonl](../evidence/langgraph/etapa-12-research-prompt-probe.jsonl) | 2026-11-29 ~00:38 | Pesquisa isolada após mover a tarefa para o prompt do sistema: 1 de 3 com tool calling (correção insuficiente) |
| [etapa-12-research-prompt-variants.jsonl](../evidence/langgraph/etapa-12-research-prompt-variants.jsonl) | 2026-11-29 ~00:40 | 1ª chamada do modelo com variantes do prompt: papel completo 0/8 tool calls; sem o papel 8/8; linha "uma por linha" isolada 0/2; demais frases do papel 2/2 cada |
| [etapa-12-langsmith-injected-wrong-price-C.txt](../evidence/langgraph/etapa-12-langsmith-injected-wrong-price-C.txt) / [.json](../evidence/langgraph/etapa-12-langsmith-injected-wrong-price-C.json) | trace de 2026-11-29 01:02 | Árvore de 65 spans exportada do LangSmith (sem entradas/saídas): `multi_agent_supervisor` → `plan` → `research`/`research_agent` (attempt=1) → `verification`/`verification_agent` → `review` → `request_revision` → `research_agent` (attempt=2) → `verification_agent` → `review` → `compose` → `finalize` |

## Trace multiagente (LangSmith)

Gerado por `scripts/langsmith_multi_agent_trace.py injected-wrong-price C` a partir do projeto
`crypto-intelligence-agent`. Mostra delegação, execução dos especialistas, verificação, revisão e composição:

```text
multi_agent_supervisor [chain] 24.73s
  plan → route_after_plan
  manage_history, assign_research
  research → research_agent (agent=research attempt=1): receive_task, prefetch, researcher, tools/get_market_data, collect_evidence, compile_findings
  verification (5.75s) → verification_agent (attempt=1): receive_findings, check_claims → verification.verify → verification.logic → ChatOllama, assess_evidence, compose_report
  review → route_after_review
  request_revision
  research (17.48s) → research_agent (attempt=2): researcher → ChatOllama 11.84s, tools/get_market_data, researcher → ChatOllama 5.50s, ...
  verification (1.33s) → verification_agent (attempt=2)
  review, compose, finalize
```

No attempt=1 o `researcher` não tem span `ChatOllama`: a 1ª resposta é a roteirizada do caso controlado (dublê
fora do LangChain). Sem `LANGSMITH_TRACING`, as mesmas execuções rodam localmente e o registro `protocol` de cada
linha do JSONL traz a sequência de mensagens.

## Como reproduzir

```bash
docker compose run --rm --no-deps -v "$PWD":/app app pytest -q                                   # offline
docker compose run --rm -v "$PWD":/app app pytest -m "integration or network" \
    tests/integration/test_multi_agent_live.py -v -s                                            # A/B/C real (~20 min em CPU)
docker compose run --rm --no-deps -v "$PWD":/app app python scripts/langsmith_multi_agent_trace.py injected-wrong-price C
```
