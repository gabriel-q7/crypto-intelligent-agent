"""Projeto 2 (LangGraph), Etapa 4: gestão do histórico (filtragem, recorte, resumo/Mem0) e evidência alinhada ao contexto."""

import json

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately

from app.config import ConversationSettings
from app.graph import build_react_graph, open_checkpointer, run_react, thread_id_for
from app.graph.checkpointer import close_checkpointer, thread_config
from app.graph.memory import clean_turn, internal_message, select_history, split_turns
from app.integrated.history import MemoryContext, SessionHistoryAdapter
from app.integrated.service import ADVICE_NOTICE
from app.memory.long_term import InMemoryBackend
from app.persistence.sqlite_store import ConversationStore
from tests.unit.phase5_fakes import OBS_BTC, OBS_ETH, ScriptedVerifier, result, scripted, tool_call
from tests.unit.test_graph_persistence import spy
from tests.unit.test_graph_react import market_tool


def tool_turn(i: int, asset: str = "BTC", obs: dict = OBS_BTC) -> list:
    return [HumanMessage(content=f"pergunta {i}", id=f"h{i}"),
            AIMessage(content="", id=f"a{i}", tool_calls=[{"name": "get_market_data", "args": {"asset": asset},
                                                           "id": f"c{i}", "type": "tool_call"}]),
            ToolMessage(content=json.dumps(obs), tool_call_id=f"c{i}", name="get_market_data", id=f"t{i}"),
            AIMessage(content=f"resposta {i}", id=f"r{i}")]


def assert_valid_context(messages) -> None:
    """Sem chamada órfã nem resultado sem chamada; o contexto começa numa pergunta."""
    calls = {c["id"] for m in messages if isinstance(m, AIMessage) for c in m.tool_calls}
    results = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    assert calls == results
    first = next(m for m in messages if not isinstance(m, SystemMessage))
    assert isinstance(first, HumanMessage)


# --------------------------------------------------------------------------- filtragem


def test_clean_turn_drops_internal_messages_superseded_draft_and_keeps_tool_pairs():
    turn = [*tool_turn(1)[:3], AIMessage(content="BTC US$ 90.000 (rascunho)", id="draft"),
            internal_message("Revisão automática: corrija", "correction_feedback"),
            AIMessage(content="BTC US$ 81.545,05", id="final")]
    assert [m.id for m in clean_turn(turn)] == ["h1", "a1", "t1", "final"]


def test_clean_turn_removes_orphan_calls_and_results():
    turn = [HumanMessage(content="q", id="h"),
            AIMessage(content="", id="a", tool_calls=[
                {"name": "get_market_data", "args": {"asset": "BTC"}, "id": "ok", "type": "tool_call"},
                {"name": "get_market_data", "args": {"asset": "ETH"}, "id": "orfa", "type": "tool_call"}]),
            ToolMessage(content="{}", tool_call_id="ok", id="t"),
            ToolMessage(content="{}", tool_call_id="sem-chamada", id="x"),
            AIMessage(content="", id="b", tool_calls=[
                {"name": "get_market_data", "args": {"asset": "SOL"}, "id": "so-orfa", "type": "tool_call"}])]
    cleaned = clean_turn(turn)
    assert [m.id for m in cleaned] == ["h", "a", "t"]
    assert [c["id"] for c in cleaned[1].tool_calls] == ["ok"]
    assert len(turn[1].tool_calls) == 2  # o original (checkpoint) não é alterado


def test_internal_messages_do_not_start_turns():
    messages = [*tool_turn(1), internal_message("instrução", "prefetch_instruction"), *tool_turn(2)]
    assert len(split_turns(messages)) == 2


# --------------------------------------------------------------------------- recorte


def test_trimming_keeps_whole_recent_turns_within_budget():
    previous = [m for i in range(20) for m in tool_turn(i)]
    selection = select_history(previous, max_tokens=700)
    assert 0 < selection.kept_turns < 20
    assert selection.messages[-1].id == "r19"  # o mais recente fica
    assert selection.tokens <= 700
    assert selection.stats["dropped_turns"] == 20 - selection.kept_turns
    assert_valid_context(selection.messages)


def test_budget_smaller_than_a_turn_keeps_nothing():
    assert select_history(tool_turn(1), max_tokens=10).messages == []


# --------------------------------------------------------------------------- grafo: conversa longa


