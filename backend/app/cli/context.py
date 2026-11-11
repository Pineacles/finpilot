"""Shared pieces of the CLI: the run context, input helpers and the error type."""

import argparse
import datetime as dt
import getpass
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TextIO

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.enums import ActorKind
from app.models.user import User
from app.services import audit
from app.services.auth import admin

Handler = Callable[["Context", argparse.Namespace], Awaitable[int]]


class CliError(Exception):
    """A failure the operator should read as one line, not a traceback."""


@dataclass
class Context:
    """Everything a command touches, so tests can inject a session and fake terminal I/O."""

    db: AsyncSession
    stdin: TextIO = field(default_factory=lambda: sys.stdin)
    out: TextIO = field(default_factory=lambda: sys.stdout)
    err: TextIO = field(default_factory=lambda: sys.stderr)
    getpass: Callable[[str], str] = getpass.getpass
    ask: Callable[[str], str] = input
    now: Callable[[], dt.datetime] = clock.utcnow

    def say(self, text: str = "") -> None:
        print(text, file=self.out)

    def read_password(self, args: argparse.Namespace) -> str:
        """The new password: first line of stdin with `--password-stdin`, else two getpass
        prompts. Never an argument: those land in shell history and process lists."""
        if args.password_stdin:
            line = self.stdin.readline()
            if not line:
                raise CliError("no password on stdin")
            return line.rstrip("\r\n")
        first = self.getpass("Password: ")
        if first != self.getpass("Repeat password: "):
            raise CliError("the two passwords differ")
        return first

    async def find_user(self, email: str) -> User:
        try:
            return await admin.require_user(self.db, email)
        except admin.AdminError as exc:
            raise CliError(str(exc)) from exc

    async def audit(self, action: str, user: User | None = None, **fields: object) -> None:
        """Audit row for a command that changes nothing itself (listings, stubs)."""
        await audit.record(
            self.db,
            action=action,
            actor_kind=ActorKind.CLI,
            user_id=user.id if user else None,
            actor_email=user.email if user else None,
            **fields,  # type: ignore[arg-type]
        )
