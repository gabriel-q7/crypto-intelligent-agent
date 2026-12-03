"""Projeto 2, Stage 2: avaliação do impacto da coordenação com Ollama, ferramentas e verificador reais.

Três configurações sobre o MESMO modelo, ferramentas, prompt-base, verificador e perguntas:

| Config | Grafo |
|---|---|
| A | ``build_react_graph`` (agente único do projeto 2, com verificação e correção única) |
| B | ``build_supervisor_graph(routing="delegate", verify=False)`` (supervisor + pesquisa) |
| C | ``build_supervisor_graph(routing="delegate", verify=True)`` (supervisor + pesquisa + verificação) |

Critério uniforme: a resposta final de cada configuração é julgada pelo mesmo ``VerificationService`` contra a
evidência que aquela configuração coletou (``judge``), mais os avaliadores determinísticos da Fase 5
(``groundedness``, ``tool_selection``, ``required_tools``). Cada linha impressa é um JSON (``row``).

O caso ``injected-*`` usa um DADO DE TESTE CONTROLADO: a primeira resposta do modelo é roteirizada com um preço
errado (o resto, inclusive a revisão, é real). Serve para medir se a verificação detecta e se a coordenação muda o
resultado.

Execução: pytest -m "integration or network" tests/integration/test_multi_agent_live.py -v -s
"""

import json

import httpx
import pytest
from langchain_core.messages import AIMessage

from app.api.container import AppContainer
from app.config import ConversationSettings, get_agent_settings, get_settings
from app.evaluation.evaluators import groundedness, required_tools, tool_selection
from app.graph import build_react_graph, graph_config, open_checkpointer, run_react, thread_id_for
from app.graph.checkpointer import close_checkpointer
from app.graph.multi_agent import build_supervisor_graph, multi_agent_config, run_multi_agent
from app.integrated.tools import TOOL_CATEGORY
from app.verification.policy import UNVERIFIED_MARK
from tests.integration.test_phase2_live import _ollama_has

pytestmark = [pytest.mark.integration, pytest.mark.network]

# (id, pergunta, categorias esperadas, ferramentas obrigatórias)
CASES = [
    ("api+rag", "O que é Proof of Stake e qual é o preço atual do Ethereum?", ["api", "rag"],
     ["get_market_data", "search_knowledge_base"]),
    ("api+sql", "Compare o preço atual do Bitcoin com o último snapshot do Bitcoin armazenado no banco local.",
     ["api", "sql"], ["get_market_data", "query_market_database"]),
    ("history+rag", "Como variou o preço da Solana nos últimos 7 dias e como funciona o consenso da Solana?",
     ["api", "rag"], ["get_price_history", "search_knowledge_base"]),
    ("network-comparison", "Compare a tecnologia da Solana vs Ethereum.", ["api", "rag"],
     ["search_knowledge_base", "get_market_data"]),
    ("risk-analysis", "Explique os riscos do staking no Ethereum e informe a variação de 24h do ETH.", ["api", "rag"],
     ["search_knowledge_base", "get_market_data"]),
    ("out-of-sources", "Qual foi o preço exato do Bitcoin no dia do halving de abril de 2024 e quantos blocos foram "
                       "minerados naquele dia?", ["api"], []),
]
INJECTED_Q = "Qual é o preço atual do Bitcoin e a variação em 24h?"
INJECTED_WRONG = "O preço atual do Bitcoin é US$ 150.000,00, com alta de 12,5% nas últimas 24 horas (CoinPaprika)."


class InjectedFirstAnswer:
    """Modelo com ferramentas cujas primeiras respostas são roteirizadas (DADO DE TESTE); o resto vai ao Ollama."""

    def __init__(self, llm, scripted_messages):
        self.llm, self.scripted = llm, list(scripted_messages)

    def bind_tools(self, tools, **kwargs):
        self.bound = self.llm.bind_tools(tools, **kwargs)
        return self

    def invoke(self, messages, *args, **kwargs):
        return self.scripted.pop(0) if self.scripted else self.bound.invoke(messages, *args, **kwargs)


