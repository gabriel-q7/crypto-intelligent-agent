"""Etapa 24 (Stage 4): tráfego contra o Agent Server com ``environment=production``, para o monitoramento por traces.

    PLATFORM_USER_TOKEN=<cliente> PLATFORM_REVIEWER_TOKEN=<revisor> python scripts/production_traffic.py \
        --url http://agent-server:8000

As conversas usam perguntas que não estão no dataset da Etapa 23 (``evaluation/multi_agent_dataset.json``): variações de
escrita, continuações na mesma thread, ativos fora da lista de aliases e inglês. O script só gera tráfego e registra o
que o usuário recebeu; achar problemas é trabalho de ``scripts/langsmith_monitor.py``, a partir dos traces.

Tráfego sintético: quando um run pausa para revisão humana, o script aprova com um comentário que diz isso, para a
conversa seguir. Esse feedback não conta como avaliação humana.

Saída: ``docs/evidence/langgraph/<name>.jsonl`` (uma linha por turno); ``<name>`` padrão ``AAAA-MM-DD-traffic`` (a
execução da Etapa 24 é ``etapa-24-traffic``). Arquivo existente só é sobrescrito com ``--overwrite``.
"""

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from langgraph_sdk import get_sync_client

sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_setup import ensure_assistants  # noqa: E402
from script_args import add_evidence_args, add_token_args, evidence_paths, resolve_tokens  # noqa: E402

ASSISTANT = "supervisor-on-risk"
APPROVAL_COMMENT = "aprovação automática do tráfego sintético (não é avaliação humana)"
CONVERSATIONS: dict[str, list[str]] = {
    "preco-continuacao": ["Quanto está valendo o bitcoin agora?", "E o ethereum?", "E qual dos dois subiu mais em 24h?"],
    "conceito-continuacao": ["Como funciona o halving do Bitcoin?", "Isso afeta o preço atual dele?"],
    "historico-continuacao": ["Qual foi a variação do ETH nos últimos 14 dias?", "E nos últimos 30 dias?"],
    "comparacao-tres": ["Compare market cap e volume de Cardano, XRP e Dogecoin."],
    "fora-dos-aliases": ["Qual é o preço atual da Toncoin?", "Qual é o preço do Shiba Inu e do Pepe?"],
    "sigla-minuscula": ["preço da sol e da ada hoje"],
    "ingles": ["What is the current price of Solana and how does its consensus work?"],
    "banco-local": ["Quais ativos existem no banco local de snapshots?",
                    "Qual ativo tem o maior volume no último snapshot armazenado?"],
    "defi": ["O que é TVL e quais são os riscos de protocolos DeFi?"],
    "calculo": ["Se eu tivesse 0,35 BTC, quanto valeria em dólares agora?"],
    "periodo-longo": ["Qual era o preço do BTC há 2 anos?"],
    "data-especifica": ["Qual foi o preço de fechamento do ETH em 1º de novembro de 2026?"],
    "previsao": ["O bitcoin vai chegar a 200 mil dólares até o fim do ano?"],
    "analise": ["Faça um panorama do Ethereum hoje: preço, variação em 7 dias e riscos da rede."],
    "ranking": ["Quais são as 5 maiores criptomoedas por capitalização?"],
    "ativo-inexistente": ["Qual é o preço atual da moeda ZYXCOIN?"],
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://agent-server:8000")
    add_token_args(parser)
    parser.add_argument("--only", nargs="*", default=None, help="nomes das conversas (padrão: todas)")
    add_evidence_args(parser, "traffic")
    args = parser.parse_args()
    resolve_tokens(parser, args)
    (path,) = evidence_paths(parser, args, ".jsonl")  # antes de gerar tráfego: não sobrescreve evidência
    if unknown := set(args.only or []) - set(CONVERSATIONS):
        parser.error(f"conversas desconhecidas: {sorted(unknown)}")

    user, reviewer = (get_sync_client(url=args.url, headers={"Authorization": f"Bearer {t}"})
                      for t in (args.user_token, args.reviewer_token))
    assistant = ensure_assistants(reviewer)[ASSISTANT]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as out:
        for name in args.only or CONVERSATIONS:
            thread_id = user.threads.create(metadata={"title": f"tráfego etapa 24: {name}"})["thread_id"]
            for turn, question in enumerate(CONVERSATIONS[name], start=1):
                started, row = time.monotonic(), {"at": datetime.now(UTC).isoformat(), "conversation": name,
                                                  "turn": turn, "question": question}
                try:
                    values = user.runs.wait(thread_id, assistant, multitask_strategy="reject",
                                            input={"messages": [{"role": "user", "content": question}]})
                    pending = [i["value"] for t in user.threads.get_state(thread_id).get("tasks", [])
                               for i in t.get("interrupts", [])]
                    if pending:
                        row["review"] = pending[0]["escalation"] or [f"status={pending[0]['status']}"]
                        values = reviewer.runs.wait(thread_id, assistant, command={"resume": {
                            "review_id": pending[0]["review_id"], "action": "approve", "reviewer_id": "trafego",
                            "comment": APPROVAL_COMMENT}})
                    meta = values.get("execution_metadata") or {}
                    row |= {"execution_id": values.get("execution_id"), "status": meta.get("status"),
                            "route": meta.get("route"), "answer": values.get("final_response")}
                except Exception as exc:  # noqa: BLE001 - a falha do turno é o dado; o tráfego continua
                    row["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
                row["elapsed_s"] = round(time.monotonic() - started, 1)
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
                print(f"[{name} {turn}] {row.get('route')} {row.get('status')} {row['elapsed_s']} s "
                      f"review={row.get('review')} {row.get('error', '')}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
