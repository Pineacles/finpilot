"""`backfill-creditor-refs`: fill the QR reference of bank payments imported before it was stored."""

import argparse

from app.cli.context import Context
from app.services import creditor_backfill


async def backfill_creditor_refs(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    result = await creditor_backfill.backfill_creditor_refs(ctx.db, user.id, apply=args.apply)
    verb = "filled" if args.apply else "would fill"
    ctx.say(
        f"{result.batches} stored camt files read ({result.unreadable} unreadable); "
        f"{result.lines_with_reference} lines carry a reference: {verb} {result.rows_filled} rows, "
        f"{result.rows_already_set} already had it, {result.lines_without_row} have no row."
    )
    if not args.apply:
        ctx.say("Dry run. Add --apply to write it.")
    await ctx.audit(
        "backfill.creditor_refs", user, after={"applied": args.apply, "filled": result.rows_filled}
    )
    return 0


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "backfill-creditor-refs",
        help="fill the creditor (QR) reference of stored bank payments from their stored camt files",
    )
    p.add_argument("--email", required=True, help="the user whose rows are filled")
    p.add_argument("--apply", action="store_true", help="write the references (default: count only)")
    p.set_defaults(handler=backfill_creditor_refs)
