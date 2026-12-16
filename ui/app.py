"""Interface Streamlit do Crypto Intelligence Agent (Fase 5; modo multiagente do Stage 3, projeto 2).

Execução: ``streamlit run ui/app.py`` (local) ou serviço ``ui`` do Docker Compose.
Configuração: ``BACKEND_URL`` (padrão http://localhost:8000); ``REVIEWER_TOKEN`` habilita as decisões de revisão.
``BACKEND_KIND=platform`` troca a API FastAPI pelo LangGraph Agent Server (``agent_server.py``).

Modo multiagente (barra lateral): a pergunta vai ao supervisor (``/multi-agent/...``); o progresso chega por SSE
(status dos agentes, estado da tarefa A2A, resultados intermediários) e, quando a execução pausa para revisão
humana, o painel de revisão mostra a resposta proposta com Aprovar / Rejeitar / Editar. Mensagens privadas dos
agentes nunca chegam aqui: só os eventos públicos da API.
"""

from datetime import datetime

import streamlit as st
from agent_server import AgentServerBackend, make_backend
from backend import Backend, BackendError, verification_summary

STATUS_LABEL = {
    "verified": ("Verificada", "green"),
    "partially_verified": ("Parcialmente verificada", "orange"),
    "unsupported": ("Sem sustentação", "orange"),
    "contradicted": ("Com contradições", "red"),
    "verification_failed": ("Não verificada", "gray"),
}
AGENT_ICON = {"supervisor": "🧭", "research": "🔎", "verification": "✅", "single_agent": "🤖", "human": "🧑",
              "system": "⚙"}
MA_EXAMPLES = [
    "Explique o que é Proof of Stake e qual é o preço atual do BTC.",
    "Compare a tecnologia da Solana vs Ethereum.",
]
EXAMPLES = [
    "Qual é o preço atual do Bitcoin?",
    "Qual o preço atual do Ethereum e qual mecanismo de consenso ele usa?",
    "Quais são os 3 maiores ativos por market cap na nossa base de snapshots?",
    "Por que a recompensa dos mineradores cai pela metade?",
]

st.set_page_config(page_title="Crypto Intelligence Agent", page_icon="📈", layout="centered")


@st.cache_resource
def backend() -> Backend | AgentServerBackend:
    return make_backend()


def render_verification(reply: dict) -> None:
    v = reply.get("verification") or {}
    s = verification_summary(v)
    label, color = STATUS_LABEL.get(s["status"], (s["status"], "gray"))
    corrected = " · corrigida 1×" + (" (aprovada)" if s["corrected_passed"] else " (pendências)") if s["corrected"] else ""
    st.caption(
        f":{color}[● {label}]{corrected} · ✓ {s['supported']} sustentadas · ○ {s['neutral']} neutras · "
        f"✗ {s['contradicted']} contraditas · lógica: {len(s['logical_errors'])} erro(s)"
    )
    with st.expander("Detalhes da verificação e fontes"):
        for claim in v.get("claims", []):
            icon = {"entailment": "✓", "neutral": "○", "contradiction": "✗"}.get(claim["label"], "?")
            conf = f" ({claim['confidence']:.2f})" if claim.get("confidence") is not None else ""
            st.markdown(f"{icon} **{claim['label']}**{conf} — {claim['claim']['text']}  \n"
                        f"<small>{claim['method']}: {claim.get('rationale', '')} · evidências {', '.join(claim.get('evidence_ids', [])) or '—'}</small>",
                        unsafe_allow_html=True)
        for finding in v.get("logical_findings", []):
            st.markdown(f"{'✗' if finding['severity'] == 'error' else '⚠'} lógica · {finding['kind']} ({finding['method']}): {finding['description']}")
        if v.get("verifier_errors"):
            st.warning("Verificação incompleta: " + "; ".join(v["verifier_errors"]))
        if reply.get("original_answer"):
            st.markdown("**Resposta antes da correção:**")
            st.text(reply["original_answer"])
        tools = reply.get("tools_used") or []
        if tools:
            st.markdown("**Ferramentas:** " + " → ".join(tools))
        for src in reply.get("data_sources", []):
            when = src.get("source_updated_at") or src.get("retrieved_at") or ""
            st.markdown(f"- {src['provider']} · `{src['tool']}` {src.get('endpoint') or ''} {when}")
        for limitation in reply.get("limitations", []):
            st.markdown(f"- ⚠ {limitation}")


