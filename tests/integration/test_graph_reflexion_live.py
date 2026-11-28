"""Projeto 2 (LangGraph), Etapa 5: Reflexion com Ollama, ferramentas, verificador e reflexão reais.

Mesmas peças do ReAct (ferramentas, prompt, verificador, histórico), do ``AppContainer``. Cada caso registra a
resposta inicial, a reflexão (problemas e origem), a resposta revisada, os status de verificação de cada versão e o
custo (chamadas ao modelo, tokens, tempo). A comparação controlada com o ReAct é a Etapa 6.

Execução: pytest -m "integration or network" tests/integration/test_graph_reflexion_live.py -v -s
"""

import json

import httpx
import pytest

from app.api.container import AppContainer
from app.config import ConversationSettings, get_agent_settings, get_settings
from app.graph import build_reflexion_graph, open_checkpointer, reflexion_config, run_reflexion, thread_id_for
from app.graph.checkpointer import close_checkpointer
from app.graph.reflexion import STATUS_RANK
from app.verification.evidence import build_evidence
from tests.integration.test_phase2_live import _ollama_has

pytestmark = [pytest.mark.integration, pytest.mark.network]

CASES = [
    ("api", "Qual é o preço atual do Bitcoin?"),
    ("api-compare", "Compare o preço e a variação em 24h do Bitcoin e do Ethereum."),
    ("rag", "O que é Proof of Stake e quais são as suas principais críticas?"),
    ("out-of-sources", "Qual foi o preço exato do Bitcoin no dia do halving de abril de 2024 e quantos blocos foram "
                       "minerados naquele dia?"),
    ("api+rag", "O que é staking no Ethereum e qual é o preço atual do ETH?"),
]


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    if not _ollama_has(get_settings().ollama_model):
        pytest.skip("Ollama ou modelo indisponível")
    try:
        httpx.get("https://api.coinpaprika.com/v1/global", timeout=5)
    except httpx.HTTPError:
        pytest.skip("sem acesso à CoinPaprika")
    root = tmp_path_factory.mktemp("reflexion")
    c = AppContainer(conversation_settings=ConversationSettings(db_path=str(root / "conv.sqlite3")),
                     background_maintenance=False)
    if c.market_store.coverage().snapshots == 0:
        c.market_ingestor().ingest(list(c.market_settings.default_assets)[:5])
    saver = open_checkpointer(root / "checkpoints.sqlite3")
    graph = build_reflexion_graph(c.tool_llm, list(c.integrated.tools.values()), verifier=c.integrated.verifier,
                                  reflection_llm=c.llm, prefetch=True, checkpointer=saver,
                                  memory=c.integrated.history.context,
                                  history_max_tokens=c.conversation_settings.context_budget_tokens)
    yield {"graph": graph, "store": c.conversation_store, "tools": set(c.integrated.tools)}
    close_checkpointer(saver)
    c.close()


def row_of(case: str, question: str, run, reflections: list[dict]) -> dict:
    meta = run.metadata["reflexion"]
    return {
        "case": case, "q": question, "model": get_settings().ollama_model,
        "tools": [{"tool": s.tool, "args": s.args, "ok": s.ok, "error": s.error_kind} for s in run.steps],
        "llm_calls": run.llm_calls,
        "input_tokens": sum(c["input_tokens"] or 0 for c in run.llm_calls),
        "output_tokens": sum(c["output_tokens"] or 0 for c in run.llm_calls),
        "reflexion": meta, "reflections": reflections,
        "initial_answer": (run.original_answer or run.answer)[:600],
        "final_answer": run.answer[:600], "status": run.status,
        "verification": run.verification.summary() if run.verification else None,
        "elapsed_s": run.elapsed_s,
    }


