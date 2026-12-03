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

- Código: [app/graph/](../../app/graph/).
- Evidências das execuções reais: [docs/evidence/langgraph/](../evidence/langgraph/).
- Relatório final (Etapa 8): `docs/projeto-2-langgraph/final-report.md` + PDF, capítulos em
  `Report/projeto-2-langgraph/relatorio-final/`.
