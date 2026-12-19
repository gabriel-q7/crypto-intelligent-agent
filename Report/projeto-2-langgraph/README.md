# Projeto 2 — Crypto Intelligence Agent (LangGraph): diário técnico por etapa

Diário do **projeto 2**. Ele usa como base o código do projeto 1 (Fases 1 a 5, diário em
[../projeto-1-langchain/](../projeto-1-langchain/)) e não faz parte dele: o relatório do projeto 1
(`docs/final-report.md`) fica fechado e não é alterado. Índice dos dois projetos em [../README.md](../README.md).
Documentação de referência deste projeto em [docs/projeto-2-langgraph/](../../docs/projeto-2-langgraph/); evidências
em `docs/evidence/langgraph/`.

| | Projeto 1 (base) | Projeto 2 (este) |
|---|---|---|
| Escopo | Fases 1 a 5: chain, agente com ferramentas, memória, RAG, agente integrado (`create_agent`), verificação, avaliação | Fundação (Etapas 0–8): `StateGraph` explícito, `ToolNode` + `tools_condition`, checkpointer SQLite com `thread_id`, gestão de histórico, Reflexion; Stages 2–4: supervisor multiagente, A2A/HITL/governança, Agent Server/pgvector/LangSmith |
| Código | `app/` até o commit `0f9e5a6` (mantido como baseline) | Novos módulos sobre o mesmo `app/`, reaproveitando ferramentas, verificação e memória |
| Branch | `main` | `feature/langgraph-stategraph-agent` (Etapas 0–5); `feature/langgraph-multi-agent-supervisor` (Etapas 8–25) |
| Diário | `Report/projeto-1-langchain/fase-NN-*.md` | `Report/projeto-2-langgraph/etapa-NN-*.md` |
| Relatório final | `docs/final-report.md` | `docs/projeto-2-langgraph/final-report.md` (capítulos em `Report/projeto-2-langgraph/relatorio-final/`) |

## Etapas

