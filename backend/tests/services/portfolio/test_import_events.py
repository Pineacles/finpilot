"""Broker export import: preview, idempotent commit, blocked and unresolved events, undo."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.connectors.broker_export import parse_export
from app.core.errors import Conflict, Invalid
from app.models.account import Account
from app.models.audit import AuditLog
from app.models.enums import ActorKind
from app.models.ledger import ImportBatch
from app.models.portfolio import StockPosition, StockTransaction, SymbolClassification
from app.services.actor import Actor
from app.services.market.symbols import SymbolOverride
from app.services.ownership import NotOwnedError
from app.services.portfolio import import_events, trades
from tests.fixtures.broker import HEADER, ROWS, day, make_xlsx

CCY = "CHF"


async def _setup(db, user_id, currency=CCY, kind="broker"):
    acct = Account(user_id=user_id, name=f"Broker {kind} {currency}", kind=kind, currency=currency)
    db.add(acct)
    await db.flush()
    return acct, Actor(kind=ActorKind.USER, user_id=user_id)


def _parse(rows=None, header=None, ccy=CCY):
    return parse_export(
        make_xlsx(rows if rows is not None else ROWS, header=header), "t.xlsx", account_currency=ccy
    )


async def _commit(db, actor, acct, parsed, overrides=None, data=b"x"):
    return await import_events.commit(
        db, actor, acct.id, parsed, overrides or {}, filename="t.xlsx", data=data
    )


async def _state(db, acct):
    pos = (await db.execute(select(StockPosition).where(StockPosition.account_id == acct.id))).scalars().all()
    for p in pos:
        await db.refresh(p)
    return {p.symbol: p.quantity for p in pos}, {p.symbol: p for p in pos}


async def _rows(db, acct):
    return (
        (await db.execute(select(StockTransaction).where(StockTransaction.account_id == acct.id)))
        .scalars()
        .all()
    )


async def test_preview_reports_statuses_and_writes_nothing(db, user_id):
    acct, _ = await _setup(db, user_id)
    out = await import_events.preview(db, user_id, acct.id, _parse(), {})
    assert out.counts.add == 5  # deposit, buy, sell, dividend, fee
    assert out.counts.unsupported == 1 and out.counts.no_effect == 1
    buy = next(e for e in out.events if e.kind == "buy")
    assert buy.ticker == "ACME" and buy.status == "add"
    assert await _rows(db, acct) == []
    assert (await db.execute(select(ImportBatch))).scalars().all() == []


async def test_commit_books_trades_positions_and_cash_through_the_ledger(db, user_id):
    acct, actor = await _setup(db, user_id)
    result = await _commit(db, actor, acct, _parse())
    assert result.batch_id and result.counts.add == 5
    qty, pos = await _state(db, acct)
    assert qty == {"ACME": Decimal(6), "CASH": Decimal("4525.70")}  # 5000 - 905.5 + 430 + 2.4 - 1.2
    assert pos["ACME"].avg_cost_price == Decimal("100.5") and pos["ACME"].currency == "USD"
    assert pos["ACME"].isin == "US0000000001" and pos["ACME"].name == "Acme Corp"
    rows = {r.external_ref: r for r in await _rows(db, acct)}
    buy = rows["9002:buy"]
    assert (buy.source, buy.import_batch_id, buy.cash_amount) == (
        "saxo_transactions",
        result.batch_id,
        Decimal("-905.50"),
    )
    assert buy.fees == Decimal("5.02")  # 4.50 CHF at the rate implied by the booked amount, in USD
    assert rows["9001:deposit"].symbol == "CASH" and rows["9001:deposit"].quantity == Decimal(5000)
    assert rows["9005:fee"].cash_amount == Decimal("-1.20")
    audit = (
        (await db.execute(select(AuditLog).where(AuditLog.action == "portfolio.import.commit")))
        .scalars()
        .all()
    )
    assert len(audit) == 1 and audit[0].after["added"] == 5


async def test_reimport_and_overlapping_export_add_nothing_new(db, user_id):
    acct, actor = await _setup(db, user_id)
    first = await _commit(db, actor, acct, _parse(ROWS[:2]))
    assert first.counts.add == 2
    again = await _commit(db, actor, acct, _parse(ROWS[:2]))
    assert again.batch_id is None and again.counts.add == 0 and again.counts.duplicate == 2
    overlap = await _commit(db, actor, acct, _parse(ROWS[:4]))
    assert overlap.counts.add == 2 and overlap.counts.duplicate == 2
    assert len(await _rows(db, acct)) == 4
    qty, _ = await _state(db, acct)
    assert qty["ACME"] == Decimal(6)


async def test_events_out_of_date_order_are_applied_chronologically(db, user_id):
    acct, actor = await _setup(db, user_id)
    await _commit(db, actor, acct, _parse([ROWS[2], ROWS[1], ROWS[0]]))  # sell listed before its buy
    qty, _ = await _state(db, acct)
    assert qty["ACME"] == Decimal(6)


async def test_sell_without_its_buy_is_blocked_not_written(db, user_id):
    acct, actor = await _setup(db, user_id)
    result = await _commit(db, actor, acct, _parse([ROWS[0], ROWS[2]]))
    assert result.counts.blocked == 1 and result.counts.add == 1
    qty, _ = await _state(db, acct)
    assert "ACME" not in qty
    # importing the earlier history later completes it
    later = await _commit(db, actor, acct, _parse(ROWS[:3]))
    assert later.counts.add == 2
    assert (await _state(db, acct))[0]["ACME"] == Decimal(6)


async def test_unresolved_instruments_are_listed_and_an_override_fixes_them(db, user_id):
    acct, actor = await _setup(db, user_id)
    row = [8001, day(2026, 3, 3), "Buy", "FOO:xzzz", "XS0000000002", "Foo Fund", 2, 10, "CHF", -20, "CHF", 0]
    parsed = _parse([row])
    result = await _commit(db, actor, acct, parsed)
    assert result.counts.unresolved == 1 and result.batch_id is None
    assert result.unresolved_instruments[0].key == "FOO:XZZZ"
    assert "exchange" in result.unresolved_instruments[0].reason
    fixed = await _commit(db, actor, acct, parsed, {"FOO:XZZZ": SymbolOverride(ticker="FOO.XX")})
    assert fixed.counts.add == 1
    assert (await _state(db, acct))[0]["FOO.XX"] == Decimal(2)


async def test_manual_override_creates_a_private_position(db, user_id):
    acct, actor = await _setup(db, user_id)
    row = [8002, day(2026, 3, 3), "Buy", None, "XS0000000003", "Private Fund", 3, 50, "CHF", -150, "CHF", 0]
    parsed = _parse([row])
    await _commit(db, actor, acct, parsed, {"XS0000000003": SymbolOverride(ticker="PRIVFUND", manual=True)})
    assert (await _state(db, acct))[0]["PRIVFUND"] == Decimal(3)
    cls = (
        await db.execute(select(SymbolClassification).where(SymbolClassification.symbol == "PRIVFUND"))
    ).scalar_one()
    assert cls.asset_type == "private"


async def test_dividend_of_an_unresolved_instrument_still_reaches_cash(db, user_id):
    acct, actor = await _setup(db, user_id)
    row = [8003, day(2026, 3, 3), "Dividend", "BAR:xzzz", None, "Bar", None, None, "CHF", 7.5, "CHF", None]
    result = await _commit(db, actor, acct, _parse([row]))
    assert result.counts.add == 1
    assert (await _state(db, acct))[0]["CASH"] == Decimal("7.50")


async def test_undo_removes_exactly_the_batch_and_recomputes(db, user_id):
    acct, actor = await _setup(db, user_id)
    first = await _commit(db, actor, acct, _parse(ROWS[:1]))  # the deposit
    second = await _commit(db, actor, acct, _parse(ROWS[:4]))  # adds buy, sell, dividend
    assert second.counts.add == 3
    removed = await import_events.undo(db, actor, second.batch_id)
    assert removed == 3
    qty, _ = await _state(db, acct)
    assert qty == {"CASH": Decimal(5000)}
    assert [r.external_ref for r in await _rows(db, acct)] == ["9001:deposit"]
    batches = (await db.execute(select(ImportBatch))).scalars().all()
    assert [b.id for b in batches] == [first.batch_id]
    redo = await _commit(db, actor, acct, _parse(ROWS[:4]))  # the same file imports again
    assert redo.counts.add == 3


async def test_undo_is_refused_when_a_later_trade_depends_on_the_import(db, user_id):
    acct, actor = await _setup(db, user_id)
    result = await _commit(db, actor, acct, _parse(ROWS[:2]))  # deposit + buy 10
    quote = {"price": Decimal(100), "currency": "USD", "name": "Acme"}
    with (
        patch("app.services.portfolio.trades.get_quote", return_value=quote),
        patch("app.services.portfolio.trades.get_fx_rate", return_value=Decimal(1)),
        patch(
            "app.services.portfolio.trades.classification.ensure_classified", side_effect=Exception("offline")
        ),
    ):
        await trades.execute_trade(
            db,
            user_id,
            symbol="ACME",
            type="sell",
            quantity=5,
            price="100",
            currency="USD",
            trade_date="2026-04-01",
        )
    with pytest.raises(Conflict, match="negative"):
        await import_events.undo(db, actor, result.batch_id)
    assert len(await _rows(db, acct)) == 3  # nothing was removed


async def test_foreign_and_non_broker_accounts_are_refused(db, user_id, user):
    acct, actor = await _setup(db, user_id)
    other = await user()
    with pytest.raises(NotOwnedError):
        await import_events.preview(db, other.id, acct.id, _parse(), {})
    bank, _ = await _setup(db, user_id, kind="bank")
    with pytest.raises(Invalid):
        await import_events.preview(db, user_id, bank.id, _parse(), {})
    with pytest.raises(NotOwnedError):
        await import_events.undo(
            db, Actor(kind=ActorKind.USER, user_id=other.id), "00000000-0000-4000-8000-0000000000aa"
        )


async def test_cash_in_another_currency_is_converted_at_the_date_rate(db, user_id):
    acct, actor = await _setup(db, user_id, currency="USD")
    rows = [[1, day(2026, 3, 2), "Cash Deposit", None, None, None, None, None, None, 1000, "USD", None]]
    history = {"2026-03-01": Decimal("0.80"), "2026-03-02": Decimal("0.90")}
    with (
        patch("app.services.portfolio.import_fx.get_fx_history", return_value=history),
        patch("app.services.portfolio.import_fx.get_fx_rate", return_value=Decimal("2")),
    ):
        result = await _commit(db, actor, acct, _parse(rows, ccy="USD"))
    assert not result.warnings
    assert (await _state(db, acct))[0]["CASH"] == Decimal("900.00")


async def test_without_any_history_today_is_used_and_said(db, user_id):
    acct, actor = await _setup(db, user_id, currency="USD")
    rows = [[1, day(2026, 3, 2), "Cash Deposit", None, None, None, None, None, None, 1000, "USD", None]]
    with (
        patch("app.services.portfolio.import_fx.get_fx_history", return_value={}),
        patch("app.services.portfolio.import_fx.get_fx_rate", return_value=Decimal("0.5")),
    ):
        result = await _commit(db, actor, acct, _parse(rows, ccy="USD"))
    assert (await _state(db, acct))[0]["CASH"] == Decimal("500.00")
    assert any("today's rate" in w for w in result.warnings)


async def test_no_rate_at_all_aborts_before_writing(db, user_id):
    from app.services.portfolio.errors import FxRateUnavailableError

    acct, actor = await _setup(db, user_id, currency="USD")
    rows = [[1, day(2026, 3, 2), "Cash Deposit", None, None, None, None, None, None, 1000, "USD", None]]
    with (
        patch("app.services.portfolio.import_fx.get_fx_history", return_value={}),
        patch("app.services.portfolio.import_fx.get_fx_rate", return_value=None),
        patch("app.services.portfolio.import_fx.get_cached_fx_rate", return_value=None),
        pytest.raises(FxRateUnavailableError),
    ):
        await _commit(db, actor, acct, _parse(rows, ccy="USD"))
    assert await _rows(db, acct) == []


async def test_a_directly_edited_position_blocks_an_import_for_that_symbol(db, user_id):
    acct, actor = await _setup(db, user_id)
    await _commit(db, actor, acct, _parse(ROWS[:2]))
    pos = (await _state(db, acct))[1]["ACME"]
    pos.quantity = Decimal(99)  # a direct edit, not a trade
    await db.flush()
    more = [[9100, day(2026, 3, 20), "Buy", "ACME:xnas", None, None, 1, 100, "USD", -100, "CHF", 0]]
    result = await _commit(db, actor, acct, _parse([*ROWS[:2], *more]))
    assert result.counts.blocked == 1 and result.counts.add == 0
    assert (await _state(db, acct))[0]["ACME"] == Decimal(99)


async def test_header_without_known_columns_is_a_parse_error():
    from app.connectors.base import ParseError

    with pytest.raises(ParseError):
        _parse([[1]], header=["Nonsense"])
    assert HEADER  # fixture sanity


async def test_undo_never_touches_a_statement_import_batch(db, user_id):
    from app.core.errors import NotFound

    bank, actor = await _setup(db, user_id, kind="bank")
    batch = ImportBatch(
        user_id=user_id, account_id=bank.id, connector="valiant_csv", filename="s.csv",
        file_sha256="0" * 64, size_bytes=1, status="committed",
    )  # fmt: skip
    db.add(batch)
    await db.flush()
    with pytest.raises(NotFound):
        await import_events.undo(db, actor, batch.id)
    assert await db.get(ImportBatch, batch.id) is not None


async def test_pence_prices_are_stored_in_pounds_and_fees_follow(db, user_id):
    acct, actor = await _setup(db, user_id)
    row = [9300, day(2026, 3, 3), "Buy", "SHEL:xlon", None, "Shell", 2, 3322.5, "GBp", -80.0, "CHF", 3]
    await _commit(db, actor, acct, _parse([ROWS[0], row]))
    qty, pos = await _state(db, acct)
    assert qty["SHEL.L"] == Decimal(2)
    assert pos["SHEL.L"].avg_cost_price == Decimal("33.225") and pos["SHEL.L"].currency == "GBP"
    buy = next(r for r in await _rows(db, acct) if r.symbol == "SHEL.L")
    assert buy.price == Decimal("33.225000")
    assert buy.fees == Decimal("2.59")  # 3 CHF in GBP: 3 * 66.45 / (80 - 3)
