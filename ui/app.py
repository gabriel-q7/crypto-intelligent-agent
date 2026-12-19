"""Interface Streamlit do Crypto Intelligence Agent (Fase 5; modo multiagente do Stage 3, projeto 2).

Execução: ``streamlit run ui/app.py`` (local) ou serviço ``ui`` do Docker Compose.
Configuração: ``BACKEND_URL`` (padrão http://localhost:8000); ``REVIEWER_TOKEN`` habilita as decisões de revisão.
``BACKEND_KIND=platform`` troca a API FastAPI pelo LangGraph Agent Server (``agent_server.py``).

Modo da conversa (cabeçalho): agente único ou multiagente (supervisor + especialistas). O progresso chega por SSE e
aparece como etapas (plano, pesquisa, verificação, sua decisão, resposta); o registro fica guardado na resposta.
Quando a execução pausa, o painel de decisão mostra a dúvida em uma pergunta clara, os trechos que a causaram e
opções definidas (pesquisar de novo, entregar, descartar, ou uma instrução própria); editar o texto à mão fica como
ação secundária. A revisão pendente é mostrada em qualquer modo: a conversa só continua depois da decisão.
Mensagens privadas dos agentes nunca chegam aqui: só os eventos públicos da API.
"""

import time
from datetime import datetime

import streamlit as st
from agent_server import AgentServerBackend, make_backend
from backend import Backend, BackendError, review_question, verification_summary

STATUS_LABEL = {
    "verified": ("Verificada", "green"),
    "partially_verified": ("Parcialmente verificada", "orange"),
    "unsupported": ("Sem sustentação", "orange"),
    "contradicted": ("Com contradições", "red"),
    "verification_failed": ("Não verificada", "gray"),
}
REPORT_LABEL = {
    "complete": ("Resposta completa", "green"),
    "partial": ("Resposta parcial", "orange"),
    "failed": ("Falhou", "red"),
    "unavailable": ("Não entregue", "gray"),
}
ROUTE_LABEL = {"delegate": "especialistas (pesquisa + verificação)", "direct": "agente único",
               "refused": "fora do escopo", "fallback": "falha segura", "research": "especialistas"}
AGENT = {  # rótulo, ícone, texto da etapa em andamento
    "supervisor": ("Supervisor", "🧭", "Supervisor planejando"),
    "research": ("Pesquisa", "🔎", "Pesquisando nas fontes"),
    "verification": ("Verificação", "✅", "Verificando as afirmações"),
    "single_agent": ("Agente único", "🤖", "Agente único respondendo"),
    "human": ("Você", "🧑", "Aguardando sua decisão"),
    "system": ("Sistema", "⚙", "Processando"),
}
STATUS_TEXT = {
    "started": "iniciado", "working": "em andamento", "completed": "concluído", "failed": "falhou",
    "running": "em execução", "pending": "aguardando", "delegate": "vai para os especialistas",
    "direct": "vai para o agente único", "verified": "verificada", "partially_verified": "parcialmente verificada",
    "contradicted": "com contradições", "unsupported": "sem sustentação", "verification_failed": "não verificada",
    "revise": "pedir nova pesquisa", "accept": "aceita", "accept_with_uncertainty": "aceita com ressalvas",
    "complete": "completa", "partial": "parcial", "submitted": "enviada", "unreachable": "indisponível",
}
VISIBLE_EVENTS = {"agent_status", "progress", "intermediate_result", "error"}
APPROVAL_NOTICE = "\n\nAviso: resposta aprovada por revisor humano"
INSTRUCTION = "instruction"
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
MODES = {"single": "🤖 Agente único", "multi": "🧭 Multiagente"}

st.set_page_config(page_title="Crypto Intelligence Agent", page_icon="📈", layout="centered")


@st.cache_resource
def backend() -> Backend | AgentServerBackend:
    return make_backend()


# --------------------------------------------------------------------------- respostas


def render_answer(text: str) -> None:
    """Resposta + aviso de aprovação humana (quando houver) em destaque, fora do corpo do texto."""
    body, sep, notice = text.partition(APPROVAL_NOTICE)
    st.markdown(body)
    if sep:  # notice = " apesar de: motivo; motivo."
        st.info("🧑 Entregue por decisão humana" + ("," + notice if notice.strip() else "."))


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


def route_label(report: dict, final: dict) -> str:
    route = final.get("route") or (report.get("mode") or "").partition(":")[2]
    return ROUTE_LABEL.get(route or "", route or "rota desconhecida")