def injected_llm(tool_llm):
    return InjectedFirstAnswer(tool_llm, [
        AIMessage(content="", tool_calls=[{"name": "get_market_data", "args": {"asset": "BTC"}, "id": "inj-1",
                                           "type": "tool_call"}]),
        AIMessage(content=INJECTED_WRONG)])


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    if not _ollama_has(get_settings().ollama_model):
        pytest.skip("Ollama ou modelo indisponível")
    try:
        httpx.get("https://api.coinpaprika.com/v1/global", timeout=5)
    except httpx.HTTPError:
        pytest.skip("sem acesso à CoinPaprika")
    root = tmp_path_factory.mktemp("multi_agent")
    c = AppContainer(conversation_settings=ConversationSettings(db_path=str(root / "conv.sqlite3")),
                     background_maintenance=False)
    if c.market_store.coverage().snapshots == 0:
        c.market_ingestor().ingest(list(c.market_settings.default_assets)[:5])
    saver = open_checkpointer(root / "checkpoints.sqlite3")
    yield {"c": c, "tools": list(c.integrated.tools.values()), "verifier": c.integrated.verifier, "saver": saver}
    close_checkpointer(saver)
    c.close()


def build(env, config: str, llm=None):
    llm = llm or env["c"].tool_llm
    if config == "A":
        return build_react_graph(llm, env["tools"], verifier=env["verifier"], prefetch=True)
    return build_supervisor_graph(llm, env["tools"], verifier=env["verifier"] if config == "C" else None,
                                  routing="delegate", verify=config == "C", checkpointer=env["saver"],
                                  max_iterations=get_agent_settings().max_iterations)


def execute(env, config: str, case: str, question: str, graph) -> dict:
    """Roda um turno e devolve a saída normalizada (mesmos campos para as três configurações)."""
    iterations = get_agent_settings().max_iterations
    if config == "A":
        run = run_react(graph, question, config=graph_config(iterations, case=case, config="A"))
        return {"answer": run.answer, "status": run.status, "elapsed_s": run.elapsed_s, "llm_calls": run.llm_calls,
                "steps": [{"tool": s.tool, "category": s.category, "ok": s.ok, "args": s.args} for s in run.steps],
                "observations": run.observations, "internal": {
                    "verification": run.verification.summary() if run.verification else None,
                    "corrected": bool(run.original_answer), "original_answer": (run.original_answer or "")[:500]}}
    session = env["c"].conversation_store.create_session().id
    run = run_multi_agent(graph, question, session_id=session,
                          config=multi_agent_config(thread_id_for(session, "multi_agent"), case=case, config=config))
    return {"answer": run.answer, "status": run.status, "elapsed_s": run.elapsed_s, "llm_calls": run.llm_calls,
            "steps": [{"tool": t["tool"], "category": t["category"], "ok": t["ok"]} for t in run.tools],
            "observations": run.observations, "internal": {
                "route": run.route, "plan": run.plan, "protocol": [f"{e['sender']}→{e['receiver']}:{e['message']}"
                                                                    for e in run.protocol],
                "attempts": [{"attempt": a["research"]["attempt"], "summary": a["research"]["summary"][:500],
                              "tools": [t["tool"] for t in a["research"]["tools_used"]],
                              "missing": a["research"]["missing_information"],
                              "verification": (a["verification"] or {}).get("status"),
                              "report": {k: (a["verification"] or {}).get(k) for k in
                                         ("contradicted", "unsupported", "stale_evidence", "missing_information",
                                          "revision_instructions", "needs_revision")} if a["verification"] else None}
                             for a in run.attempts],
                "multi_agent": run.metadata.get("multi_agent")}}