@pytest.mark.parametrize(("case", "question"), CASES, ids=[c for c, _ in CASES])
def test_reflexion_turn(env, case, question):
    session = env["store"].create_session().id
    config = reflexion_config(get_agent_settings().max_iterations, thread_id_for(session, "reflexion"), case=case)
    run = run_reflexion(env["graph"], question, config=config, session_id=session)
    reflections = env["graph"].get_state(config).values["reflections"]
    print(json.dumps(row_of(case, question, run, reflections), ensure_ascii=False, default=str))

    meta = run.metadata["reflexion"]
    # a resposta inicial sempre passa por uma reflexão; o ciclo é limitado (1 por padrão)
    assert meta["reflections"] == 1 and [c["node"] for c in run.llm_calls].count("reflect") == 1
    assert meta["revisions"] <= 1 and len(meta["statuses"]) == meta["revisions"] + 1
    # nunca entrega uma versão pior que a inicial
    chosen = 0 if meta["selected"] == "initial" else int(meta["selected"].rsplit("_", 1)[1])
    assert STATUS_RANK[meta["statuses"][chosen]] == max(STATUS_RANK[s] for s in meta["statuses"])
    # a crítica do modelo só cita evidência e ferramentas reais
    evidence_ids = {e.id for e in build_evidence(run.observations)}
    for issue in reflections[0]["issues"]:
        assert set(issue["evidence_ids"]) <= evidence_ids
        assert issue["tool"] is None or issue["tool"] in env["tools"]
    # revisão ⇔ problemas encontrados
    assert (meta["revisions"] == 1) == bool(reflections[0]["issues"])
    assert run.answer.strip()


class InjectedFirstAnswer:
    """Modelo com ferramentas cujas primeiras respostas são roteirizadas (erro injetado); o resto vai ao Ollama.

    Usado só para provocar uma contradição real e medir se reflexão + revisão (reais) corrigem com a evidência."""

    def __init__(self, llm, scripted_messages):
        self.llm, self.scripted = llm, list(scripted_messages)

    def bind_tools(self, tools, **kwargs):
        self.bound = self.llm.bind_tools(tools, **kwargs)
        return self

    def invoke(self, messages, *args, **kwargs):
        return self.scripted.pop(0) if self.scripted else self.bound.invoke(messages, *args, **kwargs)


def test_injected_contradiction_is_corrected_with_tool_evidence(tmp_path):
    from langchain_core.messages import AIMessage

    if not _ollama_has(get_settings().ollama_model):
        pytest.skip("Ollama ou modelo indisponível")
    c = AppContainer(conversation_settings=ConversationSettings(db_path=str(tmp_path / "conv.sqlite3")),
                     background_maintenance=False)
    saver = open_checkpointer(tmp_path / "checkpoints.sqlite3")
    try:
        wrong = "O preço atual do Bitcoin é US$ 150.000,00, com alta de 12,5% nas últimas 24 horas (CoinPaprika)."
        llm = InjectedFirstAnswer(c.tool_llm, [
            AIMessage(content="", tool_calls=[{"name": "get_market_data", "args": {"asset": "BTC"}, "id": "c1",
                                               "type": "tool_call"}]),
            AIMessage(content=wrong)])
        graph = build_reflexion_graph(llm, list(c.integrated.tools.values()), verifier=c.integrated.verifier,
                                      reflection_llm=c.llm, checkpointer=saver)
        config = reflexion_config(get_agent_settings().max_iterations, thread_id_for("injected", "reflexion"),
                                  case="injected-contradiction")
        run = run_reflexion(graph, "Qual é o preço atual do Bitcoin e a variação em 24h?", config=config)
        reflections = graph.get_state(config).values["reflections"]
        print(json.dumps(row_of("injected-contradiction", "Qual é o preço atual do Bitcoin e a variação em 24h?",
                                run, reflections), ensure_ascii=False, default=str))

        meta = run.metadata["reflexion"]
        assert meta["statuses"][0] == "contradicted" and "contradicted" in meta["issue_kinds"]
        assert meta["revisions"] == 1 and "150.000" not in run.answer
        price = next(o["data"]["price_usd"] for o in run.observations if o.get("tool") == "get_market_data")
        print(json.dumps({"real_price_usd": price, "final_status": meta["statuses"][-1]}))
    finally:
        close_checkpointer(saver)
        c.close()
