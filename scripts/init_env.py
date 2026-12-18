"""Cria ou completa o .env com segredos aleatórios (make env). Só biblioteca padrão: roda no host.

- Sem .env: copia o .env.example e preenche os segredos vazios.
- Com .env: acrescenta só os segredos ausentes ou vazios. Valor já definido nunca é sobrescrito.
- ``--create-only`` (usado por ``make up``): só cria quando falta; um .env existente não é tocado.

Segredos: REVIEWER_TOKENS (revisor), PLATFORM_API_TOKENS (cliente do Agent Server, token diferente do revisor),
POSTGRES_PASSWORD e A2A_AUTH_TOKEN; REVIEWER_TOKEN e PLATFORM_USER_TOKEN (usados pelas interfaces) são o 1º token
de cada lista. Os valores não são impressos; só os nomes das variáveis.
"""

import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINE = re.compile(r"^(?P<key>[A-Z][A-Z0-9_]*)=(?P<value>.*)$")


def parse(text: str) -> dict[str, str]:
    return {m["key"]: m["value"].strip() for line in text.splitlines() if (m := LINE.match(line.strip()))}


def generated() -> dict[str, str]:
    reviewer, client = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    return {
        "REVIEWER_TOKENS": f"revisor-local:{reviewer}",
        "PLATFORM_API_TOKENS": f"cliente:{client}",
        "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
        "A2A_AUTH_TOKEN": secrets.token_urlsafe(32),
    }


# Token "puro" que as interfaces enviam, derivado do 1º par "nome:token" da lista correspondente. Fica no .env para o
# Compose entregá-lo às interfaces em qualquer forma de subir (docker compose up, make up, make platform-ui).
DERIVED = {"REVIEWER_TOKEN": "REVIEWER_TOKENS", "PLATFORM_USER_TOKEN": "PLATFORM_API_TOKENS"}


def first_token(pairs: str) -> str:
    first = pairs.split(",")[0]
    return first.split(":", 1)[1].strip() if ":" in first else ""


def fill(text: str, values: dict[str, str]) -> tuple[str, list[str]]:
    """Preenche as chaves vazias de ``values`` no texto; acrescenta no fim as que não existem. Os tokens derivados
    (``DERIVED``) vêm da lista já existente ou da recém-gerada."""
    current = parse(text)
    todo = {k: v for k, v in values.items() if not current.get(k)}
    for key, source in DERIVED.items():
        if not current.get(key) and (token := first_token(current.get(source) or todo.get(source, ""))):
            todo[key] = token
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = LINE.match(line.strip())
        if m and m["key"] in todo and not m["value"].strip():
            lines[i] = f"{m['key']}={todo[m['key']]}"
    present = parse("\n".join(lines))
    missing = [k for k in todo if k not in present]
    if missing:
        lines += ["", "# Segredos gerados por make env (scripts/init_env.py)"] + [f"{k}={todo[k]}" for k in missing]
    return "\n".join(lines) + "\n", list(todo)


def main() -> int:
    env, example = ROOT / ".env", ROOT / ".env.example"
    created = not env.exists()
    if not created and "--create-only" in sys.argv[1:]:
        return 0
    text = example.read_text(encoding="utf-8") if created else env.read_text(encoding="utf-8")
    had_password = bool(parse(text).get("POSTGRES_PASSWORD"))
    new_text, changed = fill(text, generated())
    if created or changed:
        env.write_text(new_text, encoding="utf-8")
        env.chmod(0o600)
    print(".env criado" if created else ".env já existe")
    print(f"segredos gerados: {', '.join(changed)}" if changed else "nenhum segredo faltando (nada alterado)")
    if not created and not had_password and "POSTGRES_PASSWORD" in changed:
        print("ATENÇÃO: se o volume postgres_data já existe, ele usa a senha antiga. Aplique a nova com:\n"
              "  make postgres-password")
    return 0


if __name__ == "__main__":
    sys.exit(main())