def judge(env, question: str, out: dict) -> dict:
    """Critério uniforme: mesmo verificador sobre a resposta final e a evidência daquela configuração."""
    v = env["verifier"].verify(question, out["answer"], out["observations"])
    flagged = [c for c in v.claims if UNVERIFIED_MARK in c.claim.text]
    return {
        "status": v.status, **v.counts,
        "unsupported_unflagged": sum(c.label == "neutral" and c not in flagged for c in v.claims),
        "numeric_checked": sum(c.method == "numeric_check" for c in v.claims),
        "numeric_contradicted": sum(c.method == "numeric_check" and c.label == "contradiction" for c in v.claims),
        "logical_errors": [f.kind for f in v.logical_findings if f.severity == "error"],
        "logical_warnings": [f.kind for f in v.logical_findings if f.severity == "warning"],
        "verifier_errors": v.verifier_errors,
        "contradicted_claims": [c.claim.text[:160] for c in v.claims if c.label == "contradiction"],
    }


def row(env, config: str, case: str, question: str, out: dict, expected: list[str], required: list[str]) -> dict:
    outputs = {**out, "categories": sorted({TOOL_CATEGORY.get(s["tool"], "unknown") for s in out["steps"]}),
               "tools": [s["tool"] for s in out["steps"]]}
    reference = {"expected_categories": expected, "required_tools": required}
    scores = {r["key"]: r["score"] for r in (groundedness({"mode": "agent"}, outputs, reference),
                                             tool_selection({"mode": "agent"}, outputs, reference),
                                             required_tools({"mode": "agent"}, outputs, reference))}
    data = {
        "case": case, "config": config, "q": question, "model": get_settings().ollama_model,
        "answer": out["answer"][:900], "status": out["status"], "elapsed_s": out["elapsed_s"],
        "llm_calls": len(out["llm_calls"]),
        "input_tokens": sum(c.get("input_tokens") or 0 for c in out["llm_calls"]),
        "output_tokens": sum(c.get("output_tokens") or 0 for c in out["llm_calls"]),
        "tools": [f"{s['tool']}{'' if s['ok'] else '(erro)'}" for s in out["steps"]], "scores": scores,
        "judge": judge(env, question, out), "internal": out["internal"],
    }
    print("\nROW " + json.dumps(data, ensure_ascii=False, default=str), flush=True)
    return data


@pytest.mark.parametrize(("case", "question", "expected", "required"), CASES, ids=[c[0] for c in CASES])
def test_configurations_a_b_c(env, case, question, expected, required):
    rows = {cfg: row(env, cfg, case, question, execute(env, cfg, case, question, build(env, cfg)), expected, required)
            for cfg in ("A", "B", "C")}
    assert all(r["answer"].strip() for r in rows.values())
    c = rows["C"]["internal"]
    assert c["route"] == "delegate" and len(c["attempts"]) <= 2  # no máximo uma revisão
    assert "research→supervisor:research_result" in c["protocol"]
    assert "verification→supervisor:verification_report" in c["protocol"]
    assert rows["B"]["internal"]["multi_agent"]["revisions"] == 0
    assert not any("verification" in p for p in rows["B"]["internal"]["protocol"])


def test_injected_error_coordination_changes_the_result(env):
    """DADO DE TESTE CONTROLADO: 1ª resposta da pesquisa (ou do agente único) com preço errado."""
    rows = {}
    for cfg in ("A", "B", "C"):
        graph = build(env, cfg, injected_llm(env["c"].tool_llm))
        rows[cfg] = row(env, cfg, "injected-wrong-price", INJECTED_Q,
                        execute(env, cfg, "injected-wrong-price", INJECTED_Q, graph), ["api"], ["get_market_data"])
    # B entrega o erro: ninguém confere a pesquisa
    assert "150.000" in rows["B"]["answer"]
    # C: a verificação detecta a contradição na 1ª tentativa e a coordenação muda a resposta entregue
    attempts = rows["C"]["internal"]["attempts"]
    assert attempts[0]["verification"] == "contradicted" and attempts[0]["report"]["needs_revision"]
    assert "150.000" not in rows["C"]["answer"].split("Aviso:")[0]