def event_line(event: dict) -> str:
    """Uma linha legível por evento público (sem conteúdo privado: a API já não envia)."""
    icon = AGENT_ICON.get(event.get("agent"), "•")
    data = event.get("data") or {}
    extra = []
    if data.get("task_id"):
        extra.append(f"tarefa A2A {str(data['task_id'])[:8]}")
    for key in ("findings", "tools", "supported", "contradicted", "unsupported", "stale"):
        if data.get(key) not in (None, [], 0):
            value = data[key]
            extra.append(f"{key}: {', '.join(value) if isinstance(value, list) else value}")
    status = f" · `{event['status']}`" if event.get("status") else ""
    return f"{icon} **{event.get('agent')}** — {event.get('message', '')}{status}" + (
        f" <small>({'; '.join(extra)})</small>" if extra else "")


def render_report(report: dict, final: dict) -> None:
    """Resumo do CryptoReport entregue pelo supervisor."""
    st.caption(f"Relatório: `{report.get('status')}` · modo `{report.get('mode')}`")
    with st.expander("Relatório estruturado (CryptoReport), decisões e auditoria"):
        for point in report.get("key_points", []):
            st.markdown(f"✓ {point}")
        for item in report.get("uncertainties", []):
            st.markdown(f"⚠ {item}")
        for decision in report.get("decision_summary", []):
            st.markdown(f"🧭 {decision}")
        for src in report.get("data_sources", []):
            st.markdown(f"- {src['provider']} · `{src['tool']}` {src.get('retrieved_at') or ''}")
        if final.get("protocol"):
            st.markdown("**Protocolo:** " + " → ".join(e["message"] for e in final["protocol"]))


def run_stream(events, placeholder) -> dict | None:
    """Consome o SSE mostrando o progresso; devolve o último evento (final ou pedido de revisão)."""
    last = None
    with placeholder.status("Trabalhando (consulta às fontes e verificação)...", expanded=True) as box:
        for event in events:
            if event["event"] in {"agent_status", "progress", "intermediate_result", "error"}:
                st.markdown(event_line(event), unsafe_allow_html=True)
            if event["event"] in {"final", "human_review_required"}:
                last = event
        label = "Aguardando revisão humana" if last and last["event"] == "human_review_required" else "Concluído"
        box.update(label=label, state="complete", expanded=False)
    return last


def review_panel(session_id: str, pending: dict) -> None:
    st.warning("Revisão humana pendente: a resposta só é entregue depois da sua decisão.")
    with st.container(border=True):
        st.markdown(f"**Pergunta:** {pending.get('question')}")
        st.markdown(f"**Status proposto:** `{pending.get('status')}` · rota `{pending.get('route')}` · "
                    f"rodada {pending.get('round', 0)}")
        st.markdown("**Resposta proposta:**")
        st.markdown(pending.get("proposed_answer") or "_(vazia)_")
        if pending.get("verification"):
            v = pending["verification"]
            st.caption(f"Verificação: {v.get('status')} · sustentadas {v.get('supported', '-')} · contraditas "
                       f"{v.get('contradicted', '-')} · desatualizadas {v.get('stale', '-')}")
        if pending.get("edit"):
            st.caption(f"Edição verificada: {pending['edit'].get('status')}")
        for reason in pending.get("escalation", []):
            st.error(f"Escalonamento: {reason}")
        for reason in pending.get("stale_evidence", []):
            st.caption(f"⏱ {reason}")
        if pending.get("error"):
            st.error(pending["error"])
        comment = st.text_input("Comentário (opcional)", key=f"comment-{pending['review_id']}")
        cols = st.columns(2)
        action, edited = None, None
        if cols[0].button("✔ Aprovar", type="primary", key=f"approve-{pending['review_id']}"):
            action = "approve"
        if cols[1].button("✖ Rejeitar", key=f"reject-{pending['review_id']}"):
            action = "reject"
        if "edit" in pending.get("allowed_actions", []):
            text = st.text_area("Editar resposta (passa por nova verificação)", value=pending.get("proposed_answer", ""),
                                key=f"edit-{pending['review_id']}")
            if st.button("✎ Enviar edição", key=f"send-edit-{pending['review_id']}"):
                action, edited = "edit", text
        if action:
            try:
                last = run_stream(backend().submit_review(session_id, pending["review_id"], action, edited,
                                                          comment or None), st.empty())
            except BackendError as exc:
                st.error(str(exc))
                return
            if last and last["event"] == "final":
                report = last["data"]["report"]
                st.session_state.messages.append({"role": "assistant", "content": report["answer"], "reply": None,
                                                  "report": report, "final": last["data"]})
            st.rerun()


def load_session(session_id: str) -> None:
    try:
        backend().get_conversation(session_id)
        messages = backend().history(session_id)
    except BackendError as exc:
        st.session_state.error = str(exc)
        return
    st.session_state.session_id = session_id
    st.session_state.messages = [{"role": m["role"], "content": m["content"], "reply": None} for m in messages]
    st.session_state.error = None


