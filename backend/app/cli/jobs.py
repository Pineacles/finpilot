"""`run-job`: a stub until the jobs runner lands (P2-05)."""

import argparse

from app.cli.context import Context

EXIT_UNAVAILABLE = 2


async def run_job(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email) if args.email else None
    await ctx.audit("job.run_requested", user, after={"job": args.name, "available": False})
    ctx.say(f"job runner is not available yet, {args.name!r} was not run")
    return EXIT_UNAVAILABLE


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("run-job", help="run one background job (not available yet)")
    p.add_argument("name")
    p.add_argument("--email")
    p.set_defaults(handler=run_job)
