# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10

RUN useradd --create-home appuser
WORKDIR /app

COPY requirements.txt .
# Timeout/retries maiores: rede instável derrubava o build (ReadTimeoutError no PyPI).
# Cache de wheels do BuildKit compartilhado entre builds (app e research-agent usam
# esta imagem): um retry não baixa tudo de novo. Não entra na imagem final.
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked \
    PIP_NO_CACHE_DIR=0 pip install -r requirements.txt

COPY --chown=appuser:appuser . .
RUN chown appuser:appuser /app

USER appuser

EXPOSE 8000

# Aplicação HTTP (FastAPI). Documentação interativa em /docs.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