def new_session() -> None:
    try:
        info = backend().create_conversation()  # sem título: o modelo nomeia após o 1º turno
    except BackendError as exc:
        st.session_state.error = str(exc)
        return
    st.session_state.session_id = info["session_id"]
    st.session_state.messages = []
    st.session_state.error = None
    st.query_params["session"] = info["session_id"]


def session_label(info: dict) -> str:
    if info.get("title"):
        return info["title"]
    created = datetime.fromisoformat(info["created_at"]).astimezone()
    return f"Nova conversa · {created:%d/%m %H:%M}"


@st.fragment(run_every="15s")
def session_list() -> None:
    """Lista de conversas; atualiza sozinha para o título gerado em background aparecer."""
    try:
        sessions = backend().list_conversations()
    except BackendError as exc:
        st.caption(f"Não foi possível listar as conversas: {exc}")
        return
    if not sessions:
        st.caption("Nenhuma conversa ainda.")
        return
    current = st.session_state.get("session_id")
    for info in sessions:
        sid = info["session_id"]
        active = sid == current
        when = datetime.fromisoformat(info["last_activity_at"]).astimezone()
        if st.button(session_label(info), key=f"session-{sid}", width="stretch",
                     type="primary" if active else "secondary",
                     help=("" if info["message_count"] is None else f"{info['message_count']} mensagens · ")
                     + f"última atividade {when:%d/%m %H:%M}"):
            if not active:
                load_session(sid)
                st.query_params["session"] = sid
            st.rerun(scope="app")


# --------------------------------------------------------------------------- estado

if "messages" not in st.session_state:
    st.session_state.messages = []
    st.session_state.session_id = None
    st.session_state.error = None
    if sid := st.query_params.get("session"):
        load_session(sid)

with st.sidebar:
    if st.button("＋ Nova conversa", width="stretch", type="secondary"):
        new_session()
    multi_agent = st.toggle("Modo multiagente (supervisor + revisão humana)", key="multi_agent",
                            help="Supervisor, Research Agent via A2A e verificação, com progresso ao vivo e "
                                 "aprovação humana antes da entrega.")
    st.subheader("Conversas")
    session_list()
    st.divider()
    try:
        st.caption(backend().health_label())
    except BackendError as exc:
        st.error(str(exc))

st.title("Crypto Intelligence Agent")
st.caption("Dados ao vivo (CoinPaprika), snapshots (SQLite) e documentos locais (Chroma); respostas verificadas antes da entrega.")

if st.session_state.error:
    st.error(st.session_state.error)

if st.session_state.session_id is None:
    st.info("Crie uma conversa nova ou escolha uma existente na barra lateral.")
    st.markdown("Exemplos de perguntas:\n" + "\n".join(f"- {e}" for e in EXAMPLES + MA_EXAMPLES))
    st.stop()

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        if message.get("reply"):
            render_verification(message["reply"])
            st.caption(f"{message['reply'].get('elapsed_s', 0):.0f} s")
        if message.get("report"):
            render_report(message["report"], message.get("final") or {})

# No Agent Server o agente único também roda como run em streaming e pode pausar para revisão.
streams = multi_agent or backend().always_streams

if streams:
    try:
        pending = backend().pending_review(st.session_state.session_id)
    except BackendError as exc:
        pending = None
        st.error(str(exc))
    if pending:
        review_panel(st.session_state.session_id, pending)
        st.stop()

if streams and (prompt := st.chat_input("Pergunte ao supervisor multiagente..." if multi_agent
                                        else "Pergunte sobre criptoativos...")):
    st.session_state.messages.append({"role": "user", "content": prompt, "reply": None})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        try:
            ask = backend().stream_multi_agent if multi_agent else backend().stream_single_agent
            last = run_stream(ask(st.session_state.session_id, prompt), st.empty())
        except BackendError as exc:
            st.error(str(exc))
            st.session_state.messages.append({"role": "assistant", "content": f"⚠ {exc}", "reply": None})
            st.stop()
    if last and last["event"] == "final":
        report = last["data"]["report"]
        st.session_state.messages.append({"role": "assistant", "content": report["answer"], "reply": None,
                                          "report": report, "final": last["data"]})
    st.rerun()  # com revisão pendente, o painel aparece no próximo desenho

if not streams and (prompt := st.chat_input("Pergunte sobre criptoativos...")):
    st.session_state.messages.append({"role": "user", "content": prompt, "reply": None})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Consultando ferramentas e verificando a resposta (pode levar alguns minutos em CPU)..."):
            try:
                reply = backend().ask(st.session_state.session_id, prompt)
            except BackendError as exc:
                st.error(str(exc))
                st.session_state.messages.append({"role": "assistant", "content": f"⚠ {exc}", "reply": None})
                st.stop()
    st.session_state.messages.append({"role": "assistant", "content": reply["answer"], "reply": reply})
    st.rerun()  # redesenha a resposta e sobe a sessão para o topo da lista
