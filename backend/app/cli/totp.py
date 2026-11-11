"""TOTP management for a user: enable (prints the otpauth URI), disable, new recovery codes."""

import argparse

from app.cli.context import CliError, Context
from app.services.auth import admin


async def enable_totp(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    try:
        if args.code:  # second step of a setup started earlier
            code = args.code
        else:
            secret, uri = await admin.begin_totp(ctx.db, user)
            ctx.say(
                f"Scan this in an authenticator app, or enter the secret by hand:\n{uri}\nsecret: {secret}"
            )
            code = ctx.ask("Current 6-digit code: ").strip()
        codes = await admin.finish_totp(ctx.db, user, code, ctx.now())
    except admin.AdminError as exc:
        await ctx.db.commit()  # a wrong code counts as a failed attempt, keep that record
        raise CliError(str(exc)) from exc
    ctx.say(f"TOTP enabled for {user.email}; all sessions ended. Recovery codes (shown once):")
    for c in codes:
        ctx.say(c)
    return 0


async def disable_totp(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    await admin.disable_totp(ctx.db, user)
    ctx.say(f"TOTP disabled for {user.email}; all sessions ended")
    return 0


async def new_recovery_codes(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    try:
        codes = await admin.new_recovery_codes(ctx.db, user)
    except admin.AdminError as exc:
        raise CliError(str(exc)) from exc
    ctx.say("New recovery codes (shown once, the old ones no longer work):")
    for c in codes:
        ctx.say(c)
    return 0


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("enable-totp", help="enroll TOTP for a user")
    p.add_argument("--email", required=True)
    p.add_argument("--code", help="finish a setup started earlier with this code (no new secret is made)")
    p.set_defaults(handler=enable_totp)
    p = sub.add_parser("disable-totp", help="remove TOTP and recovery codes")
    p.add_argument("--email", required=True)
    p.set_defaults(handler=disable_totp)
    p = sub.add_parser("new-recovery-codes", help="replace the recovery codes")
    p.add_argument("--email", required=True)
    p.set_defaults(handler=new_recovery_codes)
