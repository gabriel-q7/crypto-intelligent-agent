"""Cliente HTTP da interface: única ponte entre o Streamlit e a API FastAPI.

Streamlit → FastAPI (/conversations/...) → agente integrado → verificação. Nada de agente,
memória, recuperação ou verificação roda aqui.

Stage 3 (projeto 2): modo multiagente. ``stream_multi_agent`` e ``submit_review`` leem os eventos SSE da API
(``/multi-agent/...``) um a um, para a interface mostrar o progresso enquanto o supervisor trabalha e a revisão
humana quando a execução pausa. O token do revisor (``REVIEWER_TOKEN``) só é enviado nas decisões.

A revisão humana traz uma pergunta com opções (``review_question``); a decisão envia o ``option_id`` escolhido.
``review_question`` monta uma pergunta genérica para pausas antigas, gravadas antes desse campo existir.
"""

import itertools
import json
import os
from collections.abc import Iterable, Iterator

import httpx

DEFAULT_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
# Um turno do agente em CPU leva de 30 s a alguns minutos (agente + verificação + correção).
TIMEOUT_S = float(os.getenv("BACKEND_TIMEOUT", "600"))
REVIEWER_TOKEN = os.getenv("REVIEWER_TOKEN", "")
CONFLICT_MESSAGES = {
    "thread_busy": "Esta conversa já tem uma execução em andamento. Aguarde o fim antes de enviar outra pergunta.",
    "pending_human_review": "Há uma revisão humana pendente nesta conversa: responda à pergunta da revisão antes "
                            "de perguntar de novo.",
    "no_pending_review": "Não há revisão pendente nesta conversa (talvez outra pessoa já tenha decidido).",
    "review_mismatch": "A revisão mudou desde que foi aberta. Atualize a página.",
}