| Etapa | Documento | Status |
|---|---|---|
| 0 — Avaliação do repositório-base e branch | [etapa-00-avaliacao-e-branch.md](etapa-00-avaliacao-e-branch.md) | Concluída em 2026-11-23 |
| 1 — StateGraph mínimo (agente, ToolNode, tools_condition) | [etapa-01-stategraph-minimo.md](etapa-01-stategraph-minimo.md) | Concluída em 2026-11-23 |
| 2 — Integração completa das ferramentas, evidência e verificação | [etapa-02-ferramentas-evidencia.md](etapa-02-ferramentas-evidencia.md) | Concluída em 2026-11-24 |
| 3 — Checkpointer persistente e threads | [etapa-03-checkpointer-threads.md](etapa-03-checkpointer-threads.md) | Concluída em 2026-11-24 |
| 4 — Gestão do histórico | [etapa-04-gestao-historico.md](etapa-04-gestao-historico.md) | Concluída em 2026-11-28 |
| 5 — Reflexion | [etapa-05-reflexion.md](etapa-05-reflexion.md) | Concluída em 2026-11-28 |
| 6 — Avaliação ReAct × Reflexion | — | Não realizada |
| 7 — Integração na aplicação | — | Parcial: o supervisor (com o ReAct) está na API, na interface e no Agent Server (Stages 3 e 4); o Reflexion não é selecionável |
| 8 — Documentação e relatório final | [etapa-08-relatorio-final.md](etapa-08-relatorio-final.md) | Concluída em 2026-12-16 a 17 (UTC), depois do Stage 4 |
| **Stage 2 — composição multiagente** (branch `feature/langgraph-multi-agent-supervisor`) | | |
| 9 — Avaliação do ponto de partida e branch | [etapa-09-stage2-avaliacao-e-branch.md](etapa-09-stage2-avaliacao-e-branch.md) | Concluída em 2026-11-28 |
| 10 — Agentes especialistas: pesquisa e verificação | [etapa-10-agentes-especialistas.md](etapa-10-agentes-especialistas.md) | Concluída em 2026-11-28 |
| 11 — Supervisor, protocolo e estado compartilhado × privado | [etapa-11-supervisor-protocolo.md](etapa-11-supervisor-protocolo.md) | Concluída em 2026-11-28 |
| 12 — Avaliação do impacto da coordenação (A/B/C) | [etapa-12-avaliacao-coordenacao.md](etapa-12-avaliacao-coordenacao.md) | Concluída em 2026-11-29 |
| 13 — Documentação e relatório final do Stage 2 | [etapa-13-documentacao-relatorio.md](etapa-13-documentacao-relatorio.md) | Concluída em 2026-11-29 |
| **Stage 3 — interoperabilidade, confiabilidade e governança** (mesma branch) | | |
| 14 — Research Agent como serviço A2A (e exclusão do ACP) | [etapa-14-a2a-research-agent.md](etapa-14-a2a-research-agent.md) | Concluída em 2026-12-04 |
| 15 — Eventos estruturados, SSE e `CryptoReport` | [etapa-15-streaming-saida-estruturada.md](etapa-15-streaming-saida-estruturada.md) | Concluída em 2026-12-04 |
| 16 — Human-in-the-loop | [etapa-16-human-in-the-loop.md](etapa-16-human-in-the-loop.md) | Concluída em 2026-12-04 |
| 17 — Concorrência e double-texting | [etapa-17-concorrencia-double-texting.md](etapa-17-concorrencia-double-texting.md) | Concluída em 2026-12-04 |
| 18 — Segurança, governança, monitores, auditoria e riscos | [etapa-18-seguranca-governanca-riscos.md](etapa-18-seguranca-governanca-riscos.md) | Concluída em 2026-12-04 |
| 19 — Demonstração real, documentação e relatório final do Stage 3 | [etapa-19-demonstracao-documentacao-relatorio.md](etapa-19-demonstracao-documentacao-relatorio.md) | Concluída em 2026-12-04 |
| **Stage 4 — produção, testes e monitoramento** (mesma branch) | | |
| 20 — LangGraph Agent Server | [etapa-20-agent-server.md](etapa-20-agent-server.md) | Concluída em 2026-12-06; correção de autorização em 2026-12-16 |
| 21 — PostgreSQL + pgvector | [etapa-21-postgres-pgvector.md](etapa-21-postgres-pgvector.md) | Concluída em 2026-12-06 |
| 22 — Instrumentação no LangSmith | [etapa-22-langsmith-instrumentacao.md](etapa-22-langsmith-instrumentacao.md) | Concluída em 2026-12-06 |
| 23 — Avaliação em três granularidades | [etapa-23-avaliacao-multiagente.md](etapa-23-avaliacao-multiagente.md) | Concluída em 2026-12-06 |
| 24 — Monitoramento e erro real | [etapa-24-monitoramento-erro-real.md](etapa-24-monitoramento-erro-real.md) | Concluída em 2026-12-16 |
| 25 — Documentação e relatório final do Stage 4 | [etapa-25-documentacao-relatorio.md](etapa-25-documentacao-relatorio.md) | Concluída em 2026-12-16 |
| Pós-Stage 4 — piloto garak, guardas de injeção do agente integrado e revisão do código | [revisao-2026-12-17.md](revisao-2026-12-17.md) | Registrado em 2026-12-17; defeitos abertos listados |
| Pós-Stage 4 — revisão da interface multiagente e revisão humana com pergunta e opções | [revisao-ui-hitl-2026-12-19.md](revisao-ui-hitl-2026-12-19.md) | Registrado em 2026-12-19 |
| **Stage 5 — redesenho orientado a padrões** (Etapas 26 a 31) | — | Planejado, não iniciado |

## Convenções

As mesmas do projeto 1: datas absolutas, versões e ambiente junto de cada métrica, toda afirmação de resultado
aponta para a evidência, o que não funcionou também é registrado. Estrutura de cada etapa a partir de
[_modelo-fase.md](../projeto-1-langchain/_modelo-fase.md).
