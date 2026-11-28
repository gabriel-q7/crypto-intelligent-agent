"""Agente em grafo explícito (projeto 2, LangGraph, sobre o código do projeto 1).

Diferente do agente integrado (``app/integrated``), que usa o grafo pronto de ``create_agent``, aqui cada
etapa é um nó de um ``StateGraph`` e cada transição é uma aresta declarada. Duas arquiteturas de raciocínio
sobre as mesmas ferramentas e verificação: ReAct (``builder.py``) e Reflexion (``reflexion.py``). Ver docs/projeto-2-langgraph/langgraph-architecture.md.
"""

from app.graph.builder import build_react_graph
from app.graph.checkpointer import open_checkpointer, thread_id_for
from app.graph.reflexion import build_reflexion_graph, reflexion_config, run_reflexion
from app.graph.run import GraphRun, graph_config, resume_react, run_react

__all__ = ["GraphRun", "build_react_graph", "build_reflexion_graph", "graph_config", "open_checkpointer",
           "reflexion_config", "resume_react", "run_react", "run_reflexion", "thread_id_for"]
