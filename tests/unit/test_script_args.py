"""Scripts do Agent Server: tokens pelo ambiente e evidência que não sobrescreve outra (``scripts/script_args.py``)."""

import argparse
import sys
from datetime import UTC, datetime

import pytest

from app.config import PROJECT_ROOT

sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
from script_args import add_evidence_args, add_token_args, evidence_paths, resolve_tokens  # noqa: E402


def parser(user: bool = True) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser()
    add_token_args(p, user=user)
    add_evidence_args(p, "agent-server-smoke")
    return p


def test_tokens_come_from_the_environment_and_flags_win(monkeypatch):
    monkeypatch.setenv("PLATFORM_USER_TOKEN", "env-user")
    monkeypatch.setenv("PLATFORM_REVIEWER_TOKEN", "env-rev")
    p = parser()
    args = p.parse_args(["--user-token", "flag-user"])
    resolve_tokens(p, args)
    assert (args.user_token, args.reviewer_token) == ("flag-user", "env-rev")
    setup = parser(user=False)
    args = setup.parse_args(["--token", "flag-rev"])  # alias antigo do platform_setup
    resolve_tokens(setup, args)
    assert args.reviewer_token == "flag-rev" and not hasattr(args, "user_token")


def test_missing_token_is_a_clear_error_without_values(monkeypatch, capsys):
    monkeypatch.delenv("PLATFORM_USER_TOKEN", raising=False)
    monkeypatch.setenv("PLATFORM_REVIEWER_TOKEN", "segredo-do-revisor")
    p = parser()
    with pytest.raises(SystemExit):
        resolve_tokens(p, p.parse_args([]))
    err = capsys.readouterr().err
    assert "PLATFORM_USER_TOKEN" in err and "segredo-do-revisor" not in err


def test_evidence_name_is_dated_and_existing_files_are_not_overwritten(tmp_path, capsys):
    p = parser()
    jsonl, log = evidence_paths(p, p.parse_args(["--out", str(tmp_path)]), ".jsonl", ".log")
    assert jsonl.name == f"{datetime.now(UTC):%Y-%m-%d}-agent-server-smoke.jsonl" and log.suffix == ".log"

    (tmp_path / "etapa-20-agent-server-smoke.log").write_text("histórico")
    with pytest.raises(SystemExit):
        evidence_paths(p, p.parse_args(["--out", str(tmp_path), "--name", "etapa-20-agent-server-smoke"]),
                       ".jsonl", ".log")
    assert "evidência já existe" in capsys.readouterr().err
    args = p.parse_args(["--out", str(tmp_path), "--name", "etapa-20-agent-server-smoke", "--overwrite"])
    assert evidence_paths(p, args, ".log")[0].read_text() == "histórico"  # só libera; quem grava é o script
