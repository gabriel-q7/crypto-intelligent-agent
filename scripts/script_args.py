"""Argumentos comuns dos scripts do Agent Server: tokens pelo ambiente e evidência que não sobrescreve outra.

- Tokens: ``--user-token``/``--reviewer-token`` (ou ``--token``) caem nas variáveis ``PLATFORM_USER_TOKEN`` e
  ``PLATFORM_REVIEWER_TOKEN``. O Makefile passa os tokens só pelo ambiente (``docker compose run -e NOME``), para
  que o comando que o ``make`` imprime não mostre segredos.
- Evidência: o nome padrão leva a data UTC (``AAAA-MM-DD-<sufixo>``). Arquivo que já existe não é sobrescrito sem
  ``--overwrite``: as evidências de etapas fechadas (ex.: ``etapa-20-agent-server-smoke``) são registro histórico.
"""

import argparse
import os
from datetime import UTC, datetime
from pathlib import Path

USER_TOKEN_ENV = "PLATFORM_USER_TOKEN"
REVIEWER_TOKEN_ENV = "PLATFORM_REVIEWER_TOKEN"


def add_token_args(parser: argparse.ArgumentParser, user: bool = True) -> None:
    if user:
        parser.add_argument("--user-token", default=None, help=f"token de cliente (padrão: ${USER_TOKEN_ENV})")
    parser.add_argument("--reviewer-token", "--token", dest="reviewer_token", default=None,
                        help=f"token de revisor/operador (padrão: ${REVIEWER_TOKEN_ENV})")


def resolve_tokens(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Completa os tokens com o ambiente; erro claro (sem mostrar valores) quando faltar algum."""
    pairs = [("reviewer_token", REVIEWER_TOKEN_ENV)]
    if hasattr(args, "user_token"):
        pairs.insert(0, ("user_token", USER_TOKEN_ENV))
    for attr, env in pairs:
        value = getattr(args, attr) or os.getenv(env, "").strip()
        if not value:
            parser.error(f"token ausente: passe --{attr.replace('_', '-')} ou defina {env} (make env gera os tokens)")
        setattr(args, attr, value)


def add_evidence_args(parser: argparse.ArgumentParser, suffix: str) -> None:
    parser.add_argument("--out", default="docs/evidence/langgraph")
    parser.add_argument("--name", default=None, help=f"nome dos arquivos (padrão: AAAA-MM-DD-{suffix}, data UTC)")
    parser.add_argument("--overwrite", action="store_true", help="permite sobrescrever evidência existente")
    parser.set_defaults(evidence_suffix=suffix)


def evidence_paths(parser: argparse.ArgumentParser, args: argparse.Namespace, *extensions: str) -> list[Path]:
    """Caminhos da evidência; recusa sobrescrever arquivos existentes sem ``--overwrite``."""
    name = args.name or f"{datetime.now(UTC):%Y-%m-%d}-{args.evidence_suffix}"
    paths = [Path(args.out) / f"{name}{ext}" for ext in extensions]
    if (existing := [str(p) for p in paths if p.exists()]) and not args.overwrite:
        parser.error(f"evidência já existe: {', '.join(existing)}; use --name com outro nome ou --overwrite")
    return paths