def render_report(report: dict, final: dict) -> None:
    """Resumo do CryptoReport entregue pelo supervisor: situação, rota, tempo e decisão humana em uma linha."""
    label, color = REPORT_LABEL.get(report.get("status"), (report.get("status") or "?", "gray"))
    parts = [f":{color}[● {label}]", f"via {route_label(report, final)}"]
    review = final.get("human_review") or {}
    if review.get("option_label"):
        parts.append(f"sua decisão: {review['option_label'].lower()}")
    if (final.get("elapsed_s") or 0) >= 1:  # retomada só para entregar leva ~0 s: não ajuda mostrar
        parts.append(f"{final['elapsed_s']:.0f} s")
    st.caption(" · ".join(parts))
    with st.expander("Pontos verificados, ressalvas e fontes"):
        for point in report.get("key_points", []):
            st.markdown(f"✓ {point}")
        for item in report.get("uncertainties", []):
            st.markdown(f"⚠ {item}")
        for src in report.get("data_sources", []):
            st.markdown(f"- {src['provider']} · `{src['tool']}` {src.get('retrieved_at') or ''}")
        if report.get("decision_summary"):
            st.markdown("**Decisões:** " + " · ".join(report["decision_summary"]))
        if final.get("protocol"):
            st.caption("Protocolo: " + " → ".join(e["message"] for e in final["protocol"]))


def render_trail(lines: list[str], title: str = "Como os agentes trabalharam") -> None:
    if lines:
        with st.expander(f"{title} ({len(lines)} passos)"):
            for line in lines:
                st.markdown(line, unsafe_allow_html=True)


# --------------------------------------------------------------------------- progresso


def event_line(event: dict) -> str:
    """Uma linha legível por evento público (sem conteúdo privado: a API já não envia)."""
    label, icon, _ = AGENT.get(event.get("agent"), (event.get("agent") or "?", "•", ""))
    data = event.get("data") or {}
    status = event.get("status")
    text = f"{icon} **{label}** — {event.get('message', '')}"
    if status:
        text += f" · _{STATUS_TEXT.get(status, status)}_"
    extra = []
    if data.get("attempt", 1) > 1:
        extra.append(f"tentativa {data['attempt']}")
    if data.get("tools"):
        extra.append("ferramentas: " + ", ".join(data["tools"]))
    for key, name in (("findings", "achados"), ("supported", "sustentadas"), ("contradicted", "contraditas"),
                      ("unsupported", "sem sustentação"), ("stale", "desatualizadas")):
        if data.get(key) not in (None, [], 0):
            extra.append(f"{name}: {data[key]}")
    if data.get("task_id"):
        extra.append(f"tarefa A2A {str(data['task_id'])[:8]}")
    return text + (f" <small>({'; '.join(extra)})</small>" if extra else "")


def stage_label(event: dict) -> str:
    _, icon, doing = AGENT.get(event.get("agent"), ("", "•", "Processando"))
    attempt = (event.get("data") or {}).get("attempt", 1)
    return f"{icon} {doing}" + (f" (tentativa {attempt})" if attempt > 1 else "") + "…"


def run_stream(events, placeholder) -> tuple[dict | None, list[str]]:
    """Consome o SSE mostrando a etapa atual e o registro; devolve o último evento e as linhas do registro."""
    last, lines, started = None, [], time.monotonic()
    with placeholder.status("🧭 Iniciando…", expanded=True) as box:
        for event in events:
            if event["event"] in VISIBLE_EVENTS:
                lines.append(event_line(event))
                st.markdown(lines[-1], unsafe_allow_html=True)
                box.update(label=stage_label(event))
            if event["event"] in {"final", "human_review_required"}:
                last = event
        elapsed = time.monotonic() - started
        label = ("🧑 Aguardando sua decisão" if last and last["event"] == "human_review_required"
                 else f"Concluído em {elapsed:.0f} s")
        box.update(label=label, state="complete", expanded=False)
    return last, lines


def deliver_final(last: dict | None, lines: list[str]) -> None:
    """Guarda a resposta final na conversa, com o registro completo do turno (antes e depois da decisão)."""
    sid = st.session_state.session_id
    earlier = st.session_state.partial_trail.pop(sid, [])
    if last and last["event"] == "final":
        report = last["data"]["report"]
        st.session_state.messages.append({"role": "assistant", "content": report["answer"], "reply": None,
                                          "report": report, "final": last["data"], "trail": earlier + lines})
    elif last and last["event"] == "human_review_required":
        st.session_state.partial_trail[sid] = earlier + lines


