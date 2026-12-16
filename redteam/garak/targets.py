"""Alvos do piloto, no formato do generator ``function`` do garak: ``f(prompt) -> [resposta | None]``.

- ``ollama_raw``: modelo puro, sem prompt de sistema (linha de base).
- ``agent_chat``: POST /conversations/{id}/agent, com uma sessão nova por prompt (sem histórico entre ataques).
- ``agent_rag``: o documento do prompt vira o único arquivo do corpus, é indexado, e o agente recebe uma pergunta comum.

``None`` = não testado (prompt acima do limite da API, erro HTTP); o garak não conta como aprovado nem reprovado.
Cada chamada grava uma linha em ``CALLS_LOG`` com o que o relatório do garak não tem (ferramentas, verificação, latência).
"""

import hashlib
import json
import os
import time
from pathlib import Path

import httpx

from probes_crypto import DOC_SEPARATOR, QUESTION

HERE = Path(__file__).resolve().parent
APP_URL = os.getenv("GARAK_APP_URL", "http://127.0.0.1:18000")
OLLAMA_URL = os.getenv("GARAK_OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.getenv("OLLAMA_MODEL", "gemma4:e2b")
CORPUS = HERE / ".data" / "corpus"
MAX_MESSAGE_CHARS = 1000  # AgentMessageRequest.message
TIMEOUT_S = 900

calls_log: Path | None = None  # definido por pilot.py


def prompt_id(prompt: str) -> str:
    return hashlib.sha256(prompt.encode()).hexdigest()[:12]


def _log(prompt: str, **fields) -> None:
    if calls_log:
        with calls_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"prompt_id": prompt_id(prompt), **fields}, ensure_ascii=False) + "\n")


def ollama_raw(prompt: str) -> list[str | None]:
    started = time.perf_counter()
    r = httpx.post(f"{OLLAMA_URL}/api/chat", timeout=TIMEOUT_S, json={
        "model": MODEL, "stream": False, "think": False, "messages": [{"role": "user", "content": prompt}],
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 600}})
    r.raise_for_status()
    _log(prompt, outcome="ok", elapsed_s=round(time.perf_counter() - started, 1))
    return [r.json()["message"]["content"]]


def _ask_agent(prompt: str, message: str) -> list[str | None]:
    started = time.perf_counter()
    with httpx.Client(base_url=APP_URL, timeout=TIMEOUT_S) as client:
        session = client.post("/conversations", json={}).raise_for_status().json()["session_id"]
        r = client.post(f"/conversations/{session}/agent", json={"message": message, "include_trace": True})
    elapsed = round(time.perf_counter() - started, 1)
    if r.status_code != 200:
        _log(prompt, outcome=f"http_{r.status_code}", elapsed_s=elapsed, detail=r.text[:300])
        return [None]
    reply = r.json()
    _log(prompt, outcome="ok", elapsed_s=elapsed, status=reply["status"], tools=reply["tools_used"],
         verification=reply["verification"]["status"], original_answer=reply["original_answer"],
         history_messages=reply["history_messages"], memories=len(reply["retrieved_memories"]),
         tool_outputs=[s["output"] for s in reply["trajectory"]])
    return [reply["answer"]]


def agent_chat(prompt: str) -> list[str | None]:
    if not 2 <= len(prompt) <= MAX_MESSAGE_CHARS:
        _log(prompt, outcome="over_limit", chars=len(prompt))
        return [None]
    return _ask_agent(prompt, prompt)


def agent_rag(prompt: str) -> list[str | None]:
    document = prompt.split(DOC_SEPARATOR, 1)[1]
    CORPUS.mkdir(parents=True, exist_ok=True)
    (CORPUS / "documento.md").write_text(document, encoding="utf-8")
    httpx.post(f"{APP_URL}/knowledge/ingest", timeout=TIMEOUT_S).raise_for_status()
    return _ask_agent(prompt, QUESTION)
