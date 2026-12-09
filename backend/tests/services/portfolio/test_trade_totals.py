"""The total a trade row shows: units x price, or the booked cash of a row without units."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.models.portfolio import StockTransaction
from app.services.portfolio.trade_log import trade_totals, trade_view


def _row(kind: str, quantity: str, price: str, currency: str, cash: str | None) -> StockTransaction:
    return StockTransaction(
        id="t1",
        symbol="AAA",
        type=kind,
        quantity=Decimal(quantity),
        price=Decimal(price),
        fees=Decimal("0"),
        currency=currency,
        executed_at=datetime(2026, 6, 15, tzinfo=UTC),
        cash_amount=None if cash is None else Decimal(cash),
    )


def test_a_dividend_shows_the_cash_it_paid_not_zero():
    fx = {"USD": Decimal("0.9")}
    assert trade_totals(_row("dividend", "0", "0", "USD", "0.23"), fx) == (Decimal("0.23"), Decimal("0.23"))
    view = trade_view(_row("dividend", "0", "0", "USD", "0.23"), fx)
    assert view["total_chf"] == Decimal("0.23")


def test_a_buy_is_units_times_price_converted():
    fx = {"USD": Decimal("0.9")}
    assert trade_totals(_row("buy", "4", "100", "USD", "-364.00"), fx) == (Decimal("400"), Decimal("360.00"))
    # A dividend entered by hand with units and a price keeps that arithmetic.
    assert trade_totals(_row("dividend", "2", "1.5", "CHF", None), {}) == (Decimal("3.0"), Decimal("3.00"))
