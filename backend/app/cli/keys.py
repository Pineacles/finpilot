"""Agent key commands: create (key printed once), list, revoke."""

import argparse
import re

from sqlalchemy import select

from app.cli.context import CliError, Context
from app.core.tokens import is_uuid
from app.models.agent_key import AgentKey
from app.models.enums import ActorKind, AgentScope
from app.services.actor import Actor
from app.services.auth import agent_keys

NAME_MAX = 100
SOURCE_PATTERN = r"^[a-z0-9_]{1,32}$"


def _positive_days(value: str) -> int:
    days = int(value)
    if days < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return days


def _source(value: str) -> str:
    if not re.fullmatch(SOURCE_PATTERN, value):
        raise argparse.ArgumentTypeError("use 1 to 32 characters from a-z, 0-9 and _")
    return value


async def create_agent_key(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    scope = AgentScope(args.scope)
    if scope == AgentScope.INGEST and not args.ingest_source:
        raise CliError("ingest keys need --ingest-source (the source the key is bound to)")
    if scope != AgentScope.INGEST and args.ingest_source:
        raise CliError("--ingest-source is only for ingest keys")
    if not 1 <= len(args.name) <= NAME_MAX:
        raise CliError(f"name must be 1 to {NAME_MAX} characters")
    try:
        key, row = await agent_keys.create_key(
            ctx.db,
            Actor(kind=ActorKind.CLI, user_id=user.id),
            name=args.name,
            scope=scope,
            ingest_source=args.ingest_source,
            expires_days=None if args.no_expiry else (args.expires_days or agent_keys.DEFAULT_EXPIRY_DAYS),
            now=ctx.now(),
        )
    except agent_keys.AgentKeyError as exc:
        raise CliError(str(exc)) from exc
    ctx.say(f"agent key {row.id} ({scope.value}) created for {user.email}")
    ctx.say("Copy it now, it is shown only once and only its hash is stored:")
    ctx.say(key)
    return 0


async def list_agent_keys(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    rows = await agent_keys.list_keys(ctx.db, user.id)
    ctx.say("id\tprefix\tname\tscope\tsource\texpires\tlast_used\trevoked")
    for r in rows:
        ctx.say(
            "\t".join(
                [
                    r.id,
                    r.prefix,
                    r.name,
                    r.scope,
                    r.ingest_source or "-",
                    _when(r.expires_at),
                    _when(r.last_used_at),
                    _when(r.revoked_at),
                ]
            )
        )
    await ctx.audit("agent_key.list", user, after={"count": len(rows)})
    return 0


def _when(value: object) -> str:
    return value.isoformat(timespec="seconds") if hasattr(value, "isoformat") else "-"


async def revoke_agent_key(ctx: Context, args: argparse.Namespace) -> int:
    row = None
    if is_uuid(args.id):
        row = (await ctx.db.execute(select(AgentKey).where(AgentKey.id == args.id))).scalar_one_or_none()
    if row is None:
        raise CliError(f"no agent key with id {args.id}")
    await agent_keys.revoke_key(ctx.db, Actor(kind=ActorKind.CLI, user_id=row.user_id), row.id, ctx.now())
    ctx.say(f"revoked agent key {row.id} ({row.prefix}...)")
    return 0


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("create-agent-key", help="create an agent key, printed once")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--scope", required=True, choices=[s.value for s in AgentScope])
    p.add_argument("--ingest-source", type=_source, help="required for ingest keys, e.g. viseca_push")
    expiry = p.add_mutually_exclusive_group()
    expiry.add_argument(
        "--expires-days",
        type=_positive_days,
        help=f"key expires after this many days (default: {agent_keys.DEFAULT_EXPIRY_DAYS})",
    )
    expiry.add_argument(
        "--no-expiry",
        action="store_true",
        help="key never expires (CLI only; the web UI always sets an expiry)",
    )
    p.set_defaults(handler=create_agent_key)

    p = sub.add_parser("list-agent-keys", help="list a user's agent keys")
    p.add_argument("--email", required=True)
    p.set_defaults(handler=list_agent_keys)

    p = sub.add_parser("revoke-agent-key", help="revoke an agent key by id")
    p.add_argument("--id", required=True)
    p.set_defaults(handler=revoke_agent_key)
