"""`recategorize`: run the categorization chain again over the lines it filed itself."""

import argparse
import json
from pathlib import Path

from app.cli.context import CliError, Context
from app.services import classifier, recategorize


async def run(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    if args.restore:
        try:
            before = json.loads(Path(args.restore).read_text())
        except (OSError, ValueError) as exc:
            raise CliError(f"cannot read the undo file: {exc}") from exc
        done = await recategorize.restore(ctx.db, user.id, before)
        ctx.say(f"{done} lines put back as they were.")
        await ctx.audit("recategorize.restore", user, after={"lines": done})
        return 0
    if args.apply and not args.undo_file:
        raise CliError("--apply needs --undo-file, the file the state before is written to")
    # The model first: one trained on earlier guesses would repeat them in this very run.
    before = await classifier.train_classifier(ctx.db, user.id)
    ctx.say(f"classifier before the run: {before.get('status')}")
    result = await recategorize.rerun(ctx.db, user.id, apply=args.apply)
    verb = "changed" if args.apply else "would change"
    ctx.say(
        f"{result.looked_at} lines looked at (a person's choices are left alone); {verb} {result.changed}."
    )
    for (old, new), n in sorted(result.moves.items(), key=lambda kv: -kv[1])[: args.top]:
        ctx.say(f"  {n:5d}  {old} -> {new}")
    ctx.say("by method: " + ", ".join(f"{m} {n}" for m, n in result.by_method.most_common()))
    if not args.apply:
        ctx.say("Dry run. Add --apply --undo-file FILE to write it.")
        return 0
    Path(args.undo_file).write_text(json.dumps(result.before))
    stats = await classifier.train_classifier(ctx.db, user.id)
    ctx.say(f"undo file written ({len(result.before)} lines); classifier: {stats.get('status')}")
    await ctx.audit("recategorize.rerun", user, after={"changed": result.changed})
    return 0


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "recategorize",
        help="run the categorization chain again over automatically categorized lines (dry run by default)",
    )
    p.add_argument("--email", required=True, help="the user whose lines are filed again")
    p.add_argument("--apply", action="store_true", help="write the categories (default: count only)")
    p.add_argument("--undo-file", help="where --apply writes the state before")
    p.add_argument("--restore", help="put back the state of an undo file")
    p.add_argument("--top", type=int, default=40, help="how many category moves to list")
    p.set_defaults(handler=run)
