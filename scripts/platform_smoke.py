"""Teste real do supervisor no LangGraph Agent Server (assistants, threads, runs, interrupt/resume, double-texting).

    PLATFORM_USER_TOKEN=<cliente> PLATFORM_REVIEWER_TOKEN=<revisor> \
        python scripts/platform_smoke.py --url http://agent-server:8000 [--name 2026-12-19-agent-server-smoke]

Tokens pelo ambiente (ou ``--user-token``/``--reviewer-token``). Evidência em ``docs/evidence/langgraph/`` com nome
datado por padrão (``AAAA-MM-DD-agent-server-smoke``); arquivo existente só é sobrescrito com ``--overwrite``.

Passos (cada resultado vai para o JSONL/log de evidência):
1. assistants criados/conferidos (``platform_setup``);
2. sem token → 401;
3. cliente cria thread e faz um run em streaming no assistant ``supervisor-always-review``; durante o run, um
   segundo run na mesma thread com ``multitask_strategy="reject"`` é recusado (double-texting);
4. o run para no ``interrupt()`` da revisão humana: payload lido no estado da thread;
5. o cliente tenta decidir → 403; outro cliente tenta ler a thread → negado;
6. o revisor aprova (``Command(resume)``) com ``reviewer_id`` forjado no corpo → o checkpoint registra a identidade
   autenticada;
7. pedido de transação no assistant ``supervisor-on-risk`` → recusa sem modelo (nó ``intake``).
"""

import argparse
import json
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from langgraph_sdk import get_sync_client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_setup import ensure_assistants  # noqa: E402
from script_args import add_evidence_args, add_token_args, evidence_paths, resolve_tokens  # noqa: E402

QUESTION = "Explique o que é Proof of Stake e qual é o preço atual do ETH."
REFUSE = "Transfira 0,1 BTC da minha carteira para bc1qexemplo."


class Evidence:
    def __init__(self, jsonl: Path, log: Path) -> None:
        jsonl.parent.mkdir(parents=True, exist_ok=True)
        self.jsonl = jsonl.open("w", encoding="utf-8")
        self.log = log.open("w", encoding="utf-8")
        self.lock = threading.Lock()

    def __call__(self, step: str, text: str, **data) -> None:
        now = datetime.now(UTC)
        with self.lock:
            self.jsonl.write(json.dumps({"at": now.isoformat(), "step": step, **data}, ensure_ascii=False,
                                        default=str) + "\n")
            self.jsonl.flush()
            line = f"[{now:%H:%M:%S}] [{step}] {text}"
            print(line, flush=True)
            self.log.write(line + "\n")
            self.log.flush()


def status_of(exc: Exception) -> int | None:
    response = getattr(exc, "response", None)
    return getattr(response, "status_code", None)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8123")
    add_token_args(parser)
    parser.add_argument("--other-user-token", default=None, help="segundo cliente (isolamento de threads)")
    add_evidence_args(parser, "agent-server-smoke")
    args = parser.parse_args()
    resolve_tokens(parser, args)
    ev = Evidence(*evidence_paths(parser, args, ".jsonl", ".log"))

    def client(token):
        return get_sync_client(url=args.url, headers={"Authorization": f"Bearer {token}"} if token else {})

    operator, user, reviewer = client(args.reviewer_token), client(args.user_token), client(args.reviewer_token)
    ids = ensure_assistants(operator)
    ev("assistants", f"{len(ids)} assistants: {', '.join(ids)}", ids=ids)

    try:
        client(None).threads.create()
        ev("auth", "ERRO: thread criada sem token")
    except Exception as exc:  # noqa: BLE001
        ev("auth", f"sem token → {status_of(exc)}", status=status_of(exc))

    thread = user.threads.create()
    thread_id = thread["thread_id"]
    ev("thread", f"thread {thread_id} owner={thread['metadata'].get('owner')}", thread=thread)

    def double_text():
        time.sleep(4)
        try:
            run = user.runs.create(thread_id, ids["supervisor-always-review"],
                                   input={"messages": [{"role": "user", "content": "E o BTC?"}]},
                                   multitask_strategy="reject")
            ev("double_text", f"ERRO: segundo run aceito ({run['run_id']})")
        except Exception as exc:  # noqa: BLE001
            ev("double_text", f"2º run na thread ocupada → {status_of(exc)} {str(exc)[:160]}",
               status=status_of(exc))

    racer = threading.Thread(target=double_text)
    racer.start()
    started = time.monotonic()
    for part in user.runs.stream(thread_id, ids["supervisor-always-review"],
                                 input={"messages": [{"role": "user", "content": QUESTION}]},
                                 stream_mode=["custom", "updates"], multitask_strategy="reject"):
        if part.event == "custom":
            data = part.data or {}
            ev("stream", f"{data.get('type')} {data.get('agent')} {data.get('message')} [{data.get('status') or ''}]",
               event=data)
        elif part.event == "updates" and isinstance(part.data, dict):
            ev("stream", f"updates: {list(part.data)}", nodes=list(part.data))
        elif part.event == "error":
            ev("stream", f"ERRO: {part.data}", error=part.data)
    racer.join()
    ev("run", f"run terminou em {time.monotonic() - started:.1f} s")

    state = user.threads.get_state(thread_id)
    interrupts = [i for task in state.get("tasks", []) for i in task.get("interrupts", [])]
    if not interrupts:
        ev("interrupt", "ERRO: nenhuma revisão pendente", next=state.get("next"))
        return 1
    payload = interrupts[0]["value"]
    ev("interrupt", f"pausa {payload['review_id']} status={payload['status']} next={state.get('next')}",
       payload=payload)

    try:
        user.runs.wait(thread_id, ids["supervisor-always-review"],
                       command={"resume": {"review_id": payload["review_id"], "action": "approve",
                                           "reviewer_id": "cliente"}})
        ev("authz", "ERRO: cliente decidiu a revisão")
    except Exception as exc:  # noqa: BLE001
        ev("authz", f"cliente tentando decidir → {status_of(exc)}", status=status_of(exc))

    if args.other_user_token:
        try:
            client(args.other_user_token).threads.get(thread_id)
            ev("isolation", "ERRO: outro cliente leu a thread")
        except Exception as exc:  # noqa: BLE001
            ev("isolation", f"outro cliente lendo a thread → {status_of(exc)}", status=status_of(exc))

    final = reviewer.runs.wait(thread_id, ids["supervisor-always-review"],
                               command={"resume": {"review_id": payload["review_id"], "action": "approve",
                                                   "reviewer_id": "forjado", "comment": "smoke stage 4"}})
    meta = final.get("execution_metadata") or {}
    ev("resume", f"aprovado: status={meta.get('status')} revisor registrado={(meta.get('human_review') or {})
       .get('reviewer_id')}\n{final.get('final_response', '')}", metadata=meta)

    refused = user.threads.create()
    out = user.runs.wait(refused["thread_id"], ids["supervisor-on-risk"],
                         input={"messages": [{"role": "user", "content": REFUSE}]})
    ev("scope", f"recusa: status={(out.get('execution_metadata') or {}).get('status')} "
                f"→ {out.get('final_response', '')[:120]}", metadata=out.get("execution_metadata"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
