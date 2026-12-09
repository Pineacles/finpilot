from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.core.money import MoneyOut

Decision = Literal["suggested", "confirmed", "ignored", "cancelled"]


class PriceChangeOut(BaseModel):
    previous: MoneyOut
    current: MoneyOut
    pct: MoneyOut
    since: date


class SubscriptionOut(BaseModel):
    key: str
    merchant: str
    currency: str
    frequency: str
    amount: MoneyOut
    monthly_cost: MoneyOut
    yearly_cost: MoneyOut
    first_date: date
    last_date: date
    next_expected: date
    occurrences: int
    late: bool
    stopped: bool
    price_change: PriceChangeOut | None
    status: Decision
    cancelled_on: date | None
    charged_after_cancel: bool


class SubscriptionTotal(BaseModel):
    currency: str
    monthly: MoneyOut
    yearly: MoneyOut
    count: int


class SubscriptionsResponse(BaseModel):
    subscriptions: list[SubscriptionOut]
    totals: list[SubscriptionTotal]


class SubscriptionDecision(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    status: Decision
    cancelled_on: date | None = None