def test_long_conversation_context_stays_bounded_and_checkpoint_keeps_everything(tmp_path):
    saver = open_checkpointer(tmp_path / "cp.sqlite3")
    turns = 25
    replies = [m for i in range(turns) for m in (tool_call("get_market_data", {"asset": "BTC"}, f"c{i}"), f"resposta {i}")]
    llm = spy(*replies)
    graph = build_react_graph(llm, [market_tool()], checkpointer=saver, history_max_tokens=800)
    thread = thread_config("longa")

    runs = [run_react(graph, f"pergunta {i}: preço do BTC?", config=thread) for i in range(turns)]

    first_calls = [llm.seen[2 * i] for i in range(turns)]  # 1ª chamada ao modelo de cada turno
    sizes = [count_tokens_approximately(msgs[1:]) for msgs in first_calls]
    assert max(sizes) <= 800 + count_tokens_approximately([HumanMessage(content="pergunta 24: preço do BTC?")]) + 5
    for msgs in first_calls:
        assert_valid_context(msgs)
        assert msgs[-1].content.startswith("pergunta")  # a pergunta original do turno sempre presente
    history = runs[-1].metadata["history"]
    assert history["previous_turns"] == 24 and 0 < history["kept_turns"] < 24
    assert len(graph.get_state(thread).values["messages"]) == turns * 4  # o checkpoint não perde nada
    close_checkpointer(saver)


def test_dropped_turns_leave_the_evidence_and_kept_turns_enter_it(tmp_path):
    saver = open_checkpointer(tmp_path / "cp.sqlite3")
    llm = spy(tool_call("get_market_data", {"asset": "ETH"}, "c1"), "ETH ok.",
              tool_call("get_market_data", {"asset": "BTC"}, "c2"), "BTC ok.", "Resumo dos dois.")
    graph = build_react_graph(llm, [market_tool()], checkpointer=saver, history_max_tokens=250)
    thread = thread_config("evid")
    run_react(graph, "Preço do ETH?", config=thread)
    run_react(graph, "Preço do BTC?", config=thread)
    third = run_react(graph, "Resuma.", config=thread)
    symbols = [o["data"]["symbol"] for o in third.observations]
    assert third.metadata["history"]["kept_turns"] == 1 and symbols == ["BTC"]  # ETH saiu do contexto e da evidência
    close_checkpointer(saver)


# --------------------------------------------------------------------------- mensagens internas e resposta entregue


def test_next_turn_does_not_see_feedback_or_draft_but_sees_delivered_answer(tmp_path):
    saver = open_checkpointer(tmp_path / "cp.sqlite3")
    llm = spy("BTC US$ 90.000.", "BTC US$ 81.545,05.", "Vale lembrar: BTC US$ 81.545,05.")
    verifier = ScriptedVerifier(result("contradicted", instructions=["CORRIJA: preço"]), result("verified"),
                                result("verified"))
    graph = build_react_graph(llm, [market_tool()], verifier=verifier, checkpointer=saver)
    thread = thread_config("interna")
    run_react(graph, "Vale a pena comprar BTC?", config=thread)
    run_react(graph, "E agora?", config=thread)

    second_turn = " ".join(str(m.content) for m in llm.seen[2][1:])
    assert "Revisão automática" not in second_turn and "90.000" not in second_turn
    assert ADVICE_NOTICE in second_turn  # o modelo vê a resposta como foi entregue
    state = graph.get_state(thread).values["messages"]
    assert any("Revisão automática" in str(m.content) for m in state)  # continua no checkpoint (auditoria)
    close_checkpointer(saver)


def test_orphan_tool_call_from_interrupted_turn_is_not_sent():
    history = [HumanMessage(content="Preço do BTC?"), tool_call("get_market_data", {"asset": "BTC"}, "orfa")]
    llm = spy("Ok.")
    run_react(build_react_graph(llm, [market_tool()]), "Oi", history=history)
    sent = llm.seen[0]
    assert not any(isinstance(m, AIMessage) and m.tool_calls for m in sent)
    assert [m.content for m in sent[1:]] == ["Preço do BTC?", "Oi"]


# --------------------------------------------------------------------------- resumo e Mem0


class FakeMemory:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, session_id, query, exclude_text="", include_summary=True) -> MemoryContext:
        self.calls.append({"session": session_id, "query": query, "include_summary": include_summary})
        parts = (["Resumo: conversa sobre BTC."] if include_summary else []) + [f"Memória para: {query}"]
        return MemoryContext(text="\n\n".join(parts), memory_refs=[f"m-{len(self.calls)}"], has_summary=include_summary)


