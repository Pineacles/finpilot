"""PostFinance PDF statements: the bank statement (Kontoauszug) and the credit card bill.

The text of every page is extracted with pdfplumber and parsed line by line (pure functions on
text, so the layout logic is testable without a PDF). Credit and debit are told apart by keywords
because the column positions are not stable across statements. Without a stable reference the
identity of a line comes from the content hash (plan B.2).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import ClassVar

from app.connectors._common import check_size, parse_day, single_statement, statement_currency, valid_iban
from app.connectors.base import (
    BANK_POLICY,
    AccountHint,
    AccountKind,
    MatchPolicy,
    ParsedStatement,
    ParseError,
    ParseOptions,
    StatementLine,
)
from app.connectors.pdf_sandbox import extract_pages
from app.connectors.viseca_pdf import is_viseca_text
from app.core.money import parse_amount

_DATE_FORMAT = ("%d.%m.%y",)
_DATE_RE = re.compile(r"^(\d{2}\.\d{2}\.\d{2})\s+(.+)")
_TXN_START = (
    "KAUF/",
    "LASTSCHRIFT",
    "PF PAY",
    "TWINT GELD",
    "GUTSCHRIFT",
    "PREIS FÜR",
    "PREIS FUR",
    "VERGÜTUNG",
)
_CREDIT_WORDS = ("GUTSCHRIFT", "GELD EMPFANGEN", "LOHN", "GEHALT")
_NUMBER = r"\d{1,3}(?:[ ']\d{3})+\.\d{2}|\d+\.\d{2}"
_AMOUNT_RE = re.compile(rf"(?:^|\s)({_NUMBER})(?:\s|$)")
_ANY_AMOUNT_RE = re.compile(f"({_NUMBER})")
_TRAILING_AMOUNT = re.compile(rf"\s+(?:{_NUMBER})\s+\d{{2}}\.\d{{2}}\.\d{{2}}.*$")
_DATE_LIKE = re.compile(r"^\d{2}\.\d{2}\.\d{2}$")
_IBAN_LINE = re.compile(r"IBAN[:\s]+([A-Z]{2}\d{2}(?:\s[A-Z0-9]{4}){2,7}(?:\s[A-Z0-9]{1,4})?)\b")
_CC_MARKERS = ("Kreditkartenrechnung", "Mastercard", "Kartenkonto")
_CC_TXN = re.compile(r"^(\d{2}\.\d{2}\.\d{2})\s+(?:(\d{2}\.\d{2}\.\d{2})\s+)?(.+?)\s+(-?[\d']+\.\d{2})$")
_CC_FOREIGN = re.compile(r"\s+([A-Z]{3})\s+([\d'.]+)$")


class PostfinancePdf:
    code: ClassVar[str] = "postfinance_pdf"
    label: ClassVar[str] = "PostFinance PDF (statement or card bill)"
    account_kind: ClassVar[AccountKind] = AccountKind.BANK
    institution: ClassVar[str | None] = "PostFinance"
    MATCH_POLICY: ClassVar[MatchPolicy] = BANK_POLICY

    def sniff(self, filename: str, head: bytes) -> float:
        if head.startswith(b"%PDF"):
            return 0.6  # the layout cannot be told from the head; parse() rejects other PDFs
        return 0.1 if filename.lower().endswith(".pdf") else 0.0

    def sniff_text(self, text: str) -> float:
        """The page text decides: a Viseca bill is never this connector's, any other PDF still is
        (parse() then refuses what it cannot read, with its own message)."""
        return 0.0 if is_viseca_text(text) else 0.6

    def parse(self, data: bytes, options: ParseOptions) -> list[ParsedStatement]:
        check_size(data, options)
        pages = _page_texts(data, options)
        sample = "\n".join(pages[:2])
        if is_viseca_text(sample):
            raise ParseError(
                "This is a Viseca card bill; it needs the Viseca bill import, not the PostFinance one"
            )
        lines = [line.strip() for page in pages for line in page.split("\n")]
        if len(lines) > options.max_rows:
            raise ParseError(f"The PDF has too many text lines (limit {options.max_rows})")
        if any(marker in sample for marker in _CC_MARKERS):
            return [_card_statement(lines, options)]
        return [_bank_statement(lines, options)]


def _page_texts(data: bytes, options: ParseOptions) -> list[str]:
    """Page texts, extracted in a limited child process (the PDF is untrusted)."""
    return extract_pages(data, options.max_pdf_pages)


# --- Bank statement -----------------------------------------------------------------------


@dataclass
class _RawTxn:
    date_str: str | None
    lines: list[str]
    amount: Decimal | None


@dataclass
class _BankScan:
    txns: list[_RawTxn] = field(default_factory=list)
    saldos: list[Decimal] = field(default_factory=list)
    iban: str | None = None
    table_seen: bool = False


def _bank_statement(lines: list[str], options: ParseOptions) -> ParsedStatement:
    scan = _scan_bank_lines(lines)
    if not scan.table_seen:
        raise ParseError("Not a recognised PostFinance statement: the transaction table was not found")
    out: list[StatementLine] = []
    skipped = 0
    for txn in scan.txns:
        line = _bank_line(txn, statement_currency(options))
        if line is None:
            skipped += 1
        else:
            out.append(line)
    warnings = [f"{skipped} entry(ies) without a readable date or amount were skipped"] if skipped else []
    opening = closing = None
    if len(scan.saldos) >= 2:
        opening, closing = scan.saldos[0], scan.saldos[-1]
    elif scan.saldos:
        warnings.append("Only one Kontostand line was found; no balance was taken")
    account = AccountHint(
        kind=AccountKind.BANK,
        institution=PostfinancePdf.institution,
        currency=statement_currency(options),
        iban=scan.iban,
    )
    return single_statement(account, out, warnings, opening_balance=opening, closing_balance=closing)


def _is_noise(line: str) -> bool:
    return (
        line in ("00.630000", "ED", "65600")
        or line.startswith(("Seite ", "IBAN ", "Kontonummer ", "Bitte überprüfen", "Freundliche"))
        or ("PostFinance" in line and "AG" in line)
        or (line.startswith("Datum ") and "IBAN" not in line)
    )


def _scan_bank_lines(lines: list[str]) -> _BankScan:
    scan = _BankScan()
    current_date: str | None = None
    for line in lines:
        if not line:
            continue
        if scan.iban is None:
            found = _IBAN_LINE.search(line)
            scan.iban = valid_iban(found.group(1)) if found else None
        if "Gutschrift" in line and "Lastschrift" in line and "Valuta" in line:
            scan.table_seen = True
            continue
        if not scan.table_seen or _is_noise(line):
            continue
        date_match = _DATE_RE.match(line)
        if date_match:
            current_date = date_match.group(1)
            rest = date_match.group(2).strip()
            if "Kontostand" in rest:
                saldo = _last_amount(rest)
                if saldo is not None:
                    scan.saldos.append(saldo)
            elif not rest.startswith("Total"):
                scan.txns.append(_RawTxn(current_date, [rest], _first_amount(rest)))
        elif any(line.startswith(kw) for kw in _TXN_START):
            scan.txns.append(_RawTxn(current_date, [line], _first_amount(line)))
        elif scan.txns:
            last = scan.txns[-1]
            last.lines.append(line)
            if last.amount is None:
                last.amount = _first_amount(line)
    return scan


def _bank_line(txn: _RawTxn, currency: str) -> StatementLine | None:
    if txn.amount is None or txn.date_str is None:
        return None
    try:
        day = parse_day(txn.date_str, _DATE_FORMAT)
    except ValueError:
        return None
    full = " ".join(txn.lines)
    amount = abs(txn.amount) if any(kw in full for kw in _CREDIT_WORDS) else -abs(txn.amount)
    description = _TRAILING_AMOUNT.sub("", full).strip()
    return StatementLine(
        external_ref=None,
        date=day,
        booking_date=day,
        value_date=None,
        amount=amount,
        currency=currency,
        description=description,
        merchant_raw=_extract_merchant(description) or None,
    )


def _first_amount(text: str) -> Decimal | None:
    """First `202.90` / `1 147.36` in the line that is not a date."""
    for candidate in _AMOUNT_RE.findall(text):
        cleaned = candidate.strip().replace(" ", "").replace("'", "")
        if _DATE_LIKE.match(cleaned):
            continue
        try:
            return parse_amount(cleaned)
        except ValueError:
            continue
    return None


def _last_amount(text: str) -> Decimal | None:
    found = _ANY_AMOUNT_RE.findall(text)
    if not found:
        return None
    try:
        return parse_amount(found[-1].strip().replace(" ", "").replace("'", ""))
    except ValueError:
        return None


def _extract_merchant(text: str) -> str:
    """Merchant out of a PostFinance booking text; the first 60 characters when no pattern fits."""
    patterns = (
        r"KARTEN NR\.\s*\S+\s+(.+?)(?:\s+\(CH\)|\s+WAREN\s|\s*$)",
        r"(?:PF PAY\s+)?KAUF/\S+\s+VOM\s+\S+\s+(.+?)(?:\s+N/A|\s+PAYMENT\s+ID|\s*$)",
    )
    for pattern in patterns:
        found = re.search(pattern, text)
        if found:
            return found.group(1).strip()
    if "LASTSCHRIFT" in text:
        found = re.search(r"LASTSCHRIFT\s+\S+\s+(.+?)(?:\s+\d{4}\s|\s+SENDER\s)", text)
        if found:
            return found.group(1).strip()
    if "TWINT" in text:
        found = re.search(r"(?:VON|AN)\s+TELEFON-NR\.\s*\S+\s+(.+?)(?:\s+MITTEILUNGEN:|\s*$)", text)
        return found.group(1).strip() if found else "TWINT"
    if text.startswith("PREIS"):
        return text[:60]
    if "GUTSCHRIFT" in text or "AUFTRAGGEBER:" in text:
        found = re.search(r"AUFTRAGGEBER:\s+(.+?)(?:\s+REFERENZEN:|\s+\d{4}\s|\s*$)", text)
        if found:
            return found.group(1).strip()
    return text[:60]


# --- Credit card bill ---------------------------------------------------------------------


def _card_statement(lines: list[str], options: ParseOptions) -> ParsedStatement:
    currency = statement_currency(options)
    saldo_new = _card_saldo_new(lines)
    out: list[StatementLine] = []
    in_txns = False
    for raw in lines:
        line = raw.strip()
        if "Buchung" in line and "Einkauf" in line and "Detail" in line:
            in_txns = True
            continue
        if not in_txns or line.startswith(("Total ", "¹", "Seite ")):
            continue
        parsed = _card_line(line, currency)
        if parsed is not None:
            out.append(parsed)
    if not in_txns:
        raise ParseError("Not a recognised PostFinance card bill: the transaction table was not found")
    account = AccountHint(kind=AccountKind.CARD, institution=PostfinancePdf.institution, currency=currency)
    # The bill shows what is owed; as an account balance that is negative.
    closing = -saldo_new if saldo_new is not None else None
    return single_statement(account, out, [], closing_balance=closing)


def _card_saldo_new(lines: list[str]) -> Decimal | None:
    """Summary row such as `1'035.05 0.00 64.98 1'100.05 301.00 1.65`: the fourth figure is the new balance."""
    for line in lines:
        amounts = re.findall(r"[\d']+\.\d{2}", line)
        if len(amounts) >= 4:
            try:
                return parse_amount(amounts[3])
            except ValueError:
                return None
    return None


def _card_line(line: str, currency: str) -> StatementLine | None:
    match = _CC_TXN.match(line)
    if not match:
        return None
    detail = match.group(3).strip()
    try:
        printed = parse_amount(match.group(4).replace("'", ""))
        booked = parse_day(match.group(1), _DATE_FORMAT)
        purchased = parse_day(match.group(2), _DATE_FORMAT) if match.group(2) else booked
    except ValueError:
        return None
    # On the bill a positive figure is an expense and a negative one a refund.
    amount = -printed
    foreign = _CC_FOREIGN.search(detail)
    original_amount: Decimal | None = None
    original_currency: str | None = None
    if foreign:
        try:
            magnitude = parse_amount(foreign.group(2).replace("'", ""))
            original_amount = -abs(magnitude) if amount < 0 else abs(magnitude)
            original_currency = foreign.group(1)
        except ValueError:
            pass
    return StatementLine(
        external_ref=None,
        date=purchased,
        booking_date=booked,
        value_date=None,
        amount=amount,
        currency=currency,
        original_amount=original_amount,
        original_currency=original_currency,
        description=detail,
        merchant_raw=_CC_FOREIGN.sub("", detail).strip() or None,
    )
