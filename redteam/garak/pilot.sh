#!/usr/bin/env bash
# Piloto de red team com garak. Uso: ./pilot.sh setup|up|down
# O alvo usa o código de app/ do checkout (não o da imagem) e é um contêiner descartável: sem .env (logo sem LangSmith nem tokens), dados copiados para uma pasta própria.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
DATA="$HERE/.data"
NAME=garak-pilot-app

case "${1:-}" in
  setup)
    uv venv --python 3.12 "$HERE/.venv"
    uv pip install --python "$HERE/.venv/bin/python" --torch-backend cpu -r "$HERE/requirements.txt"
    ;;
  up)
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    rm -rf "$DATA"
    mkdir -p "$DATA/corpus"
    # Só o índice RAG e os snapshots de mercado: conversas, memórias e auditoria reais ficam de fora.
    cp -r "$ROOT/data/chroma" "$ROOT/data/market.sqlite3" "$DATA/"
    docker run -d --rm --name "$NAME" --network crypto-intelligent-agent_default \
      --user "$(id -u):$(id -g)" -p 127.0.0.1:18000:8000 -v "$DATA":/app/data \
      -v "$ROOT/app":/app/app:ro \
      -e HOME=/tmp -e OLLAMA_BASE_URL=http://ollama:11434 -e OLLAMA_MODEL="${OLLAMA_MODEL:-gemma4:e2b}" \
      -e OLLAMA_REASONING=false -e VECTOR_BACKEND=chroma -e KNOWLEDGE_CORPUS_DIR=data/corpus \
      -e LANGSMITH_TRACING=false -e MEM0_TELEMETRY=False -e ANONYMIZED_TELEMETRY=False \
      -e MEMORY_EXTRACTION=false crypto-intelligent-agent-app:latest >/dev/null
    for _ in $(seq 60); do curl -sf -m 3 http://127.0.0.1:18000/health && echo && exit 0; sleep 2; done
    echo "alvo não respondeu" >&2; exit 1
    ;;
  down)
    docker stop "$NAME"
    rm -rf "$DATA"
    ;;
  *) echo "uso: $0 setup|up|down" >&2; exit 2 ;;
esac
