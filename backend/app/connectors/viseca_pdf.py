"""Viseca credit card bills (PDF), as issued for cards such as the Migros Bank Cumulus card.

One bill is one statement. The text of every page comes from the sandboxed extractor and is read line
by line (pure functions on text, so the layout logic is tested without a PDF):

- the header: bill date, global limit, due date, card account number, amount due, minimum due;
- the table `Datum | Valuta | Details | Währung | Betrag | Betrag in CHF` with the previous total
  (only a Valuta), payments received (a trailing minus), late interest, fees, then one block per card
  with its purchases (purchase date, booking date, merchant, place, country, and for a foreign purchase
  the original amount and the rate row), the card total and the bill total;
- the payment slip: the payee IBAN and the payment reference of the card account.

Signs: a purchase is negative (money out of the card account), a payment or refund positive. The
statement's balances are the owed amounts as negative numbers: opening is minus the previous total,
closing minus the new total, so `opening + sum(lines) = closing` is exactly the bill's arithmetic.

A bill that does not reconcile to the cent is refused (`ParseError`): the previous total, the payments,
the fees and interest and the card lines must add up to the printed total, each card's lines to its
`Total Karte`, and every foreign purchase's rate row must repeat its CHF amount. Subtotal and carry lines
at page breaks carry no information that the lines do not and are ignored.

The account number is never stored: the statement id holds its last four digits and the payment slip's
reference is kept only on the account (to match the bank debit that pays this card).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import ClassVar

from app.connectors._common import check_size, parse_day, statement_currency, valid_iban
from app.connectors.base import (
    CARD_POLICY,
    AccountHint,
    AccountKind,
    MatchPolicy,
    ParsedStatement,
    ParseError,
    ParseOptions,
    StatementLine,
    TxnKind,
)
from app.connectors.pdf_sandbox import page_texts
from app.core.money import ZERO, default_currency, money_sum, parse_amount

FEE_MERCHANT = "Viseca fee"
INTEREST_MERCHANT = "Viseca interest"
PAYMENT_MERCHANT = "Viseca Bill Payment"
PRODUCT_NAME = "Cumulus Visa"

_DATE = r"\d{2}\.\d{2}\.\d{2}"
_AMOUNT = r"\d{1,3}(?:'\d{3})*\.\d{2}"
_FULL_DATE = re.compile(r"(\d{2}\.\d{2}\.\d{4})")
_BILL_DATE = re.compile(rf"^Abrechnung vom {_FULL_DATE.pattern}$")
_LIMIT = re.compile(r"^Globallimite (?:CHF )?([\d']+(?:\.\d{2})?)$")
_DUE = re.compile(rf"^Zahlbar bis {_FULL_DATE.pattern}$")
_DUE_ON_RECEIPT = re.compile(r"^Zahlungstermin Fällig bei Erhalt")
_ACCOUNT_NO = re.compile(r"^Kartenkontonummer ((?:\d{4} ?){3}\d{4})$")
_HEADER_DUE = re.compile(rf"^Fälliger Betrag ({_AMOUNT})$")
_MINIMUM = re.compile(rf"^Fälliger Mindestzahlungsbetrag ({_AMOUNT})$")
_TABLE_HEAD = re.compile(r"^Datum Valuta Details Währung Betrag Betrag in CHF$")
_PREVIOUS = re.compile(rf"^({_DATE}) Totalbetrag letzte Abrechnung ({_AMOUNT})(-?)$")
_ROW = re.compile(rf"^({_DATE}) ({_DATE}) (.+?) ({_AMOUNT})(-?)$")
_CARD_HEAD = re.compile(r"^(?:\d{4}|[\dX]{4}) [\dX]{4} [\dX]{4} (\d{4})\s+\S")
_CARD_TOTAL = re.compile(rf"^Total Karte .* ({_AMOUNT})(-?)$")
_BILL_TOTAL = re.compile(rf"^Total Rechnungsbetrag(?: zu (unseren|Ihren) Gunsten)? ({_AMOUNT})(-?)$")
_CREDIT_TOTAL = re.compile(rf"^Zu Ihren Gunsten ({_AMOUNT})$")
_CARRY = re.compile(r"^(?:Zwischensumme|Übertrag) (?:Karte|Total)\b")
_RATE = re.compile(rf"^Umrechnungskurs ([\d.]+) vom ({_DATE}) CHF ({_AMOUNT})(-?)$")
_FOREIGN_TAIL = re.compile(r"^(.*\S) ([A-Z]{3}) ([\d']+(?:\.\d{2})?)$")
_PAYMENT_TEXT = re.compile(r"^Ihre Zahlung\b")
_SLIP_IBAN = re.compile(r"\b(CH\d{2}(?: ?\d{4}){4} ?\d)\b")
_SLIP_REF = re.compile(r"\b(\d{2}(?: \d{5}){5})\b")
_DATE_FORMATS = ("%d.%m.%y", "%d.%m.%Y")

# Markers that identify the document. All of them must be present.
_MARKERS = ("Viseca Payment Services", "Abrechnung vom", "Kartenkontonummer")


def is_viseca_text(text: str) -> bool:
    """True for the text of a Viseca card bill (also used to keep it away from other PDF parsers)."""
    return all(marker in text for marker in _MARKERS)


class VisecaPdf:
    code: ClassVar[str] = "viseca_pdf"
    label: ClassVar[str] = "Viseca card bill (PDF)"
    account_kind: ClassVar[AccountKind] = AccountKind.CARD
    institution: ClassVar[str | None] = "Viseca"
    MATCH_POLICY: ClassVar[MatchPolicy] = CARD_POLICY
    # Lower-case words that mark the bank debit paying this issuer's bill (plan B.6.1).
    DEFAULT_SETTLEMENT_PATTERNS: ClassVar[tuple[str, ...]] = ("viseca",)

    def sniff(self, filename: str, head: bytes) -> float:
        """The head of a PDF cannot tell the layout: the text decides (`sniff_text`)."""
        return 0.1 if head.startswith(b"%PDF") else 0.0

    def sniff_text(self, text: str) -> float:
        return 1.0 if is_viseca_text(text) else 0.0

    def parse(self, data: bytes, options: ParseOptions) -> list[ParsedStatement]:
        check_size(data, options)
        pages = page_texts(data, options)
        if sum(page.count("\n") + 1 for page in pages) > options.max_rows:
            raise ParseError(f"The PDF has too many text lines (limit {options.max_rows})")
        return [parse_pages(pages, options)]


# --- reading -----------------------------------------------------------------------------


@dataclass
class _Entry:
    """A purchase row being read: the following lines (category, rate) complete it."""

    purchased: date
    booked: date
    details: str
    amount: Decimal  # signed like the statement: purchase negative
    card_last4: str | None
    category: str | None = None
    rate: Decimal | None = None
    rate_chf: Decimal | None = None


@dataclass
class _Bill:
    bill_date: date | None = None
    limit: str | None = None
    due: str | None = None
    account_no: str | None = None
    header_due: Decimal | None = None
    minimum: Decimal | None = None
    previous_total: Decimal | None = None
    previous_date: date | None = None
    total_owed: Decimal | None = None  # negative when the card is in credit
    card_totals: list[Decimal] = field(default_factory=list)
    entries: list[_Entry] = field(default_factory=list)
    bill_lines: list[StatementLine] = field(default_factory=list)  # payments, interest, fees
    iban: str | None = None
    reference: str | None = None
    product: bool = False
    warnings: list[str] = field(default_factory=list)


def _money(text: str, negative: bool = False) -> Decimal:
    value = parse_amount(text.replace("'", ""))
    return -value if negative else value


def _day(text: str) -> date:
    return parse_day(text, _DATE_FORMATS)


def _split_details(details: str) -> tuple[str, str]:
    """Merchant and place: the text after the last comma is the place with its country code."""
    merchant, comma, place = details.rpartition(",")
    if not comma:
        return details.strip(), ""
    return merchant.strip(), place.strip()


def parse_pages(pages: list[str], options: ParseOptions | None = None) -> ParsedStatement:
    """One statement from the page texts of a bill. Raises `ParseError` unless the bill reconciles."""
    text = "\n".join(pages)
    if not is_viseca_text(text):
        raise ParseError("Not a Viseca card bill")
    currency = statement_currency(options or ParseOptions())
    bill = _read(text.split("\n"))
    return _statement(bill, currency)


def _read(raw_lines: list[str]) -> _Bill:
    bill = _Bill(product="Cumulus" in "\n".join(raw_lines))
    in_table = False
    card_last4: str | None = None
    entry: _Entry | None = None
    after_entry = 0  # lines since the last purchase row; the category line must come right after it
    for raw in raw_lines:
        line = " ".join(raw.split())
        if not line:
            continue
        if not in_table:
            _header_line(bill, line)
            if _TABLE_HEAD.match(line):
                in_table = True
            continue

        after_entry += 1
        rate = _RATE.match(line)
        if rate:
            if entry is None:
                raise ParseError("An exchange rate row has no purchase above it")
            entry.rate = Decimal(rate.group(1))
            entry.rate_chf = _money(rate.group(3), bool(rate.group(4)))
            continue
        previous = _PREVIOUS.match(line)
        if previous:
            bill.previous_date = _day(previous.group(1))
            bill.previous_total = _money(previous.group(2), bool(previous.group(3)))
            entry = None
            continue
        head = _CARD_HEAD.match(line)
        if head and not line.startswith("Total "):
            card_last4 = head.group(1)
            entry = None
            continue
        card_total = _CARD_TOTAL.match(line)
        if card_total:
            bill.card_totals.append(_money(card_total.group(1), bool(card_total.group(2))))
            entry = None
            continue
        bill_total = _BILL_TOTAL.match(line)
        if bill_total:
            owed = _money(bill_total.group(2), bool(bill_total.group(3)))
            bill.total_owed = -owed if bill_total.group(1) == "Ihren" else owed
            entry = None
            continue
        credit_total = _CREDIT_TOTAL.match(line)
        if credit_total and bill.total_owed is None:
            bill.total_owed = -_money(credit_total.group(1))
            entry = None
            continue
        if _CARRY.match(line):
            entry = None
            continue
        row = _ROW.match(line)
        if row:
            entry = _row(bill, row, card_last4)
            if entry is not None:
                bill.entries.append(entry)
            after_entry = 0
            continue
        if re.match(rf"^{_DATE}\b", line):
            raise ParseError("A line of the bill could not be read")
        if entry is not None and entry.category is None and entry.rate is None and after_entry == 1:
            entry.category = line
    _slip(bill, raw_lines)
    return bill


def _header_line(bill: _Bill, line: str) -> None:
    if m := _BILL_DATE.match(line):
        bill.bill_date = _day(m.group(1))
    elif m := _DUE.match(line):
        bill.due = _day(m.group(1)).isoformat()
    elif _DUE_ON_RECEIPT.match(line):
        bill.due = "on_receipt"
    elif m := _LIMIT.match(line):
        bill.limit = f"{_money(m.group(1)):.2f}"
    elif m := _ACCOUNT_NO.match(line):
        bill.account_no = m.group(1).replace(" ", "")
    elif m := _MINIMUM.match(line):
        bill.minimum = _money(m.group(1))
    elif m := _HEADER_DUE.match(line):
        bill.header_due = _money(m.group(1))


def _row(bill: _Bill, row: re.Match[str], card_last4: str | None) -> _Entry | None:
    purchased, booked = _day(row.group(1)), _day(row.group(2))
    details = row.group(3)
    credit = bool(row.group(5))
    figure = _money(row.group(4))
    if card_last4 is None:
        _bill_level(bill, purchased, details, figure if not credit else -figure)
        return None
    return _Entry(purchased, booked, details, figure if credit else -figure, card_last4)


def _bill_level(bill: _Bill, day: date, text: str, owed: Decimal) -> None:
    """A row above the card blocks: a payment received (credit), late interest or a fee (debit)."""
    lowered = text.lower()
    if _PAYMENT_TEXT.match(text) or "zahlung" in lowered:
        bill.bill_lines.append(
            StatementLine(
                external_ref=None,
                date=day,
                booking_date=day,
                value_date=None,
                amount=-owed,
                currency=default_currency(),
                description=text,
                merchant_raw=PAYMENT_MERCHANT,
                hint_kind=TxnKind.SETTLEMENT,
            )
        )
        return
    merchant = INTEREST_MERCHANT if "zins" in lowered else FEE_MERCHANT
    bill.bill_lines.append(
        StatementLine(
            external_ref=None,
            date=day,
            booking_date=day,
            value_date=None,
            amount=-owed,
            currency=default_currency(),
            description=text,
            merchant_raw=merchant,
        )
    )


def _slip(bill: _Bill, raw_lines: list[str]) -> None:
    text = "\n".join(raw_lines)
    iban = _SLIP_IBAN.search(text)
    bill.iban = valid_iban(iban.group(1)) if iban else None
    ref = _SLIP_REF.search(text)
    bill.reference = ref.group(1).replace(" ", "") if ref else None


# --- reconciling and building the statement -----------------------------------------------


def _card_line(entry: _Entry, currency: str, warnings: list[str]) -> StatementLine:
    details = entry.details
    original_amount: Decimal | None = None
    original_currency: str | None = None
    fx_rate: Decimal | None = None
    if entry.rate is not None:
        if entry.rate_chf is None or abs(entry.rate_chf) != abs(entry.amount):
            raise ParseError("The exchange rate row of a purchase does not match its CHF amount")
        foreign = _FOREIGN_TAIL.match(details)
        if foreign is None:
            warnings.append("A foreign purchase has no readable original amount; the CHF amount was kept")
        else:
            details = foreign.group(1)
            original_currency = foreign.group(2)
            magnitude = _money(foreign.group(3))
            original_amount = -magnitude if entry.amount < 0 else magnitude
            fx_rate = entry.rate
    merchant, _place = _split_details(details)
    description = details if not entry.category else f"{details} ({entry.category})"
    return StatementLine(
        external_ref=None,
        date=entry.purchased,
        booking_date=entry.booked,
        value_date=None,
        amount=entry.amount,
        currency=currency,
        original_amount=original_amount,
        original_currency=original_currency,
        fx_rate=fx_rate,
        description=description,
        merchant_raw=merchant or details,
        card_last4=entry.card_last4,
    )


def _statement(bill: _Bill, currency: str) -> ParsedStatement:
    if bill.bill_date is None:
        raise ParseError("The bill date was not found")
    if bill.total_owed is None:
        raise ParseError("The bill does not show its total amount")
    previous = bill.previous_total if bill.previous_total is not None else ZERO
    warnings = list(bill.warnings)
    card_lines = [_card_line(e, currency, warnings) for e in bill.entries]
    if bill.card_totals:
        printed = money_sum(bill.card_totals)
        if printed != -money_sum(line.amount for line in card_lines):
            raise ParseError("The card total does not equal the card lines (a line was not read)")
    lines = [line.model_copy(update={"currency": currency}) for line in bill.bill_lines] + card_lines
    owed = previous - money_sum(line.amount for line in lines)
    if owed != bill.total_owed:
        raise ParseError(
            "The bill does not add up: the previous total, payments, fees and card lines differ from its total"
        )
    if bill.total_owed > ZERO and bill.header_due is not None and bill.header_due != bill.total_owed:
        raise ParseError("The bill does not add up: the amount due differs from its total")

    dates = [line.date for line in lines]
    start = (
        bill.previous_date + timedelta(days=1)
        if bill.previous_date is not None
        else (min(dates) if dates else bill.bill_date)
    )
    meta = {k: v for k, v in (("limit", bill.limit), ("due_date", bill.due)) if v}
    if bill.minimum is not None:
        meta["minimum_due"] = f"{bill.minimum:.2f}"
    last4s = {line.card_last4 for line in card_lines if line.card_last4}
    account = AccountHint(
        kind=AccountKind.CARD,
        institution=VisecaPdf.institution,
        currency=currency,
        card_last4=next(iter(last4s)) if len(last4s) == 1 else None,
        name=PRODUCT_NAME if bill.product else None,
        settlement_iban=bill.iban,
        settlement_reference=bill.reference,
    )
    suffix = (bill.account_no or "")[-4:]
    return ParsedStatement(
        account=account,
        statement_id=f"{suffix}-{bill.bill_date.isoformat()}" if suffix else bill.bill_date.isoformat(),
        sequence_no=None,
        period_start=start,
        period_end=bill.bill_date,
        opening_balance=-previous,
        closing_balance=-bill.total_owed,
        lines=lines,
        warnings=warnings,
        meta=meta,
    )
