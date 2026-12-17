# Projeto 2 — documentação de referência (LangGraph)

Referência do sistema do **projeto 2** como ele é agora. A narrativa do que aconteceu em cada etapa fica no diário
([Report/projeto-2-langgraph/](../../Report/projeto-2-langgraph/)); a documentação do projeto 1 fica na raiz de
[docs/](../).

| Documento | Assunto | Etapa |
|---|---|---|
| [langgraph-architecture.md](langgraph-architecture.md) | Classificação da arquitetura anterior, grafo ReAct, estado, nós, roteamento, tool calling do Ollama | 0 a 5 |
| [langgraph-persistence.md](langgraph-persistence.md) | Checkpointer SQLite, threads, retomada, divisão de responsabilidades com o SQLite de conversas | 3 |
| [langgraph-memory-management.md](langgraph-memory-management.md) | Filtragem e recorte do histórico, resumo e Mem0, evidência alinhada ao contexto | 4 |
| [reasoning-strategies.md](reasoning-strategies.md) | ReAct × Reflexion: grafo, reflexão estruturada, fundamentação da crítica, política de iteração | 5 |
| [multi-agent-architecture.md](multi-agent-architecture.md) | Stage 2: supervisor hierárquico, agentes de pesquisa e verificação, estado compartilhado × privado, persistência | 9 a 11 |
| [agent-cooperation-protocol.md](agent-cooperation-protocol.md) | Stage 2: contratos e sequência de mensagens entre agentes, revisão limitada | 10 e 11 |
| [orchestrator-comparison-autogen.md](orchestrator-comparison-autogen.md) | Stage 2: LangGraph × AutoGen (Group Chat, SelectorGroupChat) e justificativa | 9 |
| [multi-agent-evaluation.md](multi-agent-evaluation.md) | Stage 2: método e resultados das configurações A/B/C | 12 |
| [multi-agent-evidence.md](multi-agent-evidence.md) | Stage 2: índice das evidências (logs, JSONL, traces, testes) | 12 |
| [multi-agent-evolution-final-report.md](multi-agent-evolution-final-report.md) | Stage 2: relatório final | 13 |
| [a2a-interoperability.md](a2a-interoperability.md) | Stage 3: Agent Card, mensagens, ciclo de vida da tarefa A2A, falhas | 14 |
| [acp-exclusion.md](acp-exclusion.md) | Stage 3: decisão de não implementar ACP | 14 |
| [streaming-structured-output.md](streaming-structured-output.md) | Stage 3: eventos de execução, SSE, `CryptoReport`, UI | 15 |
| [human-in-the-loop.md](human-in-the-loop.md) | Stage 3: `interrupt()`, aprovar/rejeitar/editar, autorização do revisor | 16 |
| [concurrency-policy.md](concurrency-policy.md) | Stage 3: double-texting (409) e threads concorrentes | 17 |
| [security-governance.md](security-governance.md) | Stage 3: menor privilégio, guardas, injeção, monitores, fallbacks, auditoria | 18 |
| [risk-assessment.md](risk-assessment.md) | Stage 3: autonomia × controle humano, engano entre agentes, accountability | 18 |
| [interoperability-governance-final-report.md](interoperability-governance-final-report.md) | Stage 3: relatório final | 19 |
| [deployment-agent-server.md](deployment-agent-server.md) | Stage 4: implantação no Agent Server, assistants, threads, runs, autorização | 20 |
| [../vector-store-decision.md](../vector-store-decision.md) (§10) | Stage 4: PostgreSQL + pgvector | 21 |
| [langsmith-observability.md](langsmith-observability.md) | Stage 4: convenções de rastreamento, trace distribuído pelo A2A, monitor | 22 e 24 |
| [multi-agent-evaluation-stage4.md](multi-agent-evaluation-stage4.md) | Stage 4: dataset, avaliadores em três granularidades, resultados | 23 |
| [production-incident.md](production-incident.md) | Stage 4: erro real encontrado nos traces, causa e correção | 24 |
| [production-evaluation-final-report.md](production-evaluation-final-report.md) | Stage 4: relatório final | 25 |
| [../../redteam/garak/README.md](../../redteam/garak/README.md) | Piloto de red team (prompt injection) e guardas do agente integrado | pós-Stage 4 |
| [code-review-2026-12-17.md](code-review-2026-12-17.md) | Revisão do código do projeto 2: defeitos abertos, por gravidade | pós-Stage 4 |

- Código: [app/graph/](../../app/graph/).
- Evidências das execuções reais: [docs/evidence/langgraph/](../evidence/langgraph/).
- Relatório consolidado do projeto 2: [final-report.md](final-report.md) + PDF, gerado por `make report-p2` a partir de
  `Report/projeto-2-langgraph/relatorio-final/`.
