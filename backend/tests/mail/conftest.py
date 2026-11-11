from __future__ import annotations

import json

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.mail import imap_client
from app.models.user import User
from app.services import settings as settings_svc
from tests.ingest.test_live import bank
from tests.mail.fakes import AUTHSERV, PASSWORD, SENDER, FakeMailbox


async def configure(db: AsyncSession, user_id: str, **overrides: str) -> None:
    values = {
        "mail_imap_host": "imap.example.test",
        "mail_username": "me@example.test",
        "mail_password": PASSWORD,
        "mail_trusted_authserv": AUTHSERV,
        "mail_sender_overrides": json.dumps({"valiant_mail": SENDER}),
        **overrides,
    }
    for key, value in values.items():
        await settings_svc.set_setting(db, user_id, key, value)


@pytest.fixture
def box(monkeypatch: pytest.MonkeyPatch) -> FakeMailbox:
    mailbox = FakeMailbox()
    monkeypatch.setattr(imap_client, "default_client", mailbox.factory())
    return mailbox


@pytest_asyncio.fixture
async def mail_user(db: AsyncSession, user_id: str) -> User:
    """A user with a configured mailbox and one routable bank account (label `main`)."""
    await bank(db, user_id)
    await configure(db, user_id)
    user = await db.get(User, user_id)
    assert user is not None
    return user