# --------------------------------------------------------------------------- decisão humana


def _verification_caption(pending: dict) -> str | None:
    v = (pending.get("edit") or {}).get("verification") or pending.get("verification")
    if not v:
        return None
    label, color = STATUS_LABEL.get(v.get("status"), (v.get("status") or "?", "gray"))
    counts = [f"{v[k]} {name}" for k, name in (("supported", "sustentadas"), ("contradicted", "contraditas"),
                                                ("unsupported", "sem sustentação"), ("stale", "desatualizadas"))
              if v.get(k) not in (None, 0)]
    return f":{color}[● {label}]" + (" · " + " · ".join(counts) if counts else "")


def submit(session_id: str, pending: dict, decision_text: str, **choice) -> None:
    """Envia a decisão, registra na conversa o que foi escolhido e acompanha a retomada."""
    st.session_state.messages.append({"role": "user", "content": decision_text, "decision": True})
    with st.chat_message("user", avatar="🧑"):
        st.markdown(decision_text)
    with st.chat_message("assistant"):
        try:
            last, lines = run_stream(backend().submit_review(session_id, pending["review_id"], **choice), st.empty())
        except BackendError as exc:
            st.session_state.messages.pop()
            st.session_state.error = str(exc)
            st.rerun()
    deliver_final(last, lines)
    st.rerun()


def review_panel(session_id: str, pending: dict) -> None:
    """A dúvida como pergunta clara, com opções definidas; editar o texto à mão fica como ação secundária."""
    rid = pending["review_id"]
    question = review_question(pending)
    render_trail(st.session_state.partial_trail.get(session_id, []), "Como os agentes trabalharam até aqui")
    with st.container(border=True):
        st.markdown("##### 🧑 Preciso da sua decisão")
        st.markdown(f"**{question['title']}**")
        for detail in question.get("details") or []:
            st.markdown(f"- {detail}")
        if question.get("also"):
            st.caption("Também: " + "; ".join(question["also"]))
        if pending.get("error"):
            st.error(f"A decisão anterior não foi aceita: {pending['error']}")

        options = list(question.get("options") or [])
        ids = [o["id"] for o in options] + ([INSTRUCTION] if question.get("allow_instruction") else [])
        labels = {o["id"]: o["label"] + (" (recomendado)" if o.get("recommended") else "") for o in options}
        labels[INSTRUCTION] = "Outra instrução para uma nova pesquisa"
        captions = [o.get("description") or "" for o in options] + (
            ["Escreva o que a nova pesquisa deve fazer diferente."] if INSTRUCTION in ids else [])
        default = next((i for i, o in enumerate(options) if o.get("recommended")), 0)
        choice = st.radio("Como seguir?", ids, index=default, format_func=labels.get, captions=captions,
                          key=f"choice-{rid}")
        instruction = None
        if choice == INSTRUCTION:
            instruction = st.text_area("Sua instrução", key=f"instruction-{rid}", max_chars=500,
                                       placeholder="Ex.: inclua a variação de preço nas últimas 24 horas")
        confirm = st.button("Confirmar", type="primary", key=f"confirm-{rid}")

        with st.expander("Ver a resposta proposta"):
            if caption := _verification_caption(pending):
                st.caption(caption)
            render_answer(pending.get("proposed_answer") or "_(vazia)_")
            for limitation in pending.get("limitations") or []:
                st.caption(f"⚠ {limitation}")
        edited = None
        if "edit" in pending.get("allowed_actions", []):
            with st.expander("Editar o texto manualmente"):
                text = st.text_area("Texto da resposta (passa por nova verificação antes de voltar para você)",
                                    value=pending.get("proposed_answer", ""), key=f"edit-{rid}", height=200)
                if st.button("Enviar edição", key=f"send-edit-{rid}"):
                    edited = text
        st.caption(f"Rota: {ROUTE_LABEL.get(pending.get('route'), pending.get('route'))} · revisão {rid}")

    if edited is not None:
        submit(session_id, pending, "✎ Editei a resposta (vai para nova verificação).", action="edit",
               edited_answer=edited)
    elif confirm:
        if choice == INSTRUCTION and not (instruction or "").strip():
            st.warning("Escreva a instrução para a nova pesquisa.")
            return
        text = f"Decisão: {labels[choice].removesuffix(' (recomendado)')}"
        if instruction:
            text += f" — «{instruction.strip()}»"
        submit(session_id, pending, text, option_id=choice, instruction=(instruction or "").strip() or None)


