"""Response schemas for the merchants view: spending per receiver over a period."""

from __future__ import annotations

from pydantic import BaseModel

from app.core.money import MoneyOut


class MerchantSpending(BaseModel):
    merchant: str
    total: MoneyOut
    payments: int
    average: MoneyOut  # total / payments
    share: MoneyOut  # percent of all spending in the window
    series: list[MoneyOut]  # one entry per month of the window, oldest first


class MerchantSpendingResponse(BaseModel):
    currency: str
    months: int
    month_labels: list[str]  # YYYY-MM, oldest first; the last one is the running month
    total: MoneyOut  # all spending in the window, listed merchants or not
    merchant_count: int  # merchants with spending, listed or not
    merchants: list[MerchantSpending]  # largest first, at most `limit`
