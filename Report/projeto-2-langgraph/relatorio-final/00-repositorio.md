# Repositório do código {.unnumbered}

Todo o código deste trabalho está no GitHub, na branch `feature/langgraph-multi-agent-supervisor`:

**<https://github.com/gabriel-q7/crypto-intelligent-agent/tree/feature/langgraph-multi-agent-supervisor>**

| Diretório | Conteúdo |
|------------------------------|----------------------------------------------------------------|
| `app/graph/` | Grafos LangGraph: ReAct, Reflexion, checkpointer e gestão do histórico |
| `app/graph/multi_agent/` | Supervisor, agentes de pesquisa e verificação, contratos, revisão humana |
| `app/a2a/` | Research Agent como serviço A2A: Agent Card, servidor e cliente |
| `app/governance/` | Políticas de ferramentas, defesa contra injeção, monitores, auditoria, concorrência |
| `app/platform/` | Implantação no LangGraph Agent Server: fábrica do grafo, assistants, autorização |
| `app/observability/` | Convenções de rastreamento no LangSmith |
| `app/evaluation/`, `evaluation/` | Avaliadores e datasets versionados |
| `ui/` | Interface Streamlit, sobre a API ou sobre o Agent Server |
| `tests/` | Testes offline (`tests/unit`) e com serviços reais (`tests/integration`) |
| `docs/projeto-2-langgraph/` | Documentação de referência do projeto 2 |
| `docs/evidence/langgraph/` | Evidências brutas: logs, JSONL, traces exportados e avaliações |
| `Report/projeto-2-langgraph/` | Diário técnico por etapa e capítulos deste relatório |

Tudo roda localmente com Docker Compose (`make up` para a API; `make platform-up` para o Agent Server). Este relatório é gerado com `make report-p2`, que antes confere os números citados contra os arquivos de evidência.

O projeto parte do código do **projeto 1** (Fases 1 a 5, LangChain), que tem relatório próprio (`docs/final-report.md`) e não foi alterado.