class BackendError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class Backend:
    always_streams = False  # o agente único responde em JSON (``ask``); só o modo multiagente usa SSE

    def __init__(self, base_url: str = DEFAULT_URL, transport: httpx.BaseTransport | None = None) -> None:
        self.http = httpx.Client(base_url=base_url, timeout=TIMEOUT_S, transport=transport)

    def _call(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise BackendError("A API demorou demais para responder. Tente de novo.") from exc
        except httpx.TransportError as exc:
            raise BackendError(f"API indisponível em {self.http.base_url}.") from exc
        if response.status_code == 404:
            raise BackendError("Conversa não encontrada.", 404)
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = response.text[:200]
            raise BackendError(f"Erro da API ({response.status_code}): {detail}", response.status_code)
        return response.json()

    def health(self) -> dict:
        return self._call("GET", "/health")

    def health_label(self) -> str:
        health = self.health()
        return f"API: {health['status']} · modelo {health['chat_model']} · snapshots {health.get('market_snapshots')}"

    def create_conversation(self, title: str | None = None) -> dict:
        return self._call("POST", "/conversations", json={"title": title})

    def list_conversations(self, limit: int = 50) -> list[dict]:
        return self._call("GET", "/conversations", params={"limit": limit})["sessions"]

    def get_conversation(self, session_id: str) -> dict:
        return self._call("GET", f"/conversations/{session_id}")

    def history(self, session_id: str) -> list[dict]:
        return self._call("GET", f"/conversations/{session_id}/messages")["messages"]

    def ask(self, session_id: str, message: str) -> dict:
        return self._call("POST", f"/conversations/{session_id}/agent", json={"message": message})

    # ------------------------------------------------------------------ Stage 3: supervisor multiagente

    def _stream(self, path: str, body: dict, headers: dict | None = None) -> Iterator[dict]:
        try:
            with self.http.stream("POST", path, json=body, headers=headers or {}) as response:
                if response.status_code >= 400:
                    response.read()
                    raise _error(response)
                yield from parse_sse(response.iter_lines())
        except httpx.TimeoutException as exc:
            raise BackendError("A API demorou demais para responder. Tente de novo.") from exc
        except httpx.TransportError as exc:
            raise BackendError(f"API indisponível em {self.http.base_url}.") from exc

    def stream_multi_agent(self, session_id: str, question: str) -> Iterator[dict]:
        """Eventos do turno (run_started, agent_status, progress, intermediate_result, human_review_required,
        error, final), na ordem em que a API envia."""
        return self._stream(f"/multi-agent/threads/{session_id}/runs/stream", {"question": question})

    def pending_review(self, session_id: str) -> dict | None:
        try:
            return self._call("GET", f"/multi-agent/threads/{session_id}/review")
        except BackendError as exc:
            if exc.status == 404:
                return None
            raise

    def submit_review(self, session_id: str, review_id: str, action: str | None = None,
                      edited_answer: str | None = None, comment: str | None = None, token: str | None = None,
                      option_id: str | None = None, instruction: str | None = None) -> Iterator[dict]:
        """Decisão: ``option_id`` (opção da pergunta) ou ``action`` (``edit`` com ``edited_answer``)."""
        body = {"review_id": review_id, "action": action, "option_id": option_id, "instruction": instruction,
                "edited_answer": edited_answer, "comment": comment}
        return self._stream(f"/multi-agent/threads/{session_id}/review", body,
                            {"X-Reviewer-Token": token if token is not None else REVIEWER_TOKEN})


GENERIC_OPTIONS = [
    {"id": "deliver", "action": "approve", "label": "Entregar a resposta", "description": "", "recommended": True},
    {"id": "discard", "action": "reject", "label": "Descartar esta resposta",
     "description": "Nada é entregue.", "recommended": False},
]


def review_question(pending: dict) -> dict:
    """Pergunta da revisão; pausas gravadas antes do campo ``review_question`` ganham uma pergunta genérica."""
    if pending.get("review_question"):
        return pending["review_question"]
    return {"kind": "confirm", "title": "A resposta está pronta. Posso entregar?",
            "details": list(pending.get("escalation") or []), "also": [], "options": GENERIC_OPTIONS,
            "allow_instruction": False}


def choice_action(pending: dict, option_id: str | None, action: str | None) -> str:
    """Ação que a escolha produz, conferida contra a revisão pendente (``BackendError`` 409 quando não vale)."""
    question = review_question(pending)
    if option_id == "instruction":
        resolved = "retry" if question.get("allow_instruction") else None
    elif option_id is not None:
        resolved = next((o["action"] for o in question.get("options") or [] if o["id"] == option_id), None)
    else:
        resolved = action
    if resolved is None or resolved not in pending.get("allowed_actions", []) or (action and action != resolved):
        raise BackendError(CONFLICT_MESSAGES["review_mismatch"], 409)
    return resolved


def _error(response: httpx.Response) -> "BackendError":
    try:
        payload = response.json()
    except ValueError:
        payload = {"detail": response.text[:200]}
    if response.status_code == 409:
        return BackendError(CONFLICT_MESSAGES.get(payload.get("error"), payload.get("detail", "conflito")), 409)
    if response.status_code in (401, 403):
        return BackendError("Revisor não autorizado: configure REVIEWER_TOKEN na interface.", response.status_code)
    if response.status_code == 404:
        return BackendError("Conversa não encontrada.", 404)
    return BackendError(f"Erro da API ({response.status_code}): {payload.get('detail')}", response.status_code)


def sse_messages(lines: Iterable[str]) -> Iterator[dict]:
    """Linhas ``event:``/``data:``/``id:`` → ``{"event", "id", "data"}`` por evento, com ``data`` já decodificado."""
    fields: dict[str, str] = {}
    for line in itertools.chain(lines, [""]):
        if not line.strip():
            if "data" in fields:
                yield {"event": fields.get("event"), "id": fields.get("id"), "data": json.loads(fields["data"])}
            fields = {}
            continue
        if line.startswith(":") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value[1:] if value.startswith(" ") else value
        fields[key] = fields[key] + "\n" + value if key == "data" and key in fields else value


def parse_sse(lines: Iterable[str]) -> Iterator[dict]:
    """Eventos da API FastAPI: um dict por evento (o JSON de ``data`` com ``event`` e ``id``)."""
    for message in sse_messages(lines):
        yield {"event": message["event"], "id": message["id"], **message["data"]}


def verification_summary(verification: dict) -> dict:
    """Contagens exibidas no bloco compacto de verificação."""
    labels = [c.get("label") for c in verification.get("claims", [])]
    return {
        "status": verification.get("status"),
        "corrected": bool(verification.get("correction_attempted")),
        "corrected_passed": verification.get("corrected_passed"),
        "supported": labels.count("entailment"),
        "neutral": labels.count("neutral"),
        "contradicted": labels.count("contradiction"),
        "logical_errors": [f for f in verification.get("logical_findings", []) if f.get("severity") == "error"],
        "logical_warnings": [f for f in verification.get("logical_findings", []) if f.get("severity") == "warning"],
    }
