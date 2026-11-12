"""User commands: create, delete, reset-password, unlock, list."""

import argparse

from app.cli.context import CliError, Context
from app.services import classifier
from app.services.auth import admin
from app.services.auth.users import normalize_email


async def create_user(ctx: Context, args: argparse.Namespace) -> int:
    password = ctx.read_password(args)
    try:
        user = await admin.create_user(
            ctx.db,
            email=args.email,
            password=password,
            display_name=args.display_name,
            currency=args.currency,
            timezone=args.timezone,
            with_defaults=not args.no_defaults,
        )
    except admin.AdminError as exc:
        raise CliError(str(exc)) from exc
    ctx.say(f"created user {user.email} ({user.id})")
    return 0


async def delete_user(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    if not args.yes:
        ctx.say(f"This deletes {user.email} and everything they own (accounts, transactions, keys, ...).")
        try:
            typed = ctx.ask("Type the e-mail again to confirm: ")
        except EOFError:
            typed = ""
        if normalize_email(typed) != user.email:
            raise CliError("confirmation did not match, nothing was deleted")
    email = user.email
    user_id = await admin.delete_user(ctx.db, user)
    await ctx.db.commit()
    removed = classifier.remove_model(user_id)
    ctx.say(f"deleted user {email}" + (" and its classifier model" if removed else ""))
    return 0


async def reset_password(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    password = ctx.read_password(args)
    try:
        await admin.reset_password(
            ctx.db, user, password, revoke_agent_keys=args.revoke_agent_keys, now=ctx.now()
        )
    except admin.AdminError as exc:
        raise CliError(str(exc)) from exc
    ctx.say(f"password reset for {user.email}; all sessions ended and the lock cleared")
    return 0


async def unlock_user(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    was_locked = await admin.unlock_user(ctx.db, user)
    ctx.say(f"unlocked {user.email}" if was_locked else f"{user.email} was not locked")
    return 0


async def list_users(ctx: Context, args: argparse.Namespace) -> int:
    rows = await admin.list_users(ctx.db, ctx.now())
    ctx.say("email\tcreated\ttotp\tlocked_until\tagent_keys")
    for row in rows:
        locked = row.locked_until.isoformat(timespec="seconds") if row.locked_until else "-"
        ctx.say(
            f"{row.email}\t{row.created_at:%Y-%m-%d}\t{'on' if row.totp_enabled else 'off'}\t{locked}\t{row.agent_keys}"
        )
    await ctx.audit("user.list", after={"count": len(rows)})
    return 0


def _user_fields(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--email", required=True)


def _password_stdin(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the password from the first line of stdin instead of prompting",
    )


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("create-user", help="create a user with default categories and merchants")
    _user_fields(p)
    p.add_argument("--display-name", required=True)
    p.add_argument("--currency", help="base currency code (default: the configured DEFAULT_CURRENCY)")
    p.add_argument("--timezone", default="Europe/Zurich")
    p.add_argument("--no-defaults", action="store_true", help="skip default categories and merchants")
    _password_stdin(p)
    p.set_defaults(handler=create_user)

    p = sub.add_parser("delete-user", help="delete a user and everything they own")
    _user_fields(p)
    p.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    p.set_defaults(handler=delete_user)

    p = sub.add_parser("reset-password", help="set a new password, end all sessions, clear the lock")
    _user_fields(p)
    _password_stdin(p)
    p.add_argument(
        "--revoke-agent-keys", action="store_true", help="also revoke every agent key of the account"
    )
    p.set_defaults(handler=reset_password)

    p = sub.add_parser("unlock-user", help="clear failed logins and the lock")
    _user_fields(p)
    p.set_defaults(handler=unlock_user)

    p = sub.add_parser("list-users", help="list users")
    p.set_defaults(handler=list_users)
