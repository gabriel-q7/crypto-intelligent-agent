"""Projeto 2 (LangGraph), Etapa 4: gestão do histórico com Ollama, ferramentas, verificador e Mem0/resumo reais.

1. Repete o seguimento da Etapa 3 ("E o Ethereum? Qual dos dois…"): a observação do BTC do turno anterior agora
   entra na evidência (decisão de 2026-11-28), então a afirmação sobre o BTC deve ser sustentada.
2. Conversa de 8 turnos com API, SQL e RAG: mede tokens reais de entrada (Ollama), turnos mantidos e recortados.

Execução: pytest -m "integration or network" tests/integration/test_graph_memory_live.py -v -s
"""

import json

import httpx
import pytest

from app.api.container import AppContainer
from app.config import ConversationSettings, get_agent_settings, get_settings
from app.graph import build_react_graph, graph_config, open_checkpointer, run_react, thread_id_for
from app.graph.checkpointer import close_checkpointer
from tests.integration.test_phase2_live import _ollama_has

pytestmark = [pytest.mark.integration, pytest.mark.network]

CONVERSATION = [
    ("api", "Qual é o preço atual do Bitcoin?"),
    ("follow-up", "E o Ethereum? Qual dos dois teve a maior variação em 24h?"),
    ("rag", "O que é Proof of Stake?"),
    ("sql", "No banco local de snapshots, quais são os 3 ativos com maior market cap?"),
    ("rag", "Quais são os principais riscos das stablecoins?"),
    ("api", "Qual é a dominância atual do Bitcoin no mercado?"),
    ("api+rag", "O que é staking no Ethereum e qual é o preço atual do ETH?"),
    ("follow-up", "Dos ativos que consultamos ao vivo nesta conversa, qual estava com o maior preço?"),
]


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    if not _ollama_has(get_settings().ollama_model):
        pytest.skip("Ollama ou modelo indisponível")
    try:
        httpx.get("https://api.coinpaprika.com/v1/global", timeout=5)
    except httpx.HTTPError:
        pytest.skip("sem acesso à CoinPaprika")
    root = tmp_path_factory.mktemp("memory")
    c = AppContainer(conversation_settings=ConversationSettings(db_path=str(root / "conv.sqlite3")),
                     background_maintenance=False)
    saver = open_checkpointer(root / "checkpoints.sqlite3")
    graph = build_react_graph(c.tool_llm, list(c.integrated.tools.values()), verifier=c.integrated.verifier,
                              prefetch=True, checkpointer=saver, memory=c.integrated.history.context,
                              history_max_tokens=c.conversation_settings.context_budget_tokens)
    session = c.conversation_store.create_session().id
    yield {"graph": graph, "session": session, "budget": c.conversation_settings.context_budget_tokens}
    close_checkpointer(saver)
    c.close()


def test_conversation_with_managed_history(env):
    rows = []
    for turn, (case, question) in enumerate(CONVERSATION, start=1):
        thread = thread_id_for(env["session"])
        run = run_react(env["graph"], question, session_id=env["session"],
                        config=graph_config(get_agent_settings().max_iterations, thread_id=thread, case=case))
        v = run.verification
        history = run.metadata["history"]
        row = {
            "turn": turn, "case": case, "q": question,
            "tools": [s.tool for s in run.steps],
            "first_call_input_tokens": run.llm_calls[0]["input_tokens"] if run.llm_calls else None,
            "llm_calls": len(run.llm_calls),
            "history": {k: history[k] for k in ("previous_turns", "kept_turns", "dropped_turns", "filtered_messages",
                                                "history_tokens_estimate", "budget_tokens", "summary_injected")},
            "memories": len(history["memory_refs"]),
            "evidence_previous": [o.get("data", {}).get("symbol") if isinstance(o.get("data"), dict) else o.get("tool")
                                  for o in run.observations if o.get("context") == "previous_turn"],
            "verification": v.summary() if v else None, "corrected": bool(v and v.correction_attempted),
            "claims": [{"text": c.claim.text[:120], "label": c.label} for c in (v.claims if v else [])],
            "status": run.status, "answer": run.answer[:400], "elapsed_s": run.elapsed_s,
        }
        print(json.dumps(row, ensure_ascii=False))
        rows.append((row, run))

    # Seguimento (turno 2): BTC do turno anterior visível e na evidência; afirmações sobre o BTC sustentadas
    follow, run = rows[1]
    assert "BTC" in follow["evidence_previous"]
    btc_claims = [c for c in run.verification.claims if "BTC" in c.claim.entities or "BITCOIN" in c.claim.text.upper()]
    assert btc_claims and all(c.label == "entailment" for c in btc_claims), follow["claims"]

    # Recorte: algum turno foi recortado e o histórico estimado nunca passou do orçamento
    assert any(r["history"]["dropped_turns"] > 0 for r, _ in rows)
    assert all(r["history"]["history_tokens_estimate"] <= env["budget"] for r, _ in rows)
