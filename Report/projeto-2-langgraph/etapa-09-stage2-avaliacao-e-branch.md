# Etapa 9 — Stage 2 (multiagente): avaliação do ponto de partida e branch

| | |
|---|---|
| **Período** | 2026-11-28 a 2026-11-28 |
| **Status** | Concluída |
| **Ambiente** | Docker Compose, CPU (sem GPU); Ollama `gemma4:e2b`, `OLLAMA_NUM_CTX=8192`; Python 3.12 no container |
| **Versões** | langgraph 1.2.20, langgraph-prebuilt 1.1.1, langgraph-checkpoint 4.3.1, langgraph-checkpoint-sqlite 3.1.3, langchain-core 1.7.6 |

## 0. Ponto de partida (Git)

| | |
|---|---|
| Branch de origem | `feature/langgraph-stategraph-agent` (2 commits à frente do remoto, árvore limpa) |
| Commit de partida | `667742c` ("improve reports separation") |
| Branch nova | `feature/langgraph-multi-agent-supervisor`, criada a partir de `667742c` e publicada em `origin` |
| Baseline de testes | `docker compose run --rm --no-deps -v "$PWD":/app app pytest -q` → **469 passed**, 45 deselected (29,95 s) |

A base é o último estado do projeto 2 (Etapas 0 a 5), não `main`: o Stage 2 continua sobre o `StateGraph`, o
checkpointer e o Reflexion já implementados.

## 1. Objetivo

Evoluir o agente para uma arquitetura hierárquica com supervisor e dois especialistas (pesquisa e verificação) em
subgrafos LangGraph, com contratos estruturados, fronteira de estado compartilhado × privado e no máximo uma
revisão, preservando o agente único, a persistência, a API e o Streamlit; comparar LangGraph com AutoGen; avaliar o
impacto da coordenação em três configurações.

## 2. Onde o Stage 2 entra no projeto 2

Decisão do usuário (2026-11-28): o Stage 2 **continua o projeto 2** como novas etapas, no mesmo diário e na mesma
pasta de docs.

| Etapa | Tema |
|---|---|
| 9 | Avaliação do ponto de partida e branch (este documento) |
| 10 | Agentes especialistas: pesquisa e verificação |
| 11 | Supervisor, protocolo de cooperação e estado compartilhado × privado |
| 12 | Avaliação do impacto da coordenação (A/B/C) e traces |
| 13 | Documentação, comparação de orquestradores e relatório final do Stage 2 |

As Etapas 6 a 8 do plano original (avaliação ReAct × Reflexion, integração na aplicação, relatório final do projeto
2) continuam pendentes e fora deste escopo.

**Caminhos de documentação adaptados ao repositório** (o enunciado usa `docs/multi-agent-*.md` e `reports/`):

| Enunciado | Neste repositório | Motivo |
|---|---|---|
| `docs/multi-agent-architecture.md` etc. | `docs/projeto-2-langgraph/multi-agent-*.md`, `agent-cooperation-protocol.md` | Convenção do projeto 2 |
| `docs/orchestrator-comparison.md` | `docs/projeto-2-langgraph/orchestrator-comparison-autogen.md` | O caminho do enunciado já é um documento do projeto 1 (LangChain × LangGraph × LlamaIndex) e não pode ser sobrescrito |
| `reports/multi-agent-evolution-final-report.md` | `docs/projeto-2-langgraph/multi-agent-evolution-final-report.md` | Relatórios finais do projeto 2 ficam em `docs/projeto-2-langgraph/`; `reports/langgraph-evolution-final-report.md` não existe (o relatório final do projeto 2 é a Etapa 8, pendente) |

## 3. Componentes reaproveitáveis identificados

| Componente | Onde | Uso no Stage 2 |
|---|---|---|
| Laço ReAct (`make_agent_node`, `ToolNode` + `tools_condition`, `timed_tool_call`, `tool_error_observation`) | `app/graph/nodes.py`, `builder.py`, `routing.py` | Núcleo do agente de pesquisa |
| `collect_evidence`, `make_prefetch_node` | `app/graph/nodes.py` | Evidência e pré-consulta de comparações na pesquisa |
| 9 ferramentas estruturadas (CoinPaprika, Text-to-Query/SQLite, Retrieval Agent/Chroma com Query Rewriting, cálculo) | `app/integrated/tools.py` via `AppContainer` | Ferramentas da pesquisa, sem cópia |
| `VerificationService` (afirmações, NLI local, coerência, agregação) | `app/verification/` | Núcleo do agente de verificação |
| Regras de falha do agente (`agent_failure_instructions`), `cautious_answer`, `deliverable_answer`, `STATUS_RANK` | `app/integrated/service.py`, `app/verification/policy.py`, `app/graph/reflexion.py` | Lacunas, resposta cautelosa e escolha da melhor tentativa |
| `make_history_node` + `MemoryProvider` (resumo + Mem0) | `app/graph/nodes.py`, `app/graph/memory.py` | Contexto da conversa no supervisor |
| `open_checkpointer`, `thread_id_for` | `app/graph/checkpointer.py` | Persistência do supervisor (`<sessão>:multi_agent`) |
| Grafo ReAct completo | `build_react_graph` | Caminho simples do supervisor (sem mudança) |
| Dublês (`ScriptedToolChat`, `ScriptedVerifier`, observações de exemplo) | `tests/unit/phase5_fakes.py`, `test_graph_tools_evidence.py` | Testes offline do Stage 2 |
| Avaliadores determinísticos (`groundedness`, `tool_selection`, `required_tools`) | `app/evaluation/evaluators.py` | Avaliação A/B/C |

LangSmith: os grafos já emitem traces pelos callbacks LangChain quando `LANGSMITH_TRACING=true` (sem `@traceable`
em `app/graph/`). O grafo não está ligado à API (Etapa 7 pendente), então "preservar a API" significa não mudar rotas
nem esquemas.

## 4. Decisões técnicas

| Decisão | Alternativas | Motivo |
|---|---|---|
| Código em `app/graph/multi_agent/` (módulos `contracts`, `research`, `verification`, `supervisor`, `run`) | `app/agents/langgraph/{supervisor,specialists,contracts}` do enunciado | O código LangGraph do projeto 2 já está em `app/graph/`; um módulo por componente basta |
| Branch a partir de `667742c` | A partir de `origin/master`/`main` (regra geral do usuário para trabalho novo) | O enunciado manda continuar da última implementação LangGraph, que só existe nesta branch |

## 5. Pendências para a Etapa 10

Implementar e testar o agente de pesquisa e o de verificação como subgrafos com contratos.
