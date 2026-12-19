"""Cria (ou confere) os assistants do supervisor no LangGraph Agent Server.

Mesmo grafo (``crypto_supervisor``), configurações diferentes. IDs determinísticos (UUID5 do nome): rodar de novo não
duplica. Exige token de operador (um revisor de ``REVIEWER_TOKENS``), porque só operadores alteram assistants.

    PLATFORM_REVIEWER_TOKEN=<token-de-revisor> python scripts/platform_setup.py --url http://localhost:8123
"""

import argparse
import json
import sys
from pathlib import Path

from langgraph_sdk import get_sync_client

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.platform.assistants import ASSISTANTS, GRAPH_ID, assistant_id  # noqa: E402
from script_args import add_token_args, resolve_tokens  # noqa: E402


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
    add_token_args(parser, user=False)
    args = parser.parse_args()
    resolve_tokens(parser, args)
    client = get_sync_client(url=args.url, headers={"Authorization": f"Bearer {args.reviewer_token}"})
    ids = ensure_assistants(client)
    listed = client.assistants.search(graph_id=GRAPH_ID, limit=50)
    print(json.dumps({"created_or_existing": ids,
                      "listed": [{"name": a["name"], "assistant_id": a["assistant_id"],
                                  "configurable": (a.get("config") or {}).get("configurable")} for a in listed]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
