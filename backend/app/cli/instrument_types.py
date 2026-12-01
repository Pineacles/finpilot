"""`backfill-instrument-types`: set the instrument type (etf, stock, ...) of holdings imported earlier."""

import argparse
from pathlib import Path

from sqlalchemy import select

from app.cli.context import CliError, Context
from app.models.user import User
from app.services import instrument_type_backfill as backfill


async def backfill_instrument_types(ctx: Context, args: argparse.Namespace) -> int:
    if args.file and not args.email:
        raise CliError("--file needs --email: a file belongs to one user")
    files: list[tuple[str, bytes]] = []
    for name in args.file or []:
        try:
            files.append((Path(name).name, Path(name).read_bytes()))
        except OSError as exc:
            raise CliError(f"cannot read {Path(name).name}") from exc
    if args.email:
        users = [await ctx.find_user(args.email)]
    else:
        users = list((await ctx.db.execute(select(User).order_by(User.created_at))).scalars().all())
    total = backfill.BackfillResult()
    for user in users:
        one = await backfill.backfill_user(ctx.db, user.id, apply=not args.dry_run, extra_files=files)
        for field in ("batches", "purged", "unreadable", "symbols", "changed"):
            setattr(total, field, getattr(total, field) + getattr(one, field))
    verb = "would set" if args.dry_run else "set"
    ctx.say(
        f"{len(users)} users, {total.batches} stored Saxo imports read "
        f"({total.purged} skipped: raw file purged or never kept, {total.unreadable} unreadable); "
        f"{total.symbols} symbols carry a type: {verb} {total.changed}."
    )
    if args.dry_run:
        ctx.say("Dry run. Nothing was written.")
    await ctx.audit(
        "backfill.instrument_types",
        users[0] if args.email else None,
        after={"dry_run": args.dry_run, "changed": total.changed},
    )
    return 0


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "backfill-instrument-types",
        help="set the instrument type (etf, stock, ...) of Saxo holdings from their stored import files",
    )
    p.add_argument("--email", help="only this user (default: every user)")
    p.add_argument("--dry-run", action="store_true", help="count what would change, write nothing")
    p.add_argument(
        "--file",
        action="append",
        help="also read this Saxo export file (repeatable): for imports whose stored copy is gone",
    )
    p.set_defaults(handler=backfill_instrument_types)
