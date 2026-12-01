"""`rebalance-category-colors`: give a user's top spending categories six different colours."""

import argparse

from app.cli.context import Context
from app.services import colors
from app.services.user_time import user_today


async def rebalance_category_colors(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    today = await user_today(ctx.db, user.id)
    if args.dry_run:
        changes = await colors.plan_category_colors(ctx.db, user.id, today)
    else:
        changes = await colors.rebalance_category_colors(ctx.db, user.id, today)
    verb = "would change" if args.dry_run else "changed"
    ctx.say(f"{len(changes)} categories {verb} colour.")
    if args.dry_run:
        ctx.say("Dry run. Nothing was written.")
    await ctx.audit("colors.rebalance", user, after={"dry_run": args.dry_run, "changed": len(changes)})
    return 0


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "rebalance-category-colors",
        help="give the categories with the most spending in the last 12 months different colours",
    )
    p.add_argument("--email", required=True, help="the user whose categories are recoloured")
    p.add_argument("--dry-run", action="store_true", help="count what would change, write nothing")
    p.set_defaults(handler=rebalance_category_colors)
