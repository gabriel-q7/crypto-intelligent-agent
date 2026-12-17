# Report — diários técnicos dos projetos

O repositório tem **dois projetos em sequência sobre o mesmo código**. Cada um tem o próprio diário, as próprias
convenções de numeração e o próprio relatório final. O projeto 2 parte do código do projeto 1 e não reescreve o
diário nem o relatório dele.

| | Projeto 1 — LangChain | Projeto 2 — LangGraph |
|---|---|---|
| **Pasta do diário** | [projeto-1-langchain/](projeto-1-langchain/) | [projeto-2-langgraph/](projeto-2-langgraph/) |
| **Unidade** | Fase (`fase-NN-*.md`, Fases 1 a 5) | Etapa (`etapa-NN-*.md`, Etapas 0 a 25) |
| **Objetivo** | Agente de análise de criptoativos: chain estruturada → agente com ferramentas → memória → SQL/RAG → agente integrado com verificação e avaliação | Evoluir o agente para `StateGraph` explícito com checkpointer, gestão de histórico e uma segunda arquitetura de raciocínio (Reflexion; a comparação com o ReAct, Etapa 6, não foi realizada); Stage 2 (Etapas 9 a 13): supervisor hierárquico com agentes de pesquisa e verificação; Stage 3 (Etapas 14 a 19): A2A, streaming SSE, revisão humana, concorrência e governança; Stage 4 (Etapas 20 a 25): Agent Server, PostgreSQL com pgvector, rastreamento, avaliação e monitoramento |
| **Orquestração** | `create_agent` (grafo pronto do LangChain 1.x) + `IntegratedAgentService` | `StateGraph` com nós e arestas declarados (`app/graph/`) |
| **Estado da conversa** | SQLite de conversas + Mem0 | O mesmo, mais checkpoints do grafo por thread (`data/langgraph_checkpoints.sqlite3`) |
| **Branch** | `main` | `feature/langgraph-stategraph-agent` (base: commit `0f9e5a6`); Stages 2 a 4: `feature/langgraph-multi-agent-supervisor` (base: `667742c`) |
| **Docs de referência** | [../docs/](../docs/) (arquivos na raiz de `docs/`) | [../docs/projeto-2-langgraph/](../docs/projeto-2-langgraph/) |
| **Evidências** | `docs/evidence/{phase-4,phase-5,final,langsmith}/`, `benchmarks/results/` | `docs/evidence/langgraph/` |
| **Relatório final** | `docs/final-report.md` + PDF (`make report`, capítulos em `projeto-1-langchain/relatorio-final/`) | `docs/projeto-2-langgraph/final-report.md` + PDF (`make report-p2`, capítulos em `projeto-2-langgraph/relatorio-final/`) |
| **Status** | Encerrado em 2026-11-13; relatório fechado | Encerrado até o Stage 4 em 2026-12-16; Etapa 6 não realizada, Etapa 7 parcial, Stage 5 planejado |

## O que o projeto 2 reaproveita do projeto 1

Sem cópia: os módulos do projeto 1 são importados. Ferramentas (`app/integrated/tools.py`), prompt do agente,
verificação (`app/verification/`), memória Mem0 e resumo (`app/integrated/history.py`), configuração e a API. As
mudanças no código do projeto 1 são extrações de funções sem mudança de comportamento (diários das Etapas 2, 4 e 5),
correções registradas nos diários das Etapas 23 e 24 (`OUT_OF_SCOPE`, evidência de SQL, `app/verification/`) e as
guardas de injeção do agente integrado (commit `945a8b4`, ver
[projeto-2-langgraph/revisao-2026-12-17.md](projeto-2-langgraph/revisao-2026-12-17.md)).

## Pasta `Report/` × `docs/`

| Pasta | Conteúdo | Quando muda |
|---|---|---|
| `docs/` | Referência do sistema **como ele é agora** (arquitetura, decisões vigentes, evidências) | Quando o sistema muda |
| `Report/` | Narrativa **do que aconteceu**: hipóteses, decisões e motivos, problemas, tentativas que falharam, métricas | Só recebe acréscimos; o histórico não é reescrito |

## Convenções comuns

Datas absolutas, versões e ambiente junto de cada métrica, toda afirmação de resultado aponta para a evidência e o
que não funcionou também é registrado. Modelo de capítulo: [projeto-1-langchain/_modelo-fase.md](projeto-1-langchain/_modelo-fase.md)
(usado pelas fases e pelas etapas).