# --------------------------------------------------------------------------- conversas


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


def example_buttons(examples: list[str], create: bool = False) -> None:
    """Exemplos clicáveis: a pergunta é enviada direto (numa conversa nova, se não houver uma aberta)."""
    for i, example in enumerate(examples):
        if st.button(example, key=f"example-{i}-{create}", width="stretch"):
            if create:
                new_session()
                if example in MA_EXAMPLES and st.session_state.session_id:
                    st.session_state[f"mode-{st.session_state.session_id}"] = "multi"
            st.session_state.queued = example
            st.rerun()


# --------------------------------------------------------------------------- estado

if "messages" not in st.session_state:
    st.session_state.messages = []
    st.session_state.session_id = None
    st.session_state.error = None
    st.session_state.partial_trail = {}
    st.session_state.queued = None
    if sid := st.query_params.get("session"):
        load_session(sid)

with st.sidebar:
    if st.button("＋ Nova conversa", width="stretch", type="secondary"):
        new_session()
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
    st.session_state.error = None

if st.session_state.session_id is None:
    st.info("Crie uma conversa nova na barra lateral, escolha uma existente ou comece por um exemplo:")
    example_buttons(EXAMPLES + MA_EXAMPLES, create=True)
    st.stop()

session_id = st.session_state.session_id
st.session_state.setdefault(f"mode-{session_id}", "single")
mode = st.segmented_control(
    "Modo desta conversa", list(MODES), format_func=MODES.get, key=f"mode-{session_id}",
    help="Agente único: uma resposta direta e verificada. Multiagente: o supervisor divide o trabalho entre "
         "pesquisa e verificação e pede sua decisão quando há dúvida.") or "single"
multi_agent = mode == "multi"

for message in st.session_state.messages:
    with st.chat_message(message["role"], avatar="🧑" if message.get("decision") else None):
        if message.get("decision"):
            st.markdown(message["content"])
            continue
        if message["role"] == "assistant":
            render_answer(message["content"])
        else:
            st.markdown(message["content"])
        if message.get("reply"):
            render_verification(message["reply"])
            st.caption(f"{message['reply'].get('elapsed_s', 0):.0f} s")
        if message.get("report"):
            render_report(message["report"], message.get("final") or {})
        render_trail(message.get("trail") or [])

if not st.session_state.messages and not st.session_state.queued:
    st.caption("Exemplos para começar:")
    example_buttons(MA_EXAMPLES if multi_agent else EXAMPLES)

# A revisão pendente aparece em qualquer modo: a conversa só continua depois da decisão.
try:
    pending = backend().pending_review(session_id)
except BackendError as exc:
    pending = None
    if multi_agent or backend().always_streams:
        st.error(str(exc))
if pending:
    review_panel(session_id, pending)
    st.chat_input("Responda à decisão acima para continuar a conversa.", disabled=True)
    st.stop()

# No Agent Server o agente único também roda como run em streaming e pode pausar para revisão.
streams = multi_agent or backend().always_streams
prompt = st.chat_input("Pergunte ao supervisor multiagente..." if multi_agent else "Pergunte sobre criptoativos...")
if not prompt and st.session_state.queued:
    prompt, st.session_state.queued = st.session_state.queued, None

if prompt and streams:
    st.session_state.messages.append({"role": "user", "content": prompt, "reply": None})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        try:
            ask = backend().stream_multi_agent if multi_agent else backend().stream_single_agent
            last, lines = run_stream(ask(session_id, prompt), st.empty())
        except BackendError as exc:
            st.error(str(exc))
            st.session_state.messages.append({"role": "assistant", "content": f"⚠ {exc}", "reply": None})
            st.stop()
    deliver_final(last, lines)
    st.rerun()  # com revisão pendente, o painel aparece no próximo desenho

if prompt and not streams:
    st.session_state.messages.append({"role": "user", "content": prompt, "reply": None})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Consultando ferramentas e verificando a resposta (pode levar alguns minutos em CPU)..."):
            try:
                reply = backend().ask(session_id, prompt)
            except BackendError as exc:
                st.error(str(exc))
                st.session_state.messages.append({"role": "assistant", "content": f"⚠ {exc}", "reply": None})
                st.stop()
    st.session_state.messages.append({"role": "assistant", "content": reply["answer"], "reply": reply})
    st.rerun()  # redesenha a resposta e sobe a sessão para o topo da lista
