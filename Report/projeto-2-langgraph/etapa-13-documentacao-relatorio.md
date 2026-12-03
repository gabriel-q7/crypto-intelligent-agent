# Etapa 13 — Documentação e relatório final do Stage 2

| | |
|---|---|
| **Período** | 2026-11-29 a 2026-11-29 (UTC) |
| **Status** | Concluída |
| **Ambiente** | — (documentação) |

## 1. Objetivo

Documentar o sistema multiagente como ele ficou, registrar a comparação LangGraph × AutoGen e fechar o relatório
final do Stage 2 com os resultados reais da Etapa 12.

## 2. Entregas

| Documento | Conteúdo |
|---|---|
| [multi-agent-architecture.md](../../docs/projeto-2-langgraph/multi-agent-architecture.md) | Grafos, nós, estado compartilhado × privado, persistência, observabilidade, configuração, uso |
| [agent-cooperation-protocol.md](../../docs/projeto-2-langgraph/agent-cooperation-protocol.md) | Contratos, sequência, decisão de revisão, registro do protocolo, o que não circula |
| [orchestrator-comparison-autogen.md](../../docs/projeto-2-langgraph/orchestrator-comparison-autogen.md) | LangGraph × AutoGen (Group Chat, SelectorGroupChat), justificativa |
| [multi-agent-evaluation.md](../../docs/projeto-2-langgraph/multi-agent-evaluation.md) | Método, métricas, resultados A/B/C, caso controlado, v1, limitações |
| [multi-agent-evidence.md](../../docs/projeto-2-langgraph/multi-agent-evidence.md) | Índice de testes, execuções, sondas e trace |
| [multi-agent-evolution-final-report.md](../../docs/projeto-2-langgraph/multi-agent-evolution-final-report.md) | Relatório final do Stage 2 |
| `README.md`, `Report/README.md`, índices do projeto 2, `.env.example` | Visão geral do Stage 2, comandos de teste, novas variáveis |

Caminhos adaptados ao repositório (decisão registrada na Etapa 9): `docs/projeto-2-langgraph/` em vez de `docs/` e
`reports/`; comparação com AutoGen em arquivo próprio porque `docs/orchestrator-comparison.md` é do projeto 1.

## 3. Decisões técnicas

| Decisão | Motivo |
|---|---|
| Afirmações sobre o AutoGen restritas ao que foi conferido (README oficial, guia de migração) ou é estável na documentação AgentChat | Evitar descrever um framework externo de memória |
| Relatório apresenta o resultado desfavorável (C não supera A em fundamentação) com o mesmo destaque do favorável | Convenção do projeto: nenhum ganho sem evidência |

## 4. Pendências

- Projeto 2: Etapas 6 (ReAct × Reflexion), 7 (arquitetura selecionável na API/Streamlit) e 8 (relatório final do
  projeto 2) seguem pendentes.
- Stage 2: repetição da avaliação para taxa; avaliador de fundamentação com `get_price_history`.
