# Etapa 8 — Relatório consolidado do projeto 2

| | |
|---|---|
| **Período** | 2026-12-16 a 2026-12-17 (UTC), depois do Stage 4 |
| **Status** | Concluída |

## 1. Objetivo

Reunir os quatro blocos do projeto 2 num relatório único, sem alterar os relatórios do projeto 1 nem os dos Stages 2 e 3.

## 2. O que foi feito

- Capítulos de síntese em [relatorio-final/](relatorio-final/), com os diários como apêndice.
- `scripts/generate-report-p2.sh` (`make report-p2`): reaproveita as funções do gerador do projeto 1 e produz
  `docs/projeto-2-langgraph/final-report.md` e o PDF.
- `scripts/verify_report_numbers_p2.py`: recalcula os principais números dos capítulos a partir das evidências. Se algum
  não confere, o relatório não é gerado.

## 3. Decisões

| Decisão | Motivo |
|---|---|
| A etapa foi feita depois do Stage 4, fora da ordem numérica | O relatório cobre também os Stages 2 a 4, que não existiam no plano original |
| A Etapa 6 aparece como não realizada | A comparação ReAct × Reflexion não foi medida; as execuções da Etapa 5 não servem de substituto |
| Links do PDF apontam para a branch do projeto 2 | O código ainda não está na `main` |

## 4. Limitações

O verificador cobre as tabelas de resultados, não cada número do texto nem os dos diários do apêndice.
