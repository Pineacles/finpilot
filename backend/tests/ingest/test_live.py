"""Live notification ingest (plan B.4): idempotency, routing, linking, pending rows, balances, review.

All notification texts and amounts are synthetic.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.connectors import viseca_notification as vn
from app.connectors.base import LiveEvent, PushPayload
from app.core import clock
from app.core.crypto import decrypt_value
from app.core.errors import Invalid
from app.ingest import live
from app.ingest.expire import expire_pending
from app.models.account import Account, BalanceObservation
from app.models.audit import AuditLog
from app.models.enums import ActorKind
from app.models.ledger import Notification, Transaction
from app.models.user import User
from app.services import review
from app.services.actor import Actor
from app.services.ownership import NotOwnedError
from tests.ingest.helpers import camt, entry, make_account, rows_of, run_import

DAY = dt.date(2026, 3, 5)
AT = dt.datetime(2026, 3, 5, 9, 0, tzinfo=dt.UTC)  # 10:00 in Zurich


def ingest_actor(user_id: str) -> Actor:
    return Actor(kind=ActorKind.INGEST, user_id=user_id)


def event(amount: str = "-30.02", **fields) -> LiveEvent:
    base = {
        "source": "valiant_mail",
        "external_id": "<m-1>",
        "event_at": AT,
        "amount": Decimal(amount),
        "currency": "CHF",
        "merchant_raw": None,
        "card_last4": None,
        "account_label": "main",
        "balance_after": None,
    }
    return LiveEvent(**{**base, **fields})


def card_event(amount: str = "-23.50", source: str = "viseca_push", **fields) -> LiveEvent:
    return event(
        amount,
        source=source,
        external_id=fields.pop("external_id", f"{source}-1"),
        merchant_raw=fields.pop("merchant_raw", "Example Kiosk"),
        account_label=None,
        **fields,
    )


async def bank(
    db: AsyncSession, user_id: str, name: str = "Main", label: str | None = "main", **kw
) -> Account:
    return await make_account(db, user_id, name=name, iban=kw.pop("iban", None), external_label=label, **kw)


async def card(db: AsyncSession, user_id: str, last4: str | None, name: str = "Card") -> Account:
    return await make_account(db, user_id, name=name, kind="card", iban=None, card_last4=last4)


async def all_rows(db: AsyncSession, user_id: str) -> list[Transaction]:
    return list((await db.execute(select(Transaction).where(Transaction.user_id == user_id))).scalars())


# --------------------------------------------------------------------------- idempotency


async def test_same_event_twice_is_noop(db, user_id):
    await bank(db, user_id)
    first = await live.ingest_live_event(db, ingest_actor(user_id), event())
    second = await live.ingest_live_event(db, ingest_actor(user_id), event())
    assert second.id == first.id
    assert first.status == "pending_created"
    assert len(await all_rows(db, user_id)) == 1
    count = (await db.execute(select(func.count()).select_from(Notification))).scalar_one()
    assert count == 1


async def test_retry_of_a_changed_status_keeps_the_first_outcome(db, user_id):
    await bank(db, user_id)
    first = await live.ingest_live_event(db, ingest_actor(user_id), event())
    again = await live.ingest_live_event(db, ingest_actor(user_id), event("-99.00"))
    assert again.id == first.id and again.amount == Decimal("-30.02")


# --------------------------------------------------------------------------- routing


async def test_routes_by_label_with_two_bank_accounts(db, user_id):
    await bank(db, user_id, "Main", "main")
    savings = await bank(db, user_id, "Savings", "savings")
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(account_label="Savings"))
    assert note.status == "pending_created"
    assert note.account_id == savings.id
    assert [r.account_id for r in await all_rows(db, user_id)] == [savings.id]


async def test_unrouted_goes_to_review(db, user_id):
    await bank(db, user_id, "Main", "main")
    await bank(db, user_id, "Savings", "savings")
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(account_label="other"))
    assert note.status == "unrouted" and note.account_id is None
    assert await all_rows(db, user_id) == []
    queue = await review.get_queue(db, user_id)
    item = next(i for i in queue.items if i.kind == "notification")
    assert item.id == note.id and item.reason == "unrouted"
    assert item.actions == ["assign_account", "reparse", "dismiss"]


async def test_no_label_with_two_bank_accounts_is_never_guessed(db, user_id):
    await bank(db, user_id, "Main", "main")
    await bank(db, user_id, "Savings", "savings")
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(account_label=None))
    assert note.status == "unrouted"


async def test_two_cards_route_by_last4_and_no_last4_is_unrouted(db, user_id):
    a = await card(db, user_id, "1111", "Card A")
    b = await card(db, user_id, "2222", "Card B")
    actor = ingest_actor(user_id)
    one = await live.ingest_live_event(db, actor, card_event(card_last4="2222", external_id="a"))
    two = await live.ingest_live_event(db, actor, card_event("-5.00", card_last4="1111", external_id="b"))
    none = await live.ingest_live_event(db, actor, card_event("-7.00", external_id="c"))
    unknown = await live.ingest_live_event(db, actor, card_event("-8.00", card_last4="9999", external_id="d"))
    assert (one.account_id, two.account_id) == (b.id, a.id)
    assert none.status == "unrouted" and unknown.status == "unrouted"


async def test_single_card_without_digits_takes_the_event_but_a_different_card_does_not(db, user_id):
    only = await card(db, user_id, "1111")
    actor = ingest_actor(user_id)
    plain = await live.ingest_live_event(db, actor, card_event(external_id="a"))
    other = await live.ingest_live_event(db, actor, card_event("-9.00", card_last4="2222", external_id="b"))
    assert plain.account_id == only.id
    assert other.status == "unrouted"


async def test_other_users_accounts_are_never_used(db, user_id):
    other = User(id=str(uuid.uuid4()), email="other@example.test", password_hash="!", display_name="Other")
    db.add(other)
    await db.flush()
    await bank(db, other.id)
    note = await live.ingest_live_event(db, ingest_actor(user_id), event())
    assert note.status == "unrouted"


async def test_foreign_currency_is_not_converted(db, user_id):
    await bank(db, user_id)
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(currency="EUR"))
    assert note.status == "unrouted"
    assert await all_rows(db, user_id) == []


# --------------------------------------------------------------------------- pending rows


async def test_pending_row_fields_and_expiry(db, user_id):
    acct = await bank(db, user_id)
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(merchant_raw="Example Shop"))
    (row,) = await all_rows(db, user_id)
    assert (row.status, row.kind, row.source, row.account_id) == (
        "pending",
        "regular",
        "valiant_mail",
        acct.id,
    )
    assert row.amount == Decimal("-30.02") and row.currency == "CHF"
    assert row.merchant_raw == "Example Shop" and row.merchant == "Example Shop"
    assert row.booking_date is None
    assert row.pending_expires_at == AT + dt.timedelta(days=10)  # bank policy
    assert note.transaction_id == row.id
    audits = (await db.execute(select(func.count()).select_from(AuditLog))).scalar_one()
    assert audits == 1


async def test_card_pending_uses_the_longer_ttl(db, user_id):
    await card(db, user_id, "1111")
    await live.ingest_live_event(db, ingest_actor(user_id), card_event())
    (row,) = await all_rows(db, user_id)
    assert row.pending_expires_at == AT + dt.timedelta(days=40)


async def test_pending_date_is_local_date(db, user_id):
    owner = await db.get(User, user_id)
    assert owner is not None
    owner.timezone = "Pacific/Auckland"  # UTC+13 in March: 2026-03-05 23:30 UTC is already the 6th
    await db.flush()
    await bank(db, user_id)
    late = dt.datetime(2026, 3, 5, 23, 30, tzinfo=dt.UTC)
    await live.ingest_live_event(db, ingest_actor(user_id), event(event_at=late))
    (row,) = await all_rows(db, user_id)
    assert row.date == dt.date(2026, 3, 6)


async def test_event_without_amount_or_zero_is_ignored(db, user_id):
    await bank(db, user_id)
    note = await live.ingest_live_event(
        db, ingest_actor(user_id), event().model_copy(update={"amount": None})
    )
    assert note.status == "ignored"
    assert await all_rows(db, user_id) == []


# --------------------------------------------------------------------------- B.4 step 3: statement first


async def test_event_after_booking_links_not_duplicates(db, user_id):
    acct = await bank(db, user_id)
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-05", "-30.02", "Kartenzahlung Example", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=acct.id,
    )
    (booked,) = await all_rows(db, user_id)
    note = await live.ingest_live_event(db, ingest_actor(user_id), event())
    assert note.status == "linked_booked"
    assert note.transaction_id == booked.id
    assert len(await all_rows(db, user_id)) == 1


async def test_a_booked_row_is_claimed_by_one_notification_only(db, user_id):
    acct = await bank(db, user_id)
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-05", "-30.02", "Example", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=acct.id,
    )
    first = await live.ingest_live_event(db, ingest_actor(user_id), event(external_id="<a>"))
    second = await live.ingest_live_event(
        db, ingest_actor(user_id), event(external_id="<b>", event_at=AT + dt.timedelta(hours=5))
    )
    assert first.status == "linked_booked"
    assert second.status == "pending_created"  # a second identical payment is a new payment
    assert len(await all_rows(db, user_id)) == 2


async def test_booked_row_dated_a_day_later_still_links(db, user_id):
    acct = await bank(db, user_id)
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-06", "-30.02", "Example", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=acct.id,
    )
    note = await live.ingest_live_event(db, ingest_actor(user_id), event())
    assert note.status == "linked_booked"


async def test_booked_row_of_another_amount_does_not_link(db, user_id):
    acct = await bank(db, user_id)
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-05", "-31.02", "Example", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=acct.id,
    )
    note = await live.ingest_live_event(db, ingest_actor(user_id), event())
    assert note.status == "pending_created"


# --------------------------------------------------------------------------- statement after notification


async def test_statement_after_notification_upgrades_in_place(db, user_id):
    acct = await bank(db, user_id)
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(merchant_raw="Example Shop"))
    (pending,) = await all_rows(db, user_id)
    report = await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-05", "-30.02", "Kartenzahlung Example Shop", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=acct.id,
    )
    assert report.statements[0].rows_merged == 1
    (row,) = await rows_of(db, acct.id)
    assert row.id == pending.id and row.status == "booked" and row.pending_expires_at is None
    assert row.source == "valiant_camt053" and row.external_ref == "R1"
    await db.refresh(note)
    assert note.status == "matched"


# --------------------------------------------------------------------------- B.4 step 4: two channels


async def test_mail_and_push_for_same_purchase_link_once(db, user_id):
    await card(db, user_id, "1111")
    actor = ingest_actor(user_id)
    now = clock.utcnow()
    pushed = await live.ingest_live_event(db, actor, card_event(event_at=now))
    mailed = await live.ingest_live_event(
        db,
        actor,
        card_event(
            source="viseca_mail",
            external_id="<c-1>",
            event_at=now + dt.timedelta(minutes=4),
            merchant_raw="EXAMPLE KIOSK",
        ),
    )
    assert (pushed.status, mailed.status) == ("pending_created", "duplicate")
    assert mailed.transaction_id == pushed.transaction_id
    assert len(await all_rows(db, user_id)) == 1


async def test_second_channel_after_the_statement_booked_the_first(db, user_id):
    acct = await bank(db, user_id)
    actor = ingest_actor(user_id)
    first = await live.ingest_live_event(db, actor, event(external_id="<a>"))
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-05", "-30.02", "Example", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=acct.id,
    )
    await db.refresh(first)
    assert first.status == "matched"
    # the same payment announced through another source a few minutes later
    other = await live.ingest_live_event(
        db, actor, event(source="viseca_mail", external_id="<z>", event_at=AT + dt.timedelta(minutes=3))
    )
    assert other.status == "duplicate"
    assert other.transaction_id == first.transaction_id
    assert len(await all_rows(db, user_id)) == 1


async def test_same_source_different_ids_are_two_payments(db, user_id):
    await card(db, user_id, "1111")
    actor = ingest_actor(user_id)
    now = clock.utcnow()
    a = await live.ingest_live_event(db, actor, card_event(external_id="a", event_at=now))
    b = await live.ingest_live_event(
        db, actor, card_event(external_id="b", event_at=now + dt.timedelta(minutes=1))
    )
    assert (a.status, b.status) == ("pending_created", "pending_created")


async def test_other_channel_after_30_minutes_is_a_new_row(db, user_id):
    await card(db, user_id, "1111")
    actor = ingest_actor(user_id)
    now = clock.utcnow()
    await live.ingest_live_event(db, actor, card_event(event_at=now))
    late = await live.ingest_live_event(
        db, actor, card_event(source="viseca_mail", external_id="m", event_at=now + dt.timedelta(minutes=45))
    )
    assert late.status == "pending_created"


# --------------------------------------------------------------------------- balances


async def test_balance_after_is_recorded_and_a_mismatch_raises_review(db, user_id):
    acct = await bank(db, user_id, opening_balance=Decimal("1000.00"))
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(balance_after=Decimal("900.00")))
    (obs,) = (await db.execute(select(BalanceObservation))).scalars().all()
    assert obs.source == "notification" and obs.notification_id == note.id
    assert obs.balance == Decimal("900.00")
    assert obs.ledger_balance == Decimal("969.98") and obs.difference == Decimal("-69.98")
    # a notification never edits the ledger or the anchor
    assert acct.opening_balance == Decimal("1000.00")
    assert [r.amount for r in await all_rows(db, user_id)] == [Decimal("-30.02")]
    queue = await review.get_queue(db, user_id)
    item = next(i for i in queue.items if i.kind == "balance_observation")
    assert item.reason == "balance_difference" and item.difference == Decimal("-69.98")
    assert item.account_id == acct.id


async def test_matching_balance_raises_nothing(db, user_id):
    await bank(db, user_id, opening_balance=Decimal("1000.00"))
    await live.ingest_live_event(db, ingest_actor(user_id), event(balance_after=Decimal("969.98")))
    queue = await review.get_queue(db, user_id)
    assert [i for i in queue.items if i.kind == "balance_observation"] == []


async def test_balance_without_an_anchor_is_stored_but_not_compared(db, user_id):
    await bank(db, user_id)
    await live.ingest_live_event(db, ingest_actor(user_id), event(balance_after=Decimal("12.00")))
    (obs,) = (await db.execute(select(BalanceObservation))).scalars().all()
    assert obs.ledger_balance is None and obs.difference is None


# --------------------------------------------------------------------------- expiry and revival


async def test_ttl_voids_and_late_statement_revives(db, user_id):
    acct = await bank(db, user_id)
    sent = clock.utcnow() - dt.timedelta(days=11)
    local = clock.local_date(sent, clock.app_tz())
    await live.ingest_live_event(db, ingest_actor(user_id), event(event_at=sent))
    (pending,) = await all_rows(db, user_id)
    assert await expire_pending(db) == 1
    await db.refresh(pending)
    assert (pending.status, pending.void_reason) == ("void", "expired")
    await run_import(
        db,
        user_id,
        camt(
            [entry(local.isoformat(), "-30.02", "Example", ref="R1")],
            start=local.isoformat(),
            end=local.isoformat(),
            opening=None,
        ),
        account_id=acct.id,
    )
    rows = await rows_of(db, acct.id)
    assert [r.id for r in rows] == [pending.id]
    assert rows[0].status == "booked"


# --------------------------------------------------------------------------- declined and unparsed pushes


def payload(text: str, event_id: str | None = None, at: dt.datetime = AT) -> PushPayload:
    return PushPayload(
        source="viseca_push", app="com.example.cards", title="", text=text, posted_at=at, event_id=event_id
    )


async def test_declined_push_creates_nothing(db, user_id):
    await card(db, user_id, "1111")
    result = await live.ingest_push(
        db, ingest_actor(user_id), payload("Transaktion abgelehnt: CHF 23.50 bei Example Kiosk", "d1")
    )
    assert result.created and result.notification.status == "ignored"
    assert await all_rows(db, user_id) == []
    again = await live.ingest_push(
        db, ingest_actor(user_id), payload("Transaktion abgelehnt: CHF 23.50 bei Example Kiosk", "d1")
    )
    assert not again.created


async def test_unparsed_is_stored_encrypted_and_listed(db, user_id):
    await card(db, user_id, "1111")
    result = await live.ingest_push(db, ingest_actor(user_id), payload("Sonderbarer neuer Text 12", "u1"))
    note = result.notification
    assert note.status == "unparsed" and note.amount is None
    assert note.raw_text_enc is not None and note.raw_text_enc.startswith("enc:v1:")
    assert "Sonderbarer" not in note.raw_text_enc
    assert "Sonderbarer" in decrypt_value(note.raw_text_enc)
    queue = await review.get_queue(db, user_id)
    item = next(i for i in queue.items if i.kind == "notification")
    assert (item.id, item.reason, item.actions) == (note.id, "unparsed", ["reparse", "dismiss"])
    assert "Sonderbarer" not in str(item.detail)


async def test_reparse_after_adding_a_pattern_creates_the_row_once(db, user_id, monkeypatch):
    acct = await card(db, user_id, "1111")
    text = "Ausgabe 12.50 CHF // Example Kiosk"
    result = await live.ingest_push(db, ingest_actor(user_id), payload(text, "u2", clock.utcnow()))
    assert result.notification.status == "unparsed"
    first = await live.reparse_unparsed(db, user_id)
    assert (first.checked, first.resolved, first.still_unparsed) == (1, 0, 1)

    extra = vn.NotificationPattern(
        "de_expense_slashes", "purchase", r"\bAusgabe\s+{AMOUNT}\s*//\s*{MERCHANT}", (text,)
    )
    monkeypatch.setattr(vn, "_COMPILED", (*vn._COMPILED, (extra, extra.compile())))
    second = await live.reparse_unparsed(db, user_id)
    assert (second.checked, second.resolved) == (1, 1)
    note = await db.get(Notification, result.notification.id)
    assert note is not None and note.status == "pending_created" and note.account_id == acct.id
    (row,) = await all_rows(db, user_id)
    assert row.amount == Decimal("-12.50") and row.id == note.transaction_id
    third = await live.reparse_unparsed(db, user_id)
    assert third.checked == 0
    assert len(await all_rows(db, user_id)) == 1


async def test_reparse_skips_text_whose_raw_was_purged(db, user_id):
    result = await live.ingest_push(db, ingest_actor(user_id), payload("Etwas anderes", "u3"))
    result.notification.raw_text_enc = None
    await db.flush()
    outcome = await live.reparse_unparsed(db, user_id)
    assert (outcome.checked, outcome.unreadable, outcome.resolved) == (1, 1, 0)


# --------------------------------------------------------------------------- review actions


async def test_assign_account_books_an_unrouted_notification(db, user_id):
    await bank(db, user_id, "Main", "main")
    savings = await bank(db, user_id, "Savings", "savings")
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(account_label="other"))
    assert note.status == "unrouted"
    done = await live.assign_account(db, user_id, note.id, savings.id)
    assert done.status == "pending_created" and done.account_id == savings.id
    (row,) = await all_rows(db, user_id)
    assert row.account_id == savings.id
    with pytest.raises(Invalid):
        await live.assign_account(db, user_id, note.id, savings.id)


async def test_assign_refuses_foreign_accounts_and_notifications(db, user_id):
    await bank(db, user_id, "Main", "main")
    await bank(db, user_id, "Savings", "savings")
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(account_label="other"))
    stranger = User(id=str(uuid.uuid4()), email="s@example.test", password_hash="!", display_name="S")
    db.add(stranger)
    await db.flush()
    theirs = await bank(db, stranger.id, "Theirs", "theirs")
    with pytest.raises(NotOwnedError):
        await live.assign_account(db, user_id, note.id, theirs.id)
    with pytest.raises(NotOwnedError):
        await live.assign_account(db, stranger.id, note.id, theirs.id)
    with pytest.raises(NotOwnedError):
        await live.dismiss(db, stranger.id, note.id)
    with pytest.raises(NotOwnedError):
        await live.assign_account(db, user_id, str(uuid.uuid4()), theirs.id)


async def test_dismiss_marks_ignored_and_leaves_the_queue(db, user_id):
    await bank(db, user_id, "Main", "main")
    await bank(db, user_id, "Savings", "savings")
    note = await live.ingest_live_event(db, ingest_actor(user_id), event(account_label="other"))
    dismissed = await live.dismiss(db, user_id, note.id)
    assert dismissed.status == "ignored"
    assert [i for i in (await review.get_queue(db, user_id)).items if i.kind == "notification"] == []
    with pytest.raises(Invalid):
        await live.dismiss(db, user_id, note.id)


# --------------------------------------------------------------------------- concurrency


@pytest_asyncio.fixture
async def committed_user(engine: AsyncEngine):
    user_id = str(uuid.uuid4())
    async with AsyncSession(engine, expire_on_commit=False) as setup:
        setup.add(
            User(id=user_id, email=f"{user_id}@example.test", password_hash="!", display_name="Concurrent")
        )
        await setup.commit()
    yield user_id
    async with AsyncSession(engine) as cleanup:
        await cleanup.execute(delete(User).where(User.id == user_id))
        await cleanup.commit()


@pytest.mark.parametrize("round_no", range(4))
async def test_concurrent_statement_import_and_notification_end_with_one_row(
    engine, committed_user, round_no
):
    async with AsyncSession(engine, expire_on_commit=False) as s:
        acct = await make_account(s, committed_user, iban=None, external_label="main")
        await s.commit()
        account_id = acct.id
    data = camt(
        [entry("2026-03-05", "-30.02", "Kartenzahlung Example", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )

    async def import_it():
        async with AsyncSession(engine, expire_on_commit=False) as s:
            return await run_import(s, committed_user, data, account_id=account_id)

    async def notify():
        async with AsyncSession(engine, expire_on_commit=False) as s:
            return await live.ingest_live_event(s, ingest_actor(committed_user), event())

    jobs = [import_it(), notify()] if round_no % 2 == 0 else [notify(), import_it()]
    await asyncio.gather(*jobs)
    async with AsyncSession(engine) as s:
        rows = list(
            (await s.execute(select(Transaction).where(Transaction.account_id == account_id))).scalars()
        )
        notes = list(
            (await s.execute(select(Notification).where(Notification.user_id == committed_user))).scalars()
        )
    assert len(rows) == 1 and rows[0].status == "booked"
    assert len(notes) == 1 and notes[0].status in ("matched", "linked_booked")
    assert notes[0].transaction_id == rows[0].id


async def test_the_same_event_posted_twice_at_once_is_one_notification(engine, committed_user):
    async with AsyncSession(engine, expire_on_commit=False) as s:
        await make_account(s, committed_user, iban=None, external_label="main")
        await s.commit()

    async def notify():
        async with AsyncSession(engine, expire_on_commit=False) as s:
            return await live.ingest_live_event(s, ingest_actor(committed_user), event())

    a, b = await asyncio.gather(notify(), notify())
    assert a.id == b.id
    async with AsyncSession(engine) as s:
        total = (
            await s.execute(
                select(func.count()).select_from(Transaction).where(Transaction.user_id == committed_user)
            )
        ).scalar_one()
    assert total == 1
