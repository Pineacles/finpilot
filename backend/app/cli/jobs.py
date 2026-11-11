"""`run-job`: run one background job now and print its result (plan C.5).

Per-user jobs run for every user, or for one with `--email`. Each run is recorded in
`job_runs` exactly like a scheduled run, and the result printed here is that record.
"""

import argparse

from sqlalchemy import select

from app.cli.context import CliError, Context
from app.jobs.registry import Job, all_jobs
from app.jobs.runner import execute_job
from app.models.user import User

EXIT_FAILED = 1


def _line(job: str, user: str | None, status: str, items: int, error: str | None) -> str:
    who = f" user={user}" if user else ""
    tail = f" {error}" if error else ""
    return f"{job}{who}: {status} items={items}{tail}"


async def _targets(ctx: Context, job: Job, email: str | None) -> list[str | None]:
    if not job.per_user:
        if email:
            raise CliError(f"{job.name} is not a per-user job, drop --email")
        return [None]
    if email:
        return [(await ctx.find_user(email)).id]
    return list((await ctx.db.execute(select(User.id).order_by(User.created_at))).scalars().all())


async def run_job(ctx: Context, args: argparse.Namespace) -> int:
    jobs = all_jobs()
    job = jobs.get(args.name)
    if job is None:
        raise CliError(f"unknown job {args.name!r}; known jobs: {', '.join(sorted(jobs))}")
    user = await ctx.find_user(args.email) if args.email else None
    failed = 0
    for user_id in await _targets(ctx, job, args.email):
        outcome = await execute_job(ctx.db, job, user_id, clock=ctx.now, manual=True)
        failed += outcome.status == "failed"
        ctx.say(_line(job.name, user_id, outcome.status, outcome.items, outcome.error))
    await ctx.audit("job.run", user, after={"job": job.name, "failed": failed})
    return EXIT_FAILED if failed else 0


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("run-job", help="run one background job now and print its result")
    p.add_argument("name", help="job name, for example portfolio_snapshot")
    p.add_argument("--email", help="run a per-user job for this user only")
    p.set_defaults(handler=run_job)
