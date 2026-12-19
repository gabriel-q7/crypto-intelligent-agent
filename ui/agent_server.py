"""Cliente da interface para o LangGraph Agent Server (``BACKEND_KIND=platform``).

Mesmos métodos e mesmos eventos de ``backend.Backend``, para ``app.py`` renderizar os dois da mesma forma:

- conversa = thread; título e dono ficam nos metadados da thread;
- pergunta = run em streaming num assistant (``PLATFORM_ASSISTANT``, ou ``single-agent`` fora do modo multiagente);
- os eventos ``custom`` do grafo já têm o formato público da API. No fim do run, o estado da thread diz se houve
  pausa (``human_review_required``) ou resposta (``final``);
- revisão humana = run com ``command.resume``, com o token do revisor (``REVIEWER_TOKEN``). Todo o resto usa o token
  de cliente (``PLATFORM_USER_TOKEN``).
"""

import os
import time
from collections.abc import Iterator

import httpx
from backend import (
    CONFLICT_MESSAGES,
    DEFAULT_URL,
    REVIEWER_TOKEN,
    TIMEOUT_S,
    Backend,
    BackendError,
    choice_action,
    sse_messages,
)

AGENT_SERVER_URL = os.getenv("AGENT_SERVER_URL", "http://localhost:8123")
USER_TOKEN = os.getenv("PLATFORM_USER_TOKEN", "")
ASSISTANT = os.getenv("PLATFORM_ASSISTANT", "supervisor-on-risk")
SINGLE_AGENT = "single-agent"
GRAPH_ID = "crypto_supervisor"
TITLE_CHARS = 60
REPORT_STATUS = {"complete": "complete", "partial": "partial", "failed": "failed", "rejected": "unavailable",
                 "refused": "unavailable", "invalid_request": "unavailable"}