def test_memory_context_goes_to_system_prompt_once_per_turn_and_summary_only_when_turns_dropped(tmp_path):
    saver = open_checkpointer(tmp_path / "cp.sqlite3")
    memory = FakeMemory()
    llm = spy("r1", "r2", "r3")
    graph = build_react_graph(llm, [market_tool()], checkpointer=saver, memory=memory, history_max_tokens=50)
    thread = thread_config(thread_id_for("sessao-m"))
    run_react(graph, "a", config=thread, session_id="sessao-m")                     # turno curto
    run_react(graph, "segunda " + "x" * 140, config=thread, session_id="sessao-m")  # cabe com o 1º (~8 tokens)
    # 3º turno: 1º + 2º (~53 tokens) não cabem em 50 → o 1º sai e o resumo entra
    third = run_react(graph, "terceira", config=thread, session_id="sessao-m")

    assert [c["include_summary"] for c in memory.calls] == [True, False, True]  # nova thread; tudo cabe; recortou
    system = llm.seen[2][0]
    assert isinstance(system, SystemMessage) and "Memória para: terceira" in system.content
    assert "Memória para: segunda" not in system.content  # não acumula entre turnos
    assert third.metadata["history"]["dropped_turns"] == 1
    assert not any("Memória para" in str(m.content) for m in graph.get_state(thread).values["messages"])
    assert third.metadata["history"]["memory_refs"] == ["m-3"]
    assert third.metadata["history"]["summary_injected"] is True
    close_checkpointer(saver)


def test_real_adapter_context_reuses_summary_and_mem0_and_skips_memories_already_in_context(tmp_path):
    store, backend = ConversationStore(tmp_path / "c.sqlite3"), InMemoryBackend()
    sid = store.create_session().id
    store.save_summary(sid, "O usuário analisou BTC.", {}, covers_until_seq=2, expected_version=0)
    backend.add_episode(sid, "Análise anterior de SOL com foco em risco", {"source_ref": "analysis:1"})
    adapter = SessionHistoryAdapter(store, backend, ConversationSettings())

    ctx = adapter.context(sid, "SOL risco", exclude_text="", include_summary=True)
    assert "O usuário analisou BTC" in ctx.text and "foco em risco" in ctx.text and ctx.memory_refs == ["analysis:1"]
    no_summary = adapter.context(sid, "SOL risco", include_summary=False)
    assert "analisou BTC" not in no_summary.text and not no_summary.has_summary
    seen = adapter.context(sid, "SOL risco", exclude_text="Análise anterior de SOL com foco em risco")
    assert seen.memory_refs == []  # já está no contexto: não injeta de novo

    llm = spy("ok")
    graph = build_react_graph(llm, [market_tool()], memory=adapter.context)
    run = run_react(graph, "E o risco da SOL?", session_id=sid)
    assert "foco em risco" in llm.seen[0][0].content
    assert run.metadata["history"]["memory_refs"] == ["analysis:1"]


def test_memory_failure_becomes_a_limitation(tmp_path):
    def broken(*args, **kwargs):
        return MemoryContext(note="memória de longo prazo indisponível neste turno (ConnectionError)")

    graph = build_react_graph(scripted("ok"), [market_tool()], memory=broken, verifier=ScriptedVerifier(result("verified")))
    run = run_react(graph, "oi", session_id="s")
    assert "memória de longo prazo indisponível neste turno (ConnectionError)" in run.metadata["limitations"]


# --------------------------------------------------------------------------- reinício com recorte


def test_restart_then_continue_with_trimmed_valid_context(tmp_path):
    db = tmp_path / "cp.sqlite3"
    saver = open_checkpointer(db)
    replies = [m for i in range(4) for m in (tool_call("get_market_data", {"asset": "ETH"}, f"c{i}"), f"r{i}")]
    graph = build_react_graph(scripted(*replies), [market_tool()], checkpointer=saver, history_max_tokens=400)
    for i in range(4):
        run_react(graph, f"pergunta {i}", config=thread_config("rst"))
    close_checkpointer(saver)

    saver = open_checkpointer(db)
    llm = spy("continuação")
    graph = build_react_graph(llm, [market_tool()], checkpointer=saver, history_max_tokens=400)
    run = run_react(graph, "e então?", config=thread_config("rst"))
    assert_valid_context(llm.seen[0])
    assert llm.seen[0][-1].content == "e então?" and run.answer == "continuação"
    assert all(o.get("context") == "previous_turn" and o["data"]["symbol"] == "ETH" for o in run.observations)
    close_checkpointer(saver)
