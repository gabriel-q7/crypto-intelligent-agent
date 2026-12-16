"""Autenticação e autorização do LangGraph Agent Server (``langgraph.json`` → ``auth``).

Mesmas regras da API própria do Stage 3, agora sobre os recursos da plataforma:

- ``Authorization: Bearer <token>``. Tokens de cliente em ``PLATFORM_API_TOKENS`` e de revisor em
  ``REVIEWER_TOKENS`` (``identidade:token``), comparados em tempo constante. Sem token → 401; token desconhecido →
  401. Sem tokens cadastrados ninguém entra (falha fechada).
- Cada thread pertence a quem a criou (``metadata.owner``); clientes só veem e executam nas próprias threads.
  Revisores (permissão ``review``) acessam todas, porque decidem sobre turnos de outros usuários.
- Retomar um ``interrupt()`` (run com ``command.resume``) exige permissão ``review``. O ``reviewer_id`` da decisão é
  sobrescrito com a identidade autenticada: nunca vem do corpo da requisição.
- Clientes não escolhem a configuração do grafo: a do assistant é imposta em cada run (``enforce_client_run``), e só
  valem os assistants liberados em ``app/platform/assistants.py``. Também não usam ``command`` nem escrevem no estado
  da thread, porque os dois permitem pular a revisão humana.
"""

import hmac

from langgraph_sdk import Auth

from app.config import get_governance_settings
from app.platform.assistants import client_options

auth = Auth()

REVIEW = "review"


def _lookup(token: str, table: dict[str, str]) -> str | None:
    found = None
    for known, identity in table.items():
        if hmac.compare_digest(known.encode(), token.encode()):
            found = identity
    return found


def resolve_user(authorization: str | None) -> dict:
    """Identidade e permissões a partir do cabeçalho (exceção HTTP 401 se inválido)."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Auth.exceptions.HTTPException(status_code=401, detail="token ausente (Authorization: Bearer ...)")
    token = authorization.split(" ", 1)[1].strip()
    settings = get_governance_settings()
    if reviewer := _lookup(token, settings.reviewers()):
        return {"identity": f"reviewer:{reviewer}", "display_name": reviewer, "permissions": ["ask", REVIEW]}
    if user := _lookup(token, settings.api_users()):
        return {"identity": f"user:{user}", "display_name": user, "permissions": ["ask"]}
    raise Auth.exceptions.HTTPException(status_code=401, detail="token não autorizado")


def is_reviewer(ctx) -> bool:
    return REVIEW in (getattr(ctx, "permissions", None) or [])


def owner_filter(ctx) -> dict | None:
    """Filtro de leitura: revisor vê tudo; cliente, só o que é dele."""
    return None if is_reviewer(ctx) else {"owner": ctx.user.identity}


def guard_resume(ctx, value: dict) -> None:
    """Run que retoma uma revisão humana: só revisor; ``reviewer_id`` = identidade autenticada."""
    command = (value.get("kwargs") or {}).get("command") or value.get("command")
    if not command or command.get("resume") is None:
        return
    if not is_reviewer(ctx):
        raise Auth.exceptions.HTTPException(status_code=403, detail="só revisores decidem revisões humanas")
    resume = command["resume"]
    if isinstance(resume, dict):
        resume["reviewer_id"] = ctx.user.display_name


def enforce_client_run(ctx, value: dict) -> None:
    """Run de cliente: configuração do assistant imposta e ``command`` recusado. Revisores (operadores) ficam livres.

    Impor (em vez de recusar valores diferentes) também desfaz a configuração que a thread guardou de outro run.
    """
    if is_reviewer(ctx):
        return
    kwargs = value.setdefault("kwargs", {})
    if kwargs.get("command") or value.get("command"):
        raise Auth.exceptions.HTTPException(status_code=403, detail="command é restrito a revisores")
    options = client_options(str(value.get("assistant_id")))
    if options is None:
        raise Auth.exceptions.HTTPException(status_code=403, detail="assistant restrito a operadores")
    if not kwargs.get("config"):
        kwargs["config"] = {}
    if not kwargs["config"].get("configurable"):
        kwargs["config"]["configurable"] = {}
    kwargs["config"]["configurable"].update(options)
    if kwargs.get("context"):  # o servidor copia context para configurable
        kwargs["context"].update(options)


def guard_state_write(ctx, value: dict) -> None:
    """Escrita direta no estado (``POST /threads/{id}/state``): só revisor.

    O servidor a anuncia como ``threads.update`` só com o ``thread_id``; mudança de metadados traz ``metadata`` e
    cancelamento de run traz ``action``.
    """
    if not is_reviewer(ctx) and value.get("metadata") is None and value.get("action") is None:
        raise Auth.exceptions.HTTPException(status_code=403, detail="só revisores alteram o estado da thread")


@auth.authenticate
async def authenticate(authorization: str | None) -> dict:
    return resolve_user(authorization)


@auth.on.threads.create
async def on_thread_create(ctx: Auth.types.AuthContext, value: Auth.types.on.threads.create.value):
    # Mutar o dicionário original: o servidor guarda a referência que passou ao handler ({} vazio é falsy, então
    # não trocar por um novo objeto).
    if value.get("metadata") is None:
        value["metadata"] = {}
    value["metadata"]["owner"] = ctx.user.identity


@auth.on.threads.create_run
async def on_create_run(ctx: Auth.types.AuthContext, value: Auth.types.on.threads.create_run.value):
    guard_resume(ctx, value)
    enforce_client_run(ctx, value)
    return owner_filter(ctx)


@auth.on.threads.update
async def on_thread_update(ctx: Auth.types.AuthContext, value: Auth.types.on.threads.update.value):
    guard_state_write(ctx, value)
    return owner_filter(ctx)


@auth.on.threads
async def on_threads(ctx: Auth.types.AuthContext, value: dict):
    return owner_filter(ctx)


@auth.on.assistants
async def on_assistants(ctx: Auth.types.AuthContext, value: dict):
    # Assistants são configuração do sistema: leitura para todos, alteração só por revisores (operadores).
    if ctx.action in {"create", "update", "delete"} and not is_reviewer(ctx):
        raise Auth.exceptions.HTTPException(status_code=403, detail="só operadores alteram assistants")
    return None


@auth.on.store
async def on_store(ctx: Auth.types.AuthContext, value: dict):
    raise Auth.exceptions.HTTPException(status_code=403, detail="store não é exposto")


@auth.on.crons
async def on_crons(ctx: Auth.types.AuthContext, value: dict):
    raise Auth.exceptions.HTTPException(status_code=403, detail="crons não são expostos")
