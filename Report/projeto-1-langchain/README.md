# Projeto 1 — Crypto Intelligence Agent (LangChain): diário técnico por fase

Diário do **projeto 1** (Fases 1 a 5, branch `main`, encerrado em 2026-11-13). Esta pasta reúne a documentação escrita
**durante** o desenvolvimento, fase a fase, e é a matéria-prima do relatório técnico final do projeto 1
(`docs/final-report.md` e PDF). O projeto 2, que evolui este código para LangGraph, tem diário próprio em
[../projeto-2-langgraph/](../projeto-2-langgraph/); índice dos dois em [../README.md](../README.md).

**Status:** fechado. O relatório gerado não é alterado pelo projeto 2; em 2026-11-28 esta pasta só mudou de lugar
(antes: `Report/`), com o Markdown do relatório regerado idêntico.

## Diferença em relação a `docs/`

| Pasta | Conteúdo | Quando muda |
|---|---|---|
| `docs/` | Documentação de referência do sistema **como ele é agora** (arquitetura, decisões vigentes, evidências da fase) | Atualizada quando o sistema muda |
| `Report/projeto-1-langchain/` | Narrativa **do que aconteceu**: hipóteses, decisões e seus motivos, problemas, tentativas que falharam, métricas, aprendizados | Só recebe acréscimos; o histórico não é reescrito |

## Fases

| Fase | Documento | Status |
|---|---|---|
| 1 — Chain estruturada (LangChain + Ollama, sem APIs) | [fase-01-chain-estruturada.md](fase-01-chain-estruturada.md) | Concluída |
| 2 — Agente com ferramentas (CoinPaprika, ReAct, roteamento, memória, Chroma, API HTTP) | [fase-02-agente-ferramentas.md](fase-02-agente-ferramentas.md) | Concluída |
| 3 — Memória conversacional (SQLite, Mem0/Chroma, intenção e contexto, sessões persistentes) | [fase-03-memoria-conversacional.md](fase-03-memoria-conversacional.md) | Concluída |
| 4 — Ferramentas externas e RAG existente (SQLite de snapshots, Text-to-Query, Retrieval Agent, Query Rewriting) | [fase-04-ferramentas-rag.md](fase-04-ferramentas-rag.md) | Concluída |
| 5 — Agente integrado (`create_agent`), verificação de respostas, avaliação (LangSmith) e interface Streamlit | [fase-05-agente-integrado.md](fase-05-agente-integrado.md) | Concluída (diário consolidado em 2026-11-08; adendos em 2026-11-12 e 2026-11-13: seções 5.9 a 5.12 e 6.3) |

## Convenções

- Um arquivo por fase: `fase-NN-<tema>.md`, a partir de [_modelo-fase.md](_modelo-fase.md).
- Registrar **datas absolutas** (AAAA-MM-DD), versões de modelo e bibliotecas e o ambiente (CPU/GPU) junto de cada métrica.
- Toda afirmação de resultado aponta para a evidência (saída de comando, teste, arquivo do repositório).
- Registrar também o que **não funcionou** e por quê. Para o relatório final, isso vale tanto quanto o que funcionou.
- Pendências e perguntas abertas ficam no fim de cada fase e são retomadas na fase seguinte.

## Relatório final

Os capítulos comuns (repositório, uso de IA, introdução, arquitetura, decisões transversais, conclusão e referências) ficam em [relatorio-final/](relatorio-final/). O relatório completo é montado com:

```bash
make report        # ou ./scripts/generate-report.sh
```

O script confere os números citados contra as evidências (`scripts/verify_report_numbers.py`), monta `docs/final-report.md` na ordem definida em `REPORT_SOURCES` e gera o PDF com pandoc + XeLaTeX. Se algum número não bater com a evidência, nada é gerado.
