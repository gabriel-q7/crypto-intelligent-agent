"""Catálogo dos assistants do supervisor: o mesmo grafo (``crypto_supervisor``) com configurações diferentes.

Fonte única para quem os cria (``scripts/platform_setup.py``) e para quem impõe a configuração nos runs de clientes
(``app/platform/auth.py``). IDs determinísticos (UUID5 do nome).
"""

import uuid

GRAPH_ID = "crypto_supervisor"
NAMESPACE = uuid.UUID("6c1f3a52-7d4e-4f0b-9a51-0c7a2d9e4b10")
# Namespace com que o Agent Server gera o assistant padrão de cada grafo do langgraph.json.
SERVER_GRAPH_NAMESPACE = uuid.UUID("6ba7b821-9dad-11d1-80b4-00c04fd430c8")
OPTION_KEYS = ("routing", "human_review", "verify", "research_transport", "max_revisions")
ASSISTANTS = {
    "supervisor-on-risk": ("Supervisor com verificação; revisão humana só quando há risco (padrão).",
                           {"routing": "auto", "human_review": "on_risk", "verify": True}),
    "supervisor-always-review": ("Supervisor com verificação; toda resposta passa por revisor humano.",
                                 {"routing": "auto", "human_review": "always", "verify": True}),
    "supervisor-no-verification": ("Configuração B do Stage 2: sempre delega, sem verificação (comparação).",
                                   {"routing": "delegate", "human_review": "off", "verify": False}),
    "single-agent": ("Só o agente único (grafo ReAct com verificação), sem especialistas.",
                     {"routing": "direct", "human_review": "on_risk", "verify": True}),
}


def assistant_id(name: str) -> str:
    return str(uuid.uuid5(NAMESPACE, name))


# O assistant padrão não tem configuração própria: valem os padrões do servidor (``HITL_MODE`` etc.).
_BY_ID = {assistant_id(name): config for name, (_, config) in ASSISTANTS.items()} | {
    str(uuid.uuid5(SERVER_GRAPH_NAMESPACE, GRAPH_ID)): {}}


def client_options(assistant: str) -> dict | None:
    """Configuração imposta a um cliente nesse assistant; ``None`` se ele não é liberado para clientes.

    Todas as chaves vêm preenchidas: ``None`` = padrão do servidor, e apaga o valor que a thread tenha guardado de um
    run anterior. Assistants sem revisão humana ou fora do catálogo são só para operadores.
    """
    config = _BY_ID.get(assistant)
    if config is None or config.get("human_review") == "off":
        return None
    return {key: config.get(key) for key in OPTION_KEYS}
