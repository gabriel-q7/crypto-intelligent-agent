#!/usr/bin/env bash
# Relatório consolidado do projeto 2 (LangGraph). Reaproveita as funções de generate-report.sh (projeto 1) e troca só a
# configuração; o relatório do projeto 1 não é tocado.

# shellcheck source=scripts/generate-report.sh
source "$(dirname "${BASH_SOURCE[0]}")/generate-report.sh"

OUTPUT_DIR="docs/projeto-2-langgraph"
OUTPUT_MD="$OUTPUT_DIR/final-report.md"
OUTPUT_PDF="$OUTPUT_DIR/gabriel_aguiar_aquino-crypto-intelligence-agent-langgraph.pdf"
OUTPUT_DIR_ABS="$REPO_ROOT/$OUTPUT_DIR"
OUTPUT_MD_ABS="$REPO_ROOT/$OUTPUT_MD"
OUTPUT_PDF_ABS="$REPO_ROOT/$OUTPUT_PDF"

REPORT_TITLE="Crypto Intelligence Agent — LangGraph"
REPORT_SUBTITLE="Relatório técnico consolidado do projeto 2"
REPO_URL="https://github.com/gabriel-q7/crypto-intelligent-agent/blob/feature/langgraph-multi-agent-supervisor"
NUMBER_VERIFIER="scripts/verify_report_numbers_p2.py"

CHAPTERS="Report/projeto-2-langgraph/relatorio-final"
REPORT_SOURCES=(
    "$CHAPTERS/00-repositorio.md"
    "$CHAPTERS/01-uso-de-ia.md"
    "$CHAPTERS/02-introducao.md"
    "$CHAPTERS/03-arquitetura.md"
    "$CHAPTERS/04-fundacao.md"
    "$CHAPTERS/05-multiagente.md"
    "$CHAPTERS/06-interoperabilidade.md"
    "$CHAPTERS/07-producao.md"
    "$CHAPTERS/07a-teste-adversarial.md"
    "$CHAPTERS/08-decisoes-transversais.md"
    "$CHAPTERS/09-conclusao.md"
    "$CHAPTERS/98-referencias.md"
    "$CHAPTERS/99-apendice.md"
)
# Apêndice: os diários, em ordem de etapa.
for diary in "$REPO_ROOT"/Report/projeto-2-langgraph/etapa-*.md; do
    REPORT_SOURCES+=("${diary#"$REPO_ROOT/"}")
done

main "$@"
