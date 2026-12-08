"""`python -m app.cli`: user lifecycle and operator commands (plan D.10).

Passwords are never accepted as arguments: they are prompted with getpass (twice) or read
from the first line of stdin with `--password-stdin`. Every command writes an audit row
with `actor_kind = 'cli'`. Commands are thin: the logic lives in `app.services`.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.cli.context import Context

CHECK_CONFIG = "check-config"


def build_parser() -> argparse.ArgumentParser:
    # Imported here, not at module level: `check-config` must run (and report) even when the
    # configuration is so broken that importing the app's settings fails.
    from app.cli import backfill, colors, demo, instrument_types, jobs, keys, recategorize, totp, users

    parser = argparse.ArgumentParser(prog="python -m app.cli", description="FinPilot operator commands")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for module in (users, totp, keys, demo, jobs, backfill, instrument_types, colors, recategorize):
        module.register(sub)
    sub.add_parser(CHECK_CONFIG, help="validate the environment as startup does (no database needed)")
    return parser


async def execute(ctx: "Context", args: argparse.Namespace) -> int:
    """Run one parsed command on `ctx` and commit. Errors roll back and return exit code 1."""
    from app.cli.context import CliError
    from app.services.auth.admin import AdminError

    try:
        code: int = await args.handler(ctx, args)
        await ctx.db.commit()
        return code
    except (CliError, AdminError) as exc:
        await ctx.db.rollback()
        print(f"error: {exc}", file=ctx.err)
        return 1


async def _run(args: argparse.Namespace) -> int:
    from app.cli.context import Context
    from app.core.database import async_session, engine

    try:
        async with async_session() as db:
            return await execute(Context(db=db), args)
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    words = list(sys.argv[1:] if argv is None else argv)
    if words[:1] == [CHECK_CONFIG]:
        from app.cli.check_config import check

        return check()
    args = build_parser().parse_args(words)
    return asyncio.run(_run(args))