class AgentServerBackend:
    always_streams = True

    def __init__(self, base_url: str = AGENT_SERVER_URL, user_token: str = USER_TOKEN,
                 reviewer_token: str = REVIEWER_TOKEN, assistant: str = ASSISTANT,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.http = httpx.Client(base_url=base_url, timeout=TIMEOUT_S, transport=transport)
        self.user_token, self.reviewer_token, self.assistant = user_token, reviewer_token, assistant
        self._assistants: list[dict] = []

    # ------------------------------------------------------------------ HTTP

    def _headers(self, token: str | None = None) -> dict:
        token = self.user_token if token is None else token
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _unreachable(self, exc: httpx.TransportError) -> BackendError:
        if isinstance(exc, httpx.TimeoutException):
            return BackendError("O Agent Server demorou demais para responder. Tente de novo.")
        return BackendError(f"Agent Server indisponível em {self.http.base_url}.")

    def _call(self, method: str, path: str, **kwargs):
        try:
            response = self.http.request(method, path, headers=self._headers(), **kwargs)
        except httpx.TransportError as exc:
            raise self._unreachable(exc) from exc
        if response.status_code >= 400:
            raise _error(response)
        return response.json()

    def _run(self, session_id: str, body: dict, token: str | None = None) -> Iterator[dict]:
        """Um run em streaming: eventos públicos do grafo e, no fim, a pausa ou a resposta lida do estado."""
        started = time.monotonic()
        body = {**body, "stream_mode": ["custom"], "multitask_strategy": "reject", "on_disconnect": "continue"}
        try:
            with self.http.stream("POST", f"/threads/{session_id}/runs/stream", json=body,
                                  headers=self._headers(token)) as response:
                if response.status_code >= 400:
                    response.read()
                    raise _error(response, reviewing=token is not None)
                for message in sse_messages(response.iter_lines()):
                    if message["event"] == "custom":
                        yield {**message["data"], "event": message["data"].get("type"), "id": message["id"]}
                    elif message["event"] == "error":
                        data = message["data"] or {}
                        raise BackendError(f"A execução falhou no Agent Server: {data.get('message') or data}")
        except httpx.TransportError as exc:
            raise self._unreachable(exc) from exc
        state = self._state(session_id)
        pending = _pending(state)
        if pending is not None:
            yield {"event": "human_review_required", "agent": "human", "status": "pending", "data": pending}
        else:
            yield final_event(state.get("values") or {}, round(time.monotonic() - started, 3))

    def _state(self, session_id: str) -> dict:
        return self._call("GET", f"/threads/{session_id}/state")

    def _assistant(self, value: str, key: str = "name") -> dict:
        """Campos do run que selecionam o assistant.

        A configuração vai explícita: a thread guarda a do primeiro run, e ela venceria a de outro assistant usado
        depois na mesma conversa (o modo escolhido seria ignorado em silêncio).
        """
        def find() -> dict | None:
            return next((a for a in self._assistants if a[key] == value), None)

        if find() is None:
            self._assistants = self._call("POST", "/assistants/search", json={"graph_id": GRAPH_ID, "limit": 100})
        assistant = find()
        if assistant is None:
            raise BackendError(f"Assistant '{value}' não existe no Agent Server: rode `make platform-setup`.")
        return {"assistant_id": assistant["assistant_id"],
                "config": {"configurable": (assistant.get("config") or {}).get("configurable") or {}}}

    # ------------------------------------------------------------------ conversas (threads)

    def health_label(self) -> str:
        self._assistant(self.assistant)  # valida servidor, token e assistants de uma vez
        return f"Agent Server: ok · assistant {self.assistant}"

    def create_conversation(self, title: str | None = None) -> dict:
        return _session(self._call("POST", "/threads", json={"metadata": {"title": title} if title else {}}))

    def list_conversations(self, limit: int = 50) -> list[dict]:
        threads = self._call("POST", "/threads/search", json={
            "limit": limit, "sort_by": "updated_at", "sort_order": "desc",
            "select": ["thread_id", "created_at", "updated_at", "metadata"]})
        return [_session(t) for t in threads]

    def get_conversation(self, session_id: str) -> dict:
        return _session(self._call("GET", f"/threads/{session_id}"))

    def history(self, session_id: str) -> list[dict]:
        roles = {"human": "user", "ai": "assistant"}
        messages = (self._state(session_id).get("values") or {}).get("messages") or []
        return [{"role": roles[m["type"]], "content": m["content"]} for m in messages
                if m.get("type") in roles and isinstance(m.get("content"), str) and m["content"]]

    # ------------------------------------------------------------------ perguntas e revisão

    def stream_multi_agent(self, session_id: str, question: str) -> Iterator[dict]:
        return self._ask(session_id, question, self.assistant)

    def stream_single_agent(self, session_id: str, question: str) -> Iterator[dict]:
        return self._ask(session_id, question, SINGLE_AGENT)

    def _ask(self, session_id: str, question: str, assistant: str) -> Iterator[dict]:
        # O servidor aceitaria um run novo por cima da pausa e descartaria a revisão: recusar aqui, como a API faz.
        if self.pending_review(session_id) is not None:
            raise BackendError(CONFLICT_MESSAGES["pending_human_review"], 409)
        selected = self._assistant(assistant)
        if not self.get_conversation(session_id)["title"]:
            self._call("PATCH", f"/threads/{session_id}", json={"metadata": {"title": _title(question)}})
        yield from self._run(session_id, {**selected,
                                          "input": {"messages": [{"role": "user", "content": question}]}})

    def pending_review(self, session_id: str) -> dict | None:
        return _pending(self._state(session_id))

    def submit_review(self, session_id: str, review_id: str, action: str | None = None,
                      edited_answer: str | None = None, comment: str | None = None, token: str | None = None,
                      option_id: str | None = None, instruction: str | None = None) -> Iterator[dict]:
        token = self.reviewer_token if token is None else token
        if not token:
            raise BackendError("Revisor não autorizado: configure REVIEWER_TOKEN na interface.", 401)
        state = self._state(session_id)
        pending = _pending(state)
        if pending is None:
            raise BackendError(CONFLICT_MESSAGES["no_pending_review"], 409)
        if pending.get("review_id") != review_id:
            raise BackendError(CONFLICT_MESSAGES["review_mismatch"], 409)
        resolved = choice_action(pending, option_id, action)
        # Retomar no assistant que pausou: a configuração dele (rota, revisão) define o grafo.
        paused_id = (state.get("metadata") or {}).get("assistant_id")
        selected = self._assistant(paused_id, "assistant_id") if paused_id else self._assistant(self.assistant)
        # reviewer_id é obrigatório no contrato, mas o servidor o troca pela identidade do token.
        decision = {"review_id": review_id, "action": action, "option_id": option_id, "instruction": instruction,
                    "reviewer_id": "ui", "comment": comment,
                    "edited_answer": edited_answer if resolved == "edit" else None}
        yield from self._run(session_id, {**selected, "command": {"resume": decision}}, token)


def make_backend(kind: str | None = None) -> Backend | AgentServerBackend:
    kind = kind or os.getenv("BACKEND_KIND") or "api"
    if kind == "api":
        return Backend(DEFAULT_URL)
    if kind == "platform":
        return AgentServerBackend()
    raise ValueError(f"BACKEND_KIND inválido: {kind!r} (use 'api' ou 'platform')")


def _error(response: httpx.Response, reviewing: bool = False) -> BackendError:
    status = response.status_code
    if status in (401, 403):
        variable = "REVIEWER_TOKEN" if reviewing else "PLATFORM_USER_TOKEN"
        return BackendError(f"Acesso negado pelo Agent Server: confira {variable} na interface.", status)
    if status == 409:
        return BackendError(CONFLICT_MESSAGES["thread_busy"], status)
    if status == 404 or (status == 422 and "thread ID" in response.text):  # id de conversa da outra API
        return BackendError("Conversa não encontrada.", 404)
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = response.text[:200]
    return BackendError(f"Erro do Agent Server ({status}): {detail}", status)


def _title(question: str) -> str:
    text = " ".join(question.split())
    return text if len(text) <= TITLE_CHARS else text[:TITLE_CHARS - 1].rstrip() + "…"


def _session(thread: dict) -> dict:
    return {"session_id": thread["thread_id"], "title": (thread.get("metadata") or {}).get("title"),
            "created_at": thread["created_at"], "last_activity_at": thread["updated_at"], "message_count": None}


def _pending(state: dict) -> dict | None:
    for task in state.get("tasks") or []:
        for interrupt in task.get("interrupts") or []:
            return interrupt["value"]
    return None


def final_event(values: dict, elapsed_s: float) -> dict:
    """Estado final da thread → evento ``final`` da API, com os campos do ``CryptoReport`` que a interface mostra."""
    meta = values.get("execution_metadata") or {}
    status, route = meta.get("status"), meta.get("route")
    verification = values.get("verification") or {}
    research = values.get("research") or {}
    single = values.get("single_agent") or {}
    review = meta.get("human_review") or {}
    delegation = meta.get("delegation") or {}

    observations = single.get("observations") or research.get("evidence") or []  # proveniência, não análise
    if status == "rejected":  # rejeição humana: nenhuma análise sai, nem como pontos ou ressalvas
        verification, research = {}, {}
    uncertainties = [f"contradita pela evidência: {c['text']}" for c in verification.get("contradicted") or []]
    uncertainties += [f"sem evidência suficiente: {c['text']}" for c in verification.get("unsupported") or []]
    uncertainties += [f"{s['tool']}: {s['reason']}" for s in verification.get("stale_evidence") or []]
    uncertainties += [*(verification.get("missing_information") or []), *(research.get("uncertainties") or []),
                      *(meta.get("limitations") or [])]
    uncertainties += [f"escalonamento: {r}" for r in meta.get("escalation") or []]

    decisions = [f"rota: {route}"] if route else []
    if delegation.get("transport"):
        decisions.append(f"delegação: {delegation['transport']}")
    if review.get("required"):
        decisions.append(f"revisão humana: {review.get('action')} por {review.get('reviewer_id') or '?'}"
                         if review.get("action") != "auto_approved"
                         else "revisão humana: nova tentativa entregue sem pausa (sem risco detectado)")
        for step in review.get("earlier") or []:
            decisions.append(f"decisão anterior do revisor: {step.get('option_label') or step.get('action')}")
        if review.get("option_label"):
            decisions.append(f"escolha do revisor: {review['option_label']}")
    elif review:
        decisions.append("revisão humana: dispensada (sem risco detectado)")

    report = {
        "status": REPORT_STATUS.get(status, "failed"),
        "mode": f"multi_agent:{route or status or 'unknown'}",
        "answer": (values.get("final_response") or "").strip() or "Não foi possível gerar uma resposta.",
        "key_points": [c["text"] for c in verification.get("supported") or []],
        "uncertainties": list(dict.fromkeys(str(u) for u in uncertainties if u)),
        "decision_summary": decisions,
        "data_sources": _sources(observations),
    }
    return {"event": "final", "agent": "supervisor", "status": status, "message": "resposta final",
            "data": {"report": report, "route": route, "status": status, "human_review": review or None,
                     "protocol": values.get("protocol") or [], "elapsed_s": elapsed_s}}


def _sources(observations: list[dict]) -> list[dict]:
    sources = {}
    for obs in observations:
        if obs.get("ok") and obs.get("tool") != "search_crypto_asset":
            source = obs.get("source") or {}
            sources.setdefault((obs.get("tool"), source.get("endpoint"), source.get("retrieved_at")), {
                "provider": source.get("provider", "?"), "tool": obs.get("tool", "?"),
                "retrieved_at": source.get("retrieved_at")})
    return list(sources.values())
