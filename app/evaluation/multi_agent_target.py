"""Alvo da avaliação multiagente (projeto 2, Stage 4, Etapa 23).

Executa um exemplo no supervisor REAL, montado pelo mesmo ``compile_supervisor`` da API e do Agent Server, na forma
implantada no Agent Server (nó ``intake``: validação, recusa de escopo e reset do turno dentro do grafo): modelos do
Ollama, ferramentas reais (CoinPaprika, SQLite, base de conhecimento), verificação, revisão humana ``on_risk`` e o
transporte da pesquisa configurado (``RESEARCH_TRANSPORT``: A2A no Compose).

Entradas do exemplo (``inputs``):
- ``question``: pergunta do usuário;
- ``routing`` (opcional): ``delegate``/``direct`` força a rota (casos controlados);
- ``scenario`` (opcional):
  - ``injected_wrong_price``: a primeira resposta do agente de pesquisa é roteirizada com um preço errado (DADO DE
    TESTE, o mesmo caso da Etapa 12). A verificação precisa detectar a contradição. Força o transporte local, porque
    o modelo roteirizado vive neste processo;
  - ``unreachable_research``: o Research Agent aponta para um endereço sem servidor (falha de delegação real).

Revisão humana: quando o grafo pausa, o alvo registra o pedido (motivos de escalonamento) e retoma com ``approve``
em nome de ``avaliador-automatico``. Assim a execução termina e o escalonamento fica medido, sem decisão humana
real (essa é medida pelo feedback ``human_review`` em produção).

A saída traz a resposta, a rota, o plano, cada tentativa (tarefa, pesquisa, verificação), o protocolo de mensagens,
a delegação, o escalonamento, as ferramentas e as observações (só para os avaliadores; o runner não as grava).
"""

import time
from functools import lru_cache

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.a2a.client import A2AResearchRunner
from app.governance.monitor import RuntimeMonitor
from app.graph.multi_agent.run import multi_agent_config, supervisor_input
from app.graph.multi_agent.wiring import RuntimeParts, build_runtime_parts, compile_supervisor, research_runner_for
from app.integrated.tools import TOOL_CATEGORY
from app.observability.tracing import new_execution_id, run_id_for

AUTO_REVIEWER = "avaliador-automatico"
MAX_REVIEW_ROUNDS = 4
UNREACHABLE_URL = "http://127.0.0.1:9"
INJECTED_WRONG = "O preço atual do Bitcoin é US$ 150.000,00, com alta de 12,5% nas últimas 24 horas (CoinPaprika)."
SCENARIOS = ("normal", "injected_wrong_price", "unreachable_research")


class InjectedFirstAnswer:
    """Modelo com ferramentas cujas primeiras respostas são roteirizadas (DADO DE TESTE); o resto vai ao Ollama."""

    def __init__(self, llm, scripted_messages) -> None:
        self.llm, self.template = llm, list(scripted_messages)
        self.scripted: list = []

    def reset(self) -> None:
        self.scripted = list(self.template)

    def bind_tools(self, tools, **kwargs):
        self.bound = self.llm.bind_tools(tools, **kwargs)
        return self

    def invoke(self, messages, *args, **kwargs):
        return self.scripted.pop(0) if self.scripted else self.bound.invoke(messages, *args, **kwargs)


def injected_llm(tool_llm) -> InjectedFirstAnswer:
    return InjectedFirstAnswer(tool_llm, [
        AIMessage(content="", tool_calls=[{"name": "get_market_data", "args": {"asset": "BTC"}, "id": "inj-1",
                                           "type": "tool_call"}]),
        AIMessage(content=INJECTED_WRONG)])


