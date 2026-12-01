"""Viseca "one" app notifications are routed by the card's last four digits: the Mastercard is the debit
card of the bank account (its notifications belong there and later merge with the bank's own card line),
the Visa belongs to the card account, an unknown card goes to review. Digits and names are invented."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select

from app.connectors.base import PushPayload
from app.ingest import live
from app.models.enums import ActorKind
from app.models.ledger import Notification
from app.services.actor import Actor
from tests.ingest.helpers import camt, entry, make_account, rows_of, run_import

AT = dt.datetime(2026, 3, 5, 9, 0, tzinfo=dt.UTC)
DEBIT = "1111"  # the bank account's debit Mastercard
VISA = "2222"


def push(merchant: str, amount: str, digits: str, eid: str) -> PushPayload:
    return PushPayload(
        source="viseca_push",
        app="ch.viseca.one",
        title="Transaction successful",
        text=f"{merchant} charged CHF {amount} to your Mastercard • • • • {digits}.",
        posted_at=AT,
        event_id=eid,
    )


async def setup(db, user_id):
    bank = await make_account(db, user_id, name="Bank", card_last4=DEBIT)
    visa = await make_account(db, user_id, name="Cumulus Visa", kind="card", iban=None, card_last4=VISA)
    return bank, visa


async def send(db, user_id, payload):
    return await live.ingest_push(db, Actor(kind=ActorKind.INGEST, user_id=user_id), payload)


async def test_each_card_goes_to_its_own_account(db, user_id):
    bank, visa = await setup(db, user_id)
    await send(db, user_id, push("Example Grocer", "23.15", DEBIT, "e1"))
    await send(db, user_id, push("Example Shop", "9.90", VISA, "e2"))
    assert [r.amount for r in await rows_of(db, bank.id)] == [Decimal("-23.15")]
    assert [r.amount for r in await rows_of(db, visa.id)] == [Decimal("-9.90")]


async def test_unknown_digits_wait_in_review_and_create_nothing(db, user_id):
    bank, visa = await setup(db, user_id)
    result = await send(db, user_id, push("Example Grocer", "5.00", "9999", "e3"))
    assert result.notification.status == "unrouted"
    assert not await rows_of(db, bank.id) and not await rows_of(db, visa.id)


async def test_the_same_notification_twice_adds_nothing(db, user_id):
    bank, _ = await setup(db, user_id)
    await send(db, user_id, push("Example Grocer", "23.15", DEBIT, "e1"))
    await send(db, user_id, push("Example Grocer", "23.15", DEBIT, "e1"))
    assert len(await rows_of(db, bank.id)) == 1
    notes = (await db.execute(select(Notification).where(Notification.user_id == user_id))).scalars().all()
    assert len(notes) == 1


async def test_bank_card_line_merges_into_the_notification_row_without_a_duplicate(db, user_id):
    bank, _ = await setup(db, user_id)
    await send(db, user_id, push("Example Grocer", "23.15", DEBIT, "e1"))
    await run_import(
        db,
        user_id,
        camt(
            [
                entry(
                    "2026-03-06",
                    "-23.15",
                    "Zahlung - Example Grocer - 05.03.2026 10:00 - Karten-Nr. 535445******1111",
                    ref="R1",
                )
            ],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=bank.id,
    )
    rows = await rows_of(db, bank.id)
    assert len(rows) == 1 and rows[0].status == "booked" and rows[0].source == "valiant_camt053"


async def test_notification_after_the_bank_line_links_to_it_without_a_duplicate(db, user_id):
    bank, _ = await setup(db, user_id)
    await run_import(
        db,
        user_id,
        camt(
            [
                entry(
                    "2026-03-06",
                    "-23.15",
                    "Zahlung - Example Grocer - 05.03.2026 10:00 - Karten-Nr. 535445******1111",
                    ref="R1",
                )
            ],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=bank.id,
    )
    result = await send(db, user_id, push("Example Grocer", "23.15", DEBIT, "e1"))
    assert result.notification.status == "linked_booked"
    assert len(await rows_of(db, bank.id)) == 1
