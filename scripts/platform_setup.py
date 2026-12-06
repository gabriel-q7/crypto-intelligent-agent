"""Cria (ou confere) os assistants do supervisor no LangGraph Agent Server.

Mesmo grafo (``crypto_supervisor``), configurações diferentes. IDs determinísticos (UUID5 do nome): rodar de novo não
duplica. Exige token de operador (um revisor de ``REVIEWER_TOKENS``), porque só operadores alteram assistants.

    python scripts/platform_setup.py --url http://localhost:8123 --token <token-de-revisor>
"""

import argparse
import json
import uuid

from langgraph_sdk import get_sync_client

GRAPH_ID = "crypto_supervisor"
NAMESPACE = uuid.UUID("6c1f3a52-7d4e-4f0b-9a51-0c7a2d9e4b10")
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


def ensure_assistants(client) -> dict[str, str]:
    ids = {}
    for name, (description, configurable) in ASSISTANTS.items():
        created = client.assistants.create(GRAPH_ID, config={"configurable": configurable}, name=name,
                                           assistant_id=assistant_id(name), if_exists="do_nothing",
                                           metadata={"stage": "4", "description": description})
        ids[name] = created["assistant_id"]
    return ids


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8123")
    parser.add_argument("--token", required=True, help="token de revisor/operador")
    args = parser.parse_args()
    client = get_sync_client(url=args.url, headers={"Authorization": f"Bearer {args.token}"})
    ids = ensure_assistants(client)
    listed = client.assistants.search(graph_id=GRAPH_ID, limit=50)
    print(json.dumps({"created_or_existing": ids,
                      "listed": [{"name": a["name"], "assistant_id": a["assistant_id"],
                                  "configurable": (a.get("config") or {}).get("configurable")} for a in listed]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