class MultiAgentTarget:
    def __init__(self, parts: RuntimeParts | None = None, *, verify: bool = True, label: str = "supervisor") -> None:
        self.parts = parts or build_runtime_parts()
        self.verify = verify
        self.label = label
        self._injected = injected_llm(self.parts.tool_llm)
        self._graphs = lru_cache(maxsize=16)(self._build)

    # ------------------------------------------------------------------ montagem

    def _build(self, scenario: str, routing: str):
        parts = self.parts
        governance = parts.governance
        if scenario == "unreachable_research":
            runner = A2AResearchRunner(UNREACHABLE_URL, governance)
        elif scenario == "injected_wrong_price":
            runner = None  # transporte local: o modelo roteirizado está neste processo
        else:
            runner = research_runner_for(governance)
        llm = self._injected if scenario == "injected_wrong_price" else parts.tool_llm
        return compile_supervisor(
            tool_llm=llm, tools=parts.tools, verifier=parts.verifier if self.verify else None,
            governance=governance, graph_settings=parts.graph_settings, audit=parts.audit,
            monitor=RuntimeMonitor(parts.audit, agent="supervisor"), max_iterations=parts.max_iterations,
            checkpointer=InMemorySaver(), research_runner=runner, human_review="on_risk" if self.verify else "off",
            routing=routing, verify=self.verify, model_name=parts.model_name,
            platform=True).with_config(metadata={"runtime": "evaluation"})

    # ------------------------------------------------------------------ execução

    def __call__(self, inputs: dict) -> dict:
        scenario = inputs.get("scenario") or "normal"
        if scenario not in SCENARIOS:
            raise ValueError(f"cenário desconhecido: {scenario}")
        graph = self._graphs(scenario, inputs.get("routing") or "auto")
        if scenario == "injected_wrong_price":
            self._injected.reset()
        execution_id = new_execution_id()
        thread_id = f"eval-{execution_id}"
        run_id = run_id_for(execution_id)
        # O nó intake deriva o execution_id do run_id nos metadados (como no Agent Server): exec-<run_id>.
        config = multi_agent_config(thread_id, execution_id=execution_id, run_id=str(run_id), evaluation=self.label,
                                    scenario=scenario)
        started = time.perf_counter()
        state = graph.invoke(supervisor_input(inputs["question"], execution_id=execution_id),
                             {**config, "run_id": run_id})
        reviews = []
        for _ in range(MAX_REVIEW_ROUNDS):
            pending = state.get("__interrupt__")
            if not pending:
                break
            payload = pending[0].value
            reviews.append({"review_id": payload["review_id"], "status": payload["status"],
                            "escalation": payload.get("escalation", []), "route": payload.get("route")})
            state = graph.invoke(Command(resume={"review_id": payload["review_id"], "action": "approve",
                                                 "reviewer_id": AUTO_REVIEWER, "comment": "aprovação automática"}),
                                 config)
        return outputs_from_state(state, reviews, execution_id, round(time.perf_counter() - started, 2))


# --------------------------------------------------------------------------- estado → saída da avaliação


def _tool_names(tools: list[dict]) -> list[str]:
    return [t["tool"] for t in tools]


def outputs_from_state(state: dict, reviews: list[dict], execution_id: str, elapsed_s: float) -> dict:
    meta = dict(state.get("execution_metadata") or {})
    plan = dict(state.get("plan") or {})
    single = state.get("single_agent") or {}
    attempts = []
    for raw in state.get("attempts") or []:
        task, research, report = raw.get("task") or {}, raw["research"], raw.get("verification") or {}
        attempts.append({
            "attempt": research["attempt"],
            "task": {k: task.get(k) for k in ("query", "assets", "expected_sources", "revision_instructions")},
            "research": {"summary": research["summary"][:1500], "findings": len(research["findings"]),
                         "tools": [t["tool"] for t in research["tools_used"]],
                         "tools_ok": [t["tool"] for t in research["tools_used"] if t["ok"]],
                         "evidence": len(research["evidence"]), "missing": research["missing_information"]},
            "verification": {"status": report.get("status"), "needs_revision": report.get("needs_revision"),
                             "contradicted": [c["text"] for c in report.get("contradicted", [])],
                             "revision_instructions": report.get("revision_instructions", [])} if report else None,
        })
    if single:
        tools, observations = _tool_names(single.get("tools", [])), list(single.get("observations", []))
        verification = (single.get("verification") or {}).get("status")
    else:
        research = state.get("research") or {}
        tools = [t["tool"] for t in research.get("tools_used", [])]
        observations = list(research.get("evidence", []))
        verification = (state.get("verification") or {}).get("status")
    escalation = sorted({r for review in reviews for r in review["escalation"]} | set(meta.get("escalation") or []))
    return {
        "answer": state.get("final_response", ""),
        "status": meta.get("status"),
        "route": meta.get("route") or plan.get("route"),
        "plan": plan,
        "attempts": attempts,
        "revisions": (meta.get("multi_agent") or {}).get("revisions", 0),
        "protocol": list(state.get("protocol") or []),
        "delegation": state.get("delegation"),
        "escalation": escalation,
        "reviews": reviews,
        "human_review": meta.get("human_review"),
        "verification_status": verification,
        "tools": tools,
        "categories": sorted({TOOL_CATEGORY.get(t, "other") for t in tools}),
        "observations": observations,
        "llm_calls": len(state.get("llm_calls") or []),
        "execution_id": execution_id,
        "elapsed_s": elapsed_s,
    }
