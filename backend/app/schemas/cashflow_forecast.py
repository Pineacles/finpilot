from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.core.money import MoneyOut


class ForecastMilestone(BaseModel):
    days: int
    balance: MoneyOut


class ForecastLow(BaseModel):
    date: date
    balance: MoneyOut


class ForecastAccount(BaseModel):
    id: str
    name: str
    currency: str
    start: MoneyOut
    milestones: list[ForecastMilestone]
    lowest: ForecastLow
    series: list[MoneyOut]  # one balance per day, day 0 (today) first


class ForecastEvent(BaseModel):
    date: date
    label: str
    amount: MoneyOut  # signed: negative is money out
    kind: Literal["income", "subscription", "recurring", "bill"]
    account_id: str | None


class ForecastAssumption(BaseModel):
    kind: str
    text: str


class ForecastTotal(BaseModel):
    start: MoneyOut
    milestones: list[ForecastMilestone]
    lowest: ForecastLow
    series: list[MoneyOut]


class CashFlowForecast(BaseModel):
    as_of: date
    horizon_days: int
    currency: str
    dates: list[date]
    total: ForecastTotal | None  # none when no account is in the base currency
    accounts: list[ForecastAccount]
    events: list[ForecastEvent]
    assumptions: list[ForecastAssumption]
