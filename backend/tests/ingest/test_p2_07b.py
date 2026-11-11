"""P2-07b: live card notifications in a foreign currency get an ESTIMATED pending row.

The estimate is stored rate * (1 + markup), the original amount and currency are the facts, and the
statement line replaces the estimate (matching on the original amount when the line carries it).
All amounts, merchants and texts are synthetic.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select, text

from app.connectors import viseca_notification as vn
from app.connectors.base import CARD_POLICY, LiveEvent, PushPayload
from app.core import clock
from app.ingest import fx_estimate, live, matching
from app.models.enums import ActorKind
from app.models.ledger import Notification, Transaction
from app.schemas.finance import TransactionResponse
from app.services import accounts, review
from app.services import settings as settings_svc
from app.services import stats as stats_service
from app.services.actor import Actor
from app.services.market import currency as market_currency
from app.services.market.quote_store import store_quote
from tests.ingest.helpers import make_account, rows_of, run_import

D = Decimal
AT = dt.datetime(2026, 3, 5, 9, 0, tzinfo=dt.UTC)  # 2026-03-05 in Zurich
HEADER = "TransactionId;Date;Amount;Currency;MerchantName;MerchantPlace;Details;StateType;OriginalAmount;OriginalCurrency;Type"
RATE = D("0.95")  # EUR -> CHF
MARKUP = D("1.0175")


def ingest_actor(user_id: str) -> Actor:
    return Actor(kind=ActorKind.INGEST, user_id=user_id)


def eur_event(amount: str = "-20.00", *, source: str = "viseca_push", external_id: str = "e1", **kw: Any):
    base = {
        "source": source,
        "external_id": external_id,
        "event_at": AT,
        "amount": D(amount),
        "currency": "EUR",
        "merchant_raw": "Example Kiosk",
        "card_last4": None,
        "account_label": None,
        "balance_after": None,
    }
    return LiveEvent(**{**base, **kw})


def card_csv(rows: list[tuple[str, str, str, str, str, str]]) -> bytes:
    """Rows of `(id, dd/mm/yyyy, amount, merchant, original_amount, original_currency)`; Viseca signs
    purchases positive."""
    out = [HEADER]
    for ref, day, amount, merchant, orig, orig_ccy in rows:
        out.append(f"{ref};{day};{amount};CHF;{merchant};Zurich;;BOOKED;{orig};{orig_ccy};Purchase")
    return ("\n".join(out) + "\n").encode()


async def import_card(db, user_id, account, rows, name="card.csv"):
    return await run_import(
        db, user_id, card_csv(rows), name, account_id=account.id, connector_code="viseca_csv"
    )


async def card(db, user_id, last4: str | None = "1111", name: str = "Card"):
    return await make_account(db, user_id, name=name, kind="card", iban=None, card_last4=last4)


async def seed_rate(db, rate: Decimal = RATE, pair: str = "EURCHF=X", currency: str = "CHF") -> None:
    await store_quote(db, pair, {"price": rate, "currency": currency})
    await db.flush()


@pytest.fixture
def no_network(monkeypatch):
    """Any market fetch in a test that did not expect one is a failure."""

    async def boom(*_a, **_k):
        raise AssertionError("the market client must not be called")

    monkeypatch.setattr(market_currency, "get_fx_rate", boom)


async def only_row(db, account) -> Transaction:
    rows = await rows_of(db, account.id)
    assert len(rows) == 1
    return rows[0]


async def refreshed(db, row: Transaction) -> Transaction:
    await db.refresh(row)
    return row


# --------------------------------------------------------------------------- the estimated row


async def test_foreign_notification_creates_an_estimated_pending_row(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db)
    note = await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    assert note.status == "pending_created"
    row = await only_row(db, acct)
    assert row.status == "pending" and row.account_id == acct.id
    assert row.amount == D("-19.33")  # 20.00 * 0.95 * 1.0175 = 19.3325
    assert row.currency == "CHF"
    assert (row.original_amount, row.original_currency) == (D("-20.00"), "EUR")
    assert row.amount_estimated is True
    assert row.fx_rate == D("0.96662500")
    assert note.transaction_id == row.id


async def test_the_api_output_marks_the_estimate(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db)
    await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    out = TransactionResponse.model_validate(await only_row(db, acct)).model_dump()
    assert out["amount_estimated"] is True
    assert out["original_currency"] == "EUR" and out["status"] == "pending"


async def test_markup_is_a_setting(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db)
    await settings_svc.set_setting(db, user_id, "fx_estimate_markup_percent", "3.00")
    await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    assert (await only_row(db, acct)).amount == D("-19.57")  # 19.00 * 1.03


@pytest.mark.parametrize("value", ["", "abc", "nan", "-5"])
async def test_unusable_markup_setting_falls_back_or_clamps(db, user_id, value):
    await settings_svc.set_setting(db, user_id, "fx_estimate_markup_percent", value)
    got = await fx_estimate.markup_percent(db, user_id)
    assert got == (D(0) if value == "-5" else D("1.75"))


async def test_a_refund_estimate_is_smaller_not_larger(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db)
    await live.ingest_live_event(db, ingest_actor(user_id), eur_event("20.00"))
    row = await only_row(db, acct)
    assert row.amount == D("18.67")  # 19.00 * 0.9825 = 18.6675
    assert row.original_amount == D("20.00") and row.amount_estimated


async def test_reverse_pair_is_inverted(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db, D("2"), pair="CHFEUR=X", currency="EUR")  # 1 CHF = 2 EUR, so 1 EUR = 0.5 CHF
    await live.ingest_live_event(db, ingest_actor(user_id), eur_event("-20.00"))
    assert (await only_row(db, acct)).amount == D("-10.18")  # 10.00 * 1.0175


# --------------------------------------------------------------------------- the rate


async def test_missing_rate_is_fetched_outside_every_advisory_lock(db, user_id, monkeypatch):
    acct = await card(db, user_id)
    seen: list[int] = []

    async def fetch(source, target):
        count = (
            await db.execute(
                text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")
            )
        ).scalar_one()
        seen.append(count)
        assert (source, target) == ("EUR", "CHF")
        return RATE

    monkeypatch.setattr(market_currency, "get_fx_rate", fetch)
    await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    assert seen == [0]
    assert (await only_row(db, acct)).amount == D("-19.33")
    stored = await fx_estimate.stored_rate(db, "EUR", "CHF", max_age=dt.timedelta(minutes=5))
    assert stored == RATE  # kept for the next purchase


async def test_second_purchase_uses_the_stored_rate_without_a_fetch(db, user_id, monkeypatch):
    await card(db, user_id)
    calls: list[tuple[str, str]] = []

    async def fetch(source, target):
        calls.append((source, target))
        return RATE

    monkeypatch.setattr(market_currency, "get_fx_rate", fetch)
    actor = ingest_actor(user_id)
    await live.ingest_live_event(db, actor, eur_event(external_id="a"))
    await live.ingest_live_event(db, actor, eur_event("-8.00", external_id="b", merchant_raw="Example Cafe"))
    assert calls == [("EUR", "CHF")]


async def test_no_rate_at_all_is_a_review_item_that_says_so(db, user_id, monkeypatch):
    acct = await card(db, user_id)

    async def fetch(*_a):
        return None

    monkeypatch.setattr(market_currency, "get_fx_rate", fetch)
    note = await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    assert note.status == "unrouted" and note.status_reason == "no exchange rate"
    assert await rows_of(db, acct.id) == []
    queue = await review.get_queue(db, user_id)
    item = next(i for i in queue.items if i.kind == "notification")
    assert item.reason == "no exchange rate"
    assert "reparse" in item.actions


async def test_a_slow_market_client_times_out(db, user_id, monkeypatch):
    acct = await card(db, user_id)

    async def slow(*_a):
        await asyncio.sleep(5)
        return RATE

    monkeypatch.setattr(market_currency, "get_fx_rate", slow)
    monkeypatch.setattr(fx_estimate, "FETCH_TIMEOUT_SECONDS", 0.05)
    note = await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    assert note.status == "unrouted" and note.status_reason == "no exchange rate"
    assert await rows_of(db, acct.id) == []


async def test_a_failing_market_client_never_raises_and_a_rate_is_never_invented(db, user_id, monkeypatch):
    await card(db, user_id)

    async def fail(*_a):
        raise RuntimeError("network down")

    monkeypatch.setattr(market_currency, "get_fx_rate", fail)
    note = await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    assert note.status == "unrouted"


async def test_a_stale_stored_rate_is_a_real_rate_when_the_fetch_fails(db, user_id, monkeypatch):
    acct = await card(db, user_id)
    await seed_rate(db)
    old = clock.utcnow() - dt.timedelta(days=3)
    await db.execute(text("UPDATE quotes SET fetched_at = :t, as_of = :t"), {"t": old})

    async def fetch(*_a):
        return None

    monkeypatch.setattr(market_currency, "get_fx_rate", fetch)
    await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    assert (await only_row(db, acct)).amount == D("-19.33")


async def test_a_rate_older_than_a_week_is_not_used(db, user_id, monkeypatch):
    acct = await card(db, user_id)
    await seed_rate(db)
    old = clock.utcnow() - dt.timedelta(days=8)
    await db.execute(text("UPDATE quotes SET fetched_at = :t, as_of = :t"), {"t": old})

    async def fetch(*_a):
        return None

    monkeypatch.setattr(market_currency, "get_fx_rate", fetch)
    note = await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    assert note.status == "unrouted"
    assert await rows_of(db, acct.id) == []


# --------------------------------------------------------------------------- regression and both amounts


async def test_same_currency_notification_is_untouched(db, user_id, no_network):
    acct = await card(db, user_id)
    note = await live.ingest_live_event(db, ingest_actor(user_id), eur_event("-23.50", currency="CHF"))
    assert note.status == "pending_created"
    row = await only_row(db, acct)
    assert row.amount == D("-23.50") and row.amount_estimated is False
    assert row.original_amount is None and row.original_currency is None and row.fx_rate is None


async def test_bank_notification_in_a_foreign_currency_still_goes_to_review(db, user_id, no_network):
    await make_account(db, user_id, external_label="main")
    event = eur_event(source="valiant_mail", external_id="<m>", account_label="main")
    note = await live.ingest_live_event(db, ingest_actor(user_id), event)
    assert note.status == "unrouted"


def push(text_: str, event_id: str = "p1") -> PushPayload:
    return PushPayload(source="viseca_push", app="app", title="", text=text_, posted_at=AT, event_id=event_id)


@pytest.mark.parametrize(
    "text_",
    [
        "Sie haben EUR 20.00 (CHF 19.40) bei Example Bakery bezahlt.",
        "Sie haben EUR 20.00 (entspricht CHF 19.40) bei Example Bakery bezahlt.",
        "You paid EUR 20.00 (CHF 19.40) at Example Bakery",
        "Card payment: 20.00 EUR (approx. 19.40 CHF) at Example Bakery",
        "Kartenzahlung: EUR 20.00 (CHF 19.40) bei Example Bakery",
    ],
)
async def test_both_amounts_in_the_text_use_the_stated_account_amount(db, user_id, no_network, text_):
    acct = await card(db, user_id)
    result = await live.ingest_push(db, ingest_actor(user_id), push(text_))
    assert result.notification.status == "pending_created"
    row = await only_row(db, acct)
    assert row.amount == D("-19.40") and row.amount_estimated is False
    assert (row.original_amount, row.original_currency) == (D("-20.00"), "EUR")
    assert row.fx_rate == D("0.97000000")


async def test_card_currency_first_with_the_foreign_amount_in_brackets(db, user_id, no_network):
    acct = await card(db, user_id)
    event = eur_event("-19.40", currency="CHF", second_amount=D("20.00"), second_currency="EUR")
    await live.ingest_live_event(db, ingest_actor(user_id), event)
    row = await only_row(db, acct)
    assert row.amount == D("-19.40") and not row.amount_estimated
    assert (row.original_amount, row.original_currency) == (D("-20.00"), "EUR")


def test_the_pattern_table_reads_the_second_amount():
    found = vn.match_text("You paid EUR 20.00 (CHF 19.40) at Example Bakery")
    assert found is not None
    assert (found.amount, found.currency) == (D("20.00"), "EUR")
    assert (found.second_amount, found.second_currency) == (D("19.40"), "CHF")
    plain = vn.match_text("You paid EUR 20.00 at Example Bakery")
    assert plain is not None and plain.second_amount is None
    refund = vn.match_text("Rückerstattung von EUR 12.00 (CHF 11.60) von Example Shop")
    assert refund is not None and refund.kind == "refund" and refund.second_currency == "CHF"


# --------------------------------------------------------------------------- the statement replaces it


async def estimated(db, user_id, no_network=None, amount="-20.00", **kw):
    acct = await card(db, user_id)
    await seed_rate(db)
    await live.ingest_live_event(db, ingest_actor(user_id), eur_event(amount, **kw))
    return acct, await only_row(db, acct)


async def test_statement_line_with_the_original_amount_replaces_the_estimate(db, user_id, no_network):
    acct, row = await estimated(db, user_id)
    pending_id = row.id
    await import_card(db, user_id, acct, [("TX1", "05/03/2026", "19.60", "Example Kiosk", "20.00", "EUR")])
    rows = await rows_of(db, acct.id)
    assert [r.id for r in rows] == [pending_id]  # merged in place, not duplicated
    row = await refreshed(db, rows[0])
    assert row.status == "booked" and row.amount == D("-19.60")
    assert row.amount_estimated is False and row.fx_rate is None
    assert (row.original_amount, row.original_currency) == (D("-20.00"), "EUR")
    assert row.needs_review is False and row.review_reason is None
    entry = row.merge_log[-1]
    assert entry["previous"]["amount"] == "-19.33" and entry["previous"]["amount_estimated"] is True
    assert entry["estimate_replaced"]["amount"] == "-19.33"
    assert entry["estimate_replaced"]["original_currency"] == "EUR"
    assert "estimate_replaced" in entry["match"]["reasons"]
    note = (await db.execute(select(Notification))).scalar_one()
    assert note.status == "matched"


async def test_statement_line_without_original_matches_within_the_tolerance(db, user_id, no_network):
    acct, row = await estimated(db, user_id)
    await import_card(db, user_id, acct, [("TX1", "05/03/2026", "19.90", "Example Kiosk", "", "")])
    rows = await rows_of(db, acct.id)
    assert len(rows) == 1 and rows[0].id == row.id
    merged = await refreshed(db, rows[0])
    assert merged.amount == D("-19.90") and merged.amount_estimated is False
    assert merged.needs_review is False
    # the notification's facts survive a line that does not repeat them
    assert (merged.original_amount, merged.original_currency) == (D("-20.00"), "EUR")


async def test_a_line_with_another_original_currency_never_matches_an_estimate(db, user_id, no_network):
    acct, row = await estimated(db, user_id)
    await import_card(db, user_id, acct, [("TX1", "05/03/2026", "19.40", "Example Kiosk", "21.00", "USD")])
    rows = await rows_of(db, acct.id)
    assert len(rows) == 2
    pending = await refreshed(db, row)
    assert pending.status == "pending" and pending.amount_estimated and pending.amount == D("-19.33")


async def test_a_line_with_the_same_currency_but_another_original_amount_does_not_match(
    db, user_id, no_network
):
    acct, row = await estimated(db, user_id)
    await import_card(db, user_id, acct, [("TX1", "05/03/2026", "19.40", "Example Kiosk", "25.00", "EUR")])
    assert len(await rows_of(db, acct.id)) == 2
    assert (await refreshed(db, row)).status == "pending"


async def test_a_line_of_another_shop_does_not_match_on_the_tolerance(db, user_id, no_network):
    acct, row = await estimated(db, user_id)
    await import_card(
        db, user_id, acct, [("TX1", "05/03/2026", "19.40", "Completely Different Store", "", "")]
    )
    assert len(await rows_of(db, acct.id)) == 2
    assert (await refreshed(db, row)).status == "pending"


async def test_a_line_far_outside_the_tolerance_does_not_match(db, user_id, no_network):
    acct, row = await estimated(db, user_id)
    await import_card(db, user_id, acct, [("TX1", "05/03/2026", "30.00", "Example Kiosk", "", "")])
    assert len(await rows_of(db, acct.id)) == 2


async def test_month_total_changes_by_exactly_the_difference(db, user_id, no_network):
    acct, _row = await estimated(db, user_id)

    async def figures():
        month = (await stats_service.monthly_stats(db, user_id, 2026, 3))["summary"]
        balance = await accounts.available_balance(db, user_id, acct)
        owed = await accounts.card_owed(db, user_id, acct)
        return month["expenses"], balance, owed["owed"]

    before = await figures()
    assert before[0] == D("19.33")  # the estimated pending row counts like any pending purchase
    assert before[1] == D("-19.33") and before[2] == D("19.33")
    await import_card(db, user_id, acct, [("TX1", "05/03/2026", "19.60", "Example Kiosk", "20.00", "EUR")])
    after = await figures()
    assert after[0] - before[0] == D("0.27")
    assert after[1] - before[1] == D("-0.27")
    assert after[2] - before[2] == D("0.27")


# --------------------------------------------------------------------------- pure matching rules


def view(**kw: Any) -> matching.PendingView:
    base: dict[str, Any] = {
        "id": __import__("uuid").uuid4(),
        "created_at": AT,
        "date": dt.date(2026, 3, 5),
        "amount": D("-193.33"),
        "currency": "CHF",
        "original_amount": D("-200.00"),
        "original_currency": "EUR",
        "merchant_raw": "Example Kiosk",
        "amount_estimated": True,
    }
    return matching.PendingView(**{**base, **kw})


def line(**kw: Any) -> matching.EventSubject:
    base: dict[str, Any] = {
        "date": dt.date(2026, 3, 5),
        "amount": D("-200.00"),
        "currency": "CHF",
        "merchant_raw": "Example Kiosk",
    }
    return matching.EventSubject(**{**base, **kw})


WIDE = CARD_POLICY.model_copy(
    update={
        "amount_tolerance_abs": D(0),
        "amount_tolerance_pct": D(0),
        "estimated_amount_tolerance_pct": D(5),
    }
)


def test_estimated_rows_use_the_wider_tolerance_and_are_not_flagged():
    pending = view()
    result = matching.assign([pending], [line()], WIDE)  # gap 6.67 is within 5 percent of 200
    assert len(result.matches) == 1
    match = result.matches[0]
    assert match.review_reason is None and "amount_changed" not in match.reasons
    assert "estimate_replaced" in match.reasons


def test_the_wider_tolerance_is_only_for_estimated_rows():
    plain = view(amount_estimated=False, original_amount=None, original_currency=None)
    assert matching.evaluate(plain, line(), WIDE) is matching.Rejection.AMOUNT_OUTSIDE_TOLERANCE


def test_estimated_row_beyond_its_tolerance_is_rejected():
    assert (
        matching.evaluate(view(), line(amount=D("-215.00")), WIDE)
        is matching.Rejection.AMOUNT_OUTSIDE_TOLERANCE
    )


def test_estimated_row_needs_a_merchant_even_when_the_policy_does_not():
    loose = WIDE.model_copy(update={"merchant_required_for_tolerance": False})
    other = line(merchant_raw="Completely Different Store")
    assert matching.evaluate(view(), other, loose) is matching.Rejection.MERCHANT_BELOW_THRESHOLD


def test_original_amount_is_exact_and_beats_the_account_amount():
    result = matching.evaluate(
        view(), line(amount=D("-150.00"), original_amount=D("-200.00"), original_currency="EUR"), WIDE
    )
    assert isinstance(result, matching.PairScore)
    assert result.amount_basis == "original" and result.amount_exact


def test_a_different_original_currency_is_never_compatible():
    result = matching.evaluate(view(), line(original_amount=D("-200.00"), original_currency="USD"), WIDE)
    assert result is matching.Rejection.ORIGINAL_CURRENCY_MISMATCH


def test_the_estimate_tolerance_default_is_five_percent():
    assert CARD_POLICY.estimated_amount_tolerance_pct == D(5)


# --------------------------------------------------------------------------- live order and channels


async def test_statement_first_then_the_notification_links_to_the_booked_row(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db)
    await import_card(db, user_id, acct, [("TX1", "05/03/2026", "19.60", "Example Kiosk", "20.00", "EUR")])
    note = await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    assert note.status == "linked_booked"
    rows = await rows_of(db, acct.id)
    assert len(rows) == 1 and rows[0].status == "booked" and rows[0].amount == D("-19.60")


async def test_a_second_channel_with_another_rate_is_still_a_duplicate(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db)
    actor = ingest_actor(user_id)
    first = await live.ingest_live_event(db, actor, eur_event(external_id="a", event_at=AT))
    await seed_rate(db, D("0.90"))  # the rate moved between the push and the mail
    second = await live.ingest_live_event(
        db,
        actor,
        eur_event(source="viseca_mail", external_id="m", event_at=AT + dt.timedelta(minutes=2)),
    )
    assert first.status == "pending_created" and second.status == "duplicate"
    assert second.transaction_id == first.transaction_id
    assert len(await rows_of(db, acct.id)) == 1


async def test_a_second_channel_stating_both_amounts_is_a_duplicate_of_the_estimate(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db)
    actor = ingest_actor(user_id)
    await live.ingest_live_event(db, actor, eur_event(external_id="a"))
    mail = eur_event(
        source="viseca_mail",
        external_id="m",
        event_at=AT + dt.timedelta(minutes=1),
        second_amount=D("19.40"),
        second_currency="CHF",
    )
    note = await live.ingest_live_event(db, actor, mail)
    assert note.status == "duplicate"
    assert len(await rows_of(db, acct.id)) == 1


# --------------------------------------------------------------------------- the review reparse action


async def stored_unrouted(db, user_id) -> Notification:
    """What an older version left behind: a foreign-currency card notification parked as unrouted."""
    note = Notification(
        user_id=user_id,
        source="viseca_push",
        external_id="old-1",
        event_at=AT,
        received_at=AT,
        amount=D("-20.00"),
        currency="EUR",
        merchant_raw="Example Kiosk",
        card_last4="1111",
        status="unrouted",
        parser_version=1,
    )
    db.add(note)
    await db.flush()
    return note


async def test_reparse_creates_the_estimated_row_once(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db)
    note = await stored_unrouted(db, user_id)
    result = await live.reparse_unparsed(db, user_id)
    assert (result.checked, result.resolved) == (1, 1)
    await db.refresh(note)
    assert note.status == "pending_created" and note.account_id == acct.id
    row = await only_row(db, acct)
    assert row.amount == D("-19.33") and row.amount_estimated and row.id == note.transaction_id
    again = await live.reparse_unparsed(db, user_id)
    assert again.checked == 0
    assert len(await rows_of(db, acct.id)) == 1


async def test_reparse_of_one_notification_by_id(db, user_id, no_network):
    acct = await card(db, user_id)
    await seed_rate(db)
    note = await stored_unrouted(db, user_id)
    await live.reparse_unparsed(db, user_id, [note.id])
    assert len(await rows_of(db, acct.id)) == 1


async def test_reparse_without_a_rate_keeps_it_in_review_and_a_later_run_books_it(db, user_id, monkeypatch):
    acct = await card(db, user_id)
    note = await stored_unrouted(db, user_id)

    async def none(*_a):
        return None

    monkeypatch.setattr(market_currency, "get_fx_rate", none)
    result = await live.reparse_unparsed(db, user_id)
    assert result.resolved == 0
    await db.refresh(note)
    assert note.status == "unrouted" and note.status_reason == "no exchange rate"
    await seed_rate(db)
    await live.reparse_unparsed(db, user_id)
    await db.refresh(note)
    assert note.status == "pending_created" and note.status_reason is None
    assert len(await rows_of(db, acct.id)) == 1


async def test_assign_account_converts_for_a_card_in_another_currency(db, user_id, no_network):
    acct = await card(db, user_id, last4=None)
    await seed_rate(db)
    other = await card(db, user_id, last4="2222", name="Other card")
    note = Notification(
        user_id=user_id,
        source="viseca_push",
        external_id="old-2",
        event_at=AT,
        received_at=AT,
        amount=D("-20.00"),
        currency="EUR",
        merchant_raw="Example Kiosk",
        card_last4="9999",
        status="unrouted",
        parser_version=1,
    )
    db.add(note)
    await db.flush()
    done = await live.assign_account(db, user_id, note.id, acct.id)
    assert done.status == "pending_created"
    assert (await only_row(db, acct)).amount_estimated
    assert await rows_of(db, other.id) == []


async def test_the_notification_count_is_not_changed_by_estimating(db, user_id, no_network):
    await card(db, user_id)
    await seed_rate(db)
    await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    await live.ingest_live_event(db, ingest_actor(user_id), eur_event())
    count = (await db.execute(select(func.count()).select_from(Notification))).scalar_one()
    assert count == 1


# --------------------------------------------------------------------------- pure estimate


@pytest.mark.parametrize(
    ("original", "rate", "markup", "currency", "expected"),
    [
        (D("-20.00"), D("0.95"), D("1.75"), "CHF", D("-19.33")),
        (D("20.00"), D("0.95"), D("1.75"), "CHF", D("18.67")),
        (D("-20.00"), D("0.95"), D("0"), "CHF", D("-19.00")),
        (D("-100.00"), D("150.5"), D("1.75"), "JPY", D("-15313")),
    ],
)
def test_estimate_amount_rounds_to_the_minor_unit(original, rate, markup, currency, expected):
    amount, _ = fx_estimate.estimate_amount(original, rate, markup, currency)
    assert amount == expected
