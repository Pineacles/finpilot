from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.core.money import MoneyOut


class IssueOut(BaseModel):
    field: str
    code: str
    message: str
    severity: Literal["error", "warning"]


class PartyOut(BaseModel):
    name: str
    address: str  # one line: street and number, postal code, town, country


class ParsedBill(BaseModel):
    """What a payload says, with every problem found. `payload` is the text to send back to save it."""

    valid: bool
    issues: list[IssueOut]
    payload: str
    iban: str
    qr_iban: bool
    creditor: PartyOut
    debtor: PartyOut | None
    amount: MoneyOut | None
    currency: str
    reference_type: str
    reference: str
    message: str
    billing_info: str
    already_saved_as: str | None = None  # id of the saved bill with the same payload


class PayloadIn(BaseModel):
    payload: str = Field(min_length=1, max_length=4000)


class ScanOut(BaseModel):
    bills: list[ParsedBill]


class QrBillCreate(BaseModel):
    payload: str = Field(min_length=1, max_length=4000)
    due_date: date | None = None


class QrBillUpdate(BaseModel):
    status: Literal["open", "paid"] | None = None
    due_date: date | None = None
    clear_due_date: bool = False


class QrBillOut(BaseModel):
    id: str
    creditor_name: str
    creditor_address: str | None
    iban: str
    amount: MoneyOut | None
    currency: str
    reference_type: str
    reference: str | None
    message: str | None
    due_date: date | None
    status: Literal["open", "paid"]
    paid_on: date | None

    model_config = {"from_attributes": True}
