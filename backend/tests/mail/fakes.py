"""An in-process stand-in for an IMAP server: a mailbox plus a client class with the `imaplib` surface
the reader uses. It records every command so tests can assert that nothing is ever modified."""

from __future__ import annotations

import imaplib
import re
from dataclasses import dataclass, field
from email.message import EmailMessage

SENDER = "noreply@bank.example"
AUTHSERV = "mx.example.test"
BODY = "Belastung von CHF 30.02 auf dem Konto main. Neuer Saldo CHF 6'170.84."
PASSWORD = "s3cret-pass-xyz"


def make_mail(
    *,
    sender: str = SENDER,
    body: str = BODY,
    message_id: str = "<m1@bank.example>",
    dkim_domain: str | None = "bank.example",
    authserv: str = AUTHSERV,
    html: str | None = None,
    subject: str = "Notification",
    extra: dict[str, str] | None = None,
) -> bytes:
    msg = EmailMessage()
    if dkim_domain is not None:
        msg["Authentication-Results"] = (
            f"{authserv}; dkim=pass header.i=@{dkim_domain} header.s=sel; spf=pass"
        )
    else:
        msg["Authentication-Results"] = f"{authserv}; spf=pass"
    msg["From"] = f"Bank <{sender}>"
    msg["To"] = "me@example.test"
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    msg["Date"] = "Mon, 02 Nov 2026 10:00:00 +0000"
    for key, value in (extra or {}).items():
        msg[key] = value
    if html is not None:
        msg.set_content("x")
        msg.clear_content()
        msg.add_alternative(html, subtype="html")
    else:
        msg.set_content(body)
    return msg.as_bytes()


@dataclass
class FakeMailbox:
    uidvalidity: int = 7
    messages: dict[int, bytes] = field(default_factory=dict)
    sizes: dict[int, int] = field(default_factory=dict)  # override the reported size of a uid
    login_error: bool = False
    connect_error: BaseException | None = None
    fail_fetch_uid: int | None = None  # a connection drop while downloading this uid
    slow_s: float = 0.0
    commands: list[tuple[str, str]] = field(default_factory=list)
    downloaded: list[int] = field(default_factory=list)

    @property
    def uidnext(self) -> int:
        return max(self.messages, default=0) + 1

    def add(self, raw: bytes, uid: int | None = None) -> int:
        uid = uid or self.uidnext
        self.messages[uid] = raw
        return uid

    def factory(self):
        def make(cfg):
            if self.connect_error is not None:
                raise self.connect_error
            return FakeClient(self)

        return make


class FakeClient:
    def __init__(self, box: FakeMailbox) -> None:
        self.box = box
        self._untagged: dict[str, list[bytes]] = {}

    def login(self, user: str, password: str) -> tuple[str, list[bytes]]:
        self.box.commands.append(("LOGIN", ""))
        if self.box.login_error:
            raise imaplib.IMAP4.error(f"[AUTHENTICATIONFAILED] bad {password} for {user}")
        return "OK", [b"ok"]

    def select(self, mailbox: str, readonly: bool = False) -> tuple[str, list[bytes]]:
        self.box.commands.append(("EXAMINE" if readonly else "SELECT", mailbox))
        self._untagged = {
            "UIDVALIDITY": [str(self.box.uidvalidity).encode()],
            "UIDNEXT": [str(self.box.uidnext).encode()],
        }
        return "OK", [b"1"]

    def response(self, code: str) -> tuple[str, list[bytes | None]]:
        return code, list(self._untagged.pop(code, [None]))

    def uid(self, command: str, *args: str) -> tuple[str, list]:
        import time

        if self.box.slow_s:
            time.sleep(self.box.slow_s)
        command = command.upper()
        self.box.commands.append((f"UID {command}", " ".join(args)))
        if command == "SEARCH":
            return self._search(args[0])
        if command == "FETCH":
            return self._fetch(args[0], args[1])
        raise AssertionError(f"unexpected command {command}")

    def _search(self, criteria: str) -> tuple[str, list]:
        uids = sorted(self.box.messages)
        found = re.search(r"UID (\d+):\*", criteria)
        if found:
            floor = int(found.group(1))
            uids = [u for u in uids if u >= floor] or uids[-1:]  # `N:*` always includes the highest
        return "OK", [" ".join(map(str, uids)).encode()]

    def _fetch(self, uids: str, items: str) -> tuple[str, list]:
        wanted = [int(u) for u in uids.split(",")]
        if "RFC822.SIZE" in items:
            rows = [
                f"{i} (UID {u} RFC822.SIZE {self.box.sizes.get(u, len(self.box.messages[u]))})".encode()
                for i, u in enumerate(wanted, 1)
            ]
            return "OK", rows
        assert "BODY.PEEK[]" in items, "a read-only client must use BODY.PEEK"
        uid = wanted[0]
        if self.box.fail_fetch_uid == uid:
            raise TimeoutError("timed out")
        self.box.downloaded.append(uid)
        raw = self.box.messages[uid]
        return "OK", [(f"1 (UID {uid} BODY[] {{{len(raw)}}}".encode(), raw), b")"]

    def close(self) -> None:
        self.box.commands.append(("CLOSE", ""))

    def logout(self) -> tuple[str, list[bytes]]:
        return "BYE", [b"bye"]
