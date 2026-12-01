"""camt.053 (ISO 20022) bank statements, with Valiant's quirks.

- Card payments (CCRD/POSD): Cdtr is the account owner, the real merchant is in RmtInf/Ustrd.
- TWINT: the info is in AddtlTxInf ("TWINT Belastung Migros 0400001234567").
- E-banking (ICDT): Cdtr holds the real creditor.
- Salary (RCDT/SALA): Dbtr holds the employer.
- Standing orders (ICDT/STDO): Cdtr holds the real creditor.

XML goes through defusedxml: entity expansion, external entities and DTDs are rejected.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import ClassVar

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as safe_fromstring

from app.connectors._common import card_last4, check_size, statement_currency, valid_iban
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
from app.core.money import parse_amount

NOTPROVIDED = "NOTPROVIDED"
_SNIFF_BYTES = 4096


class ValiantCamt053:
    code: ClassVar[str] = "valiant_camt053"
    label: ClassVar[str] = "camt.053 bank statement (ISO 20022, Valiant)"
    account_kind: ClassVar[AccountKind] = AccountKind.BANK
    institution: ClassVar[str | None] = "Valiant"
    MATCH_POLICY: ClassVar[MatchPolicy] = BANK_POLICY

    def sniff(self, filename: str, head: bytes) -> float:
        text = head[:_SNIFF_BYTES]
        if b"BkToCstmrStmt" in text:
            return 1.0
        if b"camt.053" in text:
            return 0.9
        if filename.lower().endswith(".xml") and text.lstrip().startswith(b"<"):
            return 0.1
        return 0.0

    def parse(self, data: bytes, options: ParseOptions) -> list[ParsedStatement]:
        return parse_camt053(data, options)


# --- XML access (namespace of the root element applies to every path) -----------------


def _namespace(root: ET.Element) -> str:
    return root.tag[1:].split("}")[0] if root.tag.startswith("{") else ""


def _qualify(path: str, ns: str) -> str:
    return "/".join(f"{{{ns}}}{part}" for part in path.split("/")) if ns else path


def _find(el: ET.Element, path: str, ns: str) -> ET.Element | None:
    return el.find(_qualify(path, ns))


def _findall(el: ET.Element, path: str, ns: str) -> list[ET.Element]:
    return el.findall(_qualify(path, ns))


def _text(el: ET.Element | None, path: str, ns: str) -> str:
    if el is None:
        return ""
    found = _find(el, path, ns)
    return found.text.strip() if found is not None and found.text else ""


def _date_of(el: ET.Element | None, path: str, ns: str) -> date | None:
    """`<path>/Dt` or `<path>/DtTm` as a calendar date; None when absent or unreadable."""
    if el is None:
        return None
    raw = _text(el, f"{path}/Dt", ns) or _text(el, f"{path}/DtTm", ns)
    try:
        return date.fromisoformat(raw[:10]) if raw else None
    except ValueError:
        return None


def _signed(amount_text: str, indicator: str, entry_no: int) -> Decimal:
    try:
        amount = parse_amount(amount_text)
    except ValueError as exc:
        raise ParseError("Unreadable amount", entry_no) from exc
    if indicator == "DBIT":
        return -abs(amount)
    if indicator == "CRDT":
        return abs(amount)
    raise ParseError("Entry without a credit/debit indicator", entry_no)


# --- Parsing ----------------------------------------------------------------------------


@dataclass
class _Context:
    ns: str
    currency: str
    owner_lower: str
    warnings: list[str] = field(default_factory=list)


def parse_camt053(data: bytes, options: ParseOptions) -> list[ParsedStatement]:
    """One `ParsedStatement` per `Stmt` in the file."""
    check_size(data, options)
    try:
        # forbid_dtd rejects entity bombs and external entities before expansion.
        root = safe_fromstring(data, forbid_dtd=True)
    except DefusedXmlException as exc:
        raise ParseError("The XML uses a DTD or entities, which are not accepted") from exc
    except ET.ParseError as exc:
        raise ParseError("The file is not valid XML") from exc
    ns = _namespace(root)
    statements = _findall(root, "BkToCstmrStmt/Stmt", ns)
    if not statements:
        raise ParseError("No camt.053 statement found in the file")
    remaining = [options.max_rows]
    return [_parse_statement(stmt, ns, options, remaining) for stmt in statements]


def _parse_statement(
    stmt: ET.Element, ns: str, options: ParseOptions, remaining: list[int]
) -> ParsedStatement:
    account_ccy = _text(stmt, "Acct/Ccy", ns).upper()
    owner = options.owner_name or _text(stmt, "Acct/Ownr/Nm", ns)
    ctx = _Context(ns=ns, currency=account_ccy or statement_currency(options), owner_lower=owner.lower())

    lines: list[StatementLine] = []
    for entry_no, ntry in enumerate(_findall(stmt, "Ntry", ns), start=1):
        remaining[0] -= 1
        if remaining[0] < 0:
            raise ParseError(f"Too many entries (limit {options.max_rows})")
        lines.extend(_entry_lines(ntry, entry_no, ctx))
    _disambiguate_refs(lines, ctx)

    opening, closing, opening_dt, closing_dt = _balances(stmt, ns)
    iban_raw = _text(stmt, "Acct/Id/IBAN", ns)
    iban = valid_iban(iban_raw)
    if iban_raw and iban is None:
        ctx.warnings.append("The account IBAN is not well-formed and was ignored")
    period_start = _text_date(stmt, "FrToDt/FrDtTm", ns) or opening_dt
    period_end = _text_date(stmt, "FrToDt/ToDtTm", ns) or closing_dt
    return ParsedStatement(
        account=AccountHint(
            kind=AccountKind.BANK,
            institution=_text(stmt, "Acct/Svcr/FinInstnId/Nm", ns) or None,
            currency=account_ccy or None,
            iban=iban,
            label=_text(stmt, "Acct/Nm", ns) or None,
        ),
        statement_id=_text(stmt, "Id", ns) or None,
        sequence_no=_int_or_none(_text(stmt, "ElctrncSeqNb", ns) or _text(stmt, "LglSeqNb", ns)),
        period_start=period_start,
        period_end=period_end,
        opening_balance=opening,
        closing_balance=closing,
        lines=lines,
        warnings=ctx.warnings,
    )


def _text_date(el: ET.Element, path: str, ns: str) -> date | None:
    raw = _text(el, path, ns)
    try:
        return date.fromisoformat(raw[:10]) if raw else None
    except ValueError:
        return None


def _int_or_none(text: str) -> int | None:
    return int(text) if text.isdigit() else None


def _balances(stmt: ET.Element, ns: str) -> tuple[Decimal | None, Decimal | None, date | None, date | None]:
    opening: Decimal | None = None
    closing: Decimal | None = None
    opening_dt: date | None = None
    closing_dt: date | None = None
    opening_rank = 99
    for bal in _findall(stmt, "Bal", ns):
        code = _text(bal, "Tp/CdOrPrtry/Cd", ns)
        if code not in ("OPBD", "PRCD", "CLBD"):
            continue
        amount_text = _text(bal, "Amt", ns)
        if not amount_text:
            continue
        value = _signed(amount_text, _text(bal, "CdtDbtInd", ns), 0)
        when = _date_of(bal, "Dt", ns)
        if code == "CLBD":
            if closing is None:
                closing, closing_dt = value, when
        else:
            rank = 0 if code == "OPBD" else 1  # OPBD wins over PRCD
            if rank < opening_rank:
                opening, opening_dt, opening_rank = value, when, rank
    return opening, closing, opening_dt, closing_dt


def _usable_ref(ref: str) -> str | None:
    return ref if ref and ref.upper() != NOTPROVIDED else None


def _entry_lines(ntry: ET.Element, entry_no: int, ctx: _Context) -> list[StatementLine]:
    ns = ctx.ns
    amount_text = _text(ntry, "Amt", ns)
    if not amount_text:
        raise ParseError("Entry without an amount", entry_no)
    indicator = _text(ntry, "CdtDbtInd", ns)
    amount = _signed(amount_text, indicator, entry_no)
    amt_el = _find(ntry, "Amt", ns)
    currency = ((amt_el.get("Ccy") if amt_el is not None else None) or ctx.currency).upper()

    booking = _date_of(ntry, "BookgDt", ns)
    if booking is None:
        raise ParseError("Entry without a readable booking date", entry_no)
    value_date = _date_of(ntry, "ValDt", ns)

    entry_ref = _usable_ref(_text(ntry, "AcctSvcrRef", ns))
    addtl_entry = _text(ntry, "AddtlNtryInf", ns)
    fmly = _text(ntry, "BkTxCd/Domn/Fmly/Cd", ns)
    subfmly = _text(ntry, "BkTxCd/Domn/Fmly/SubFmlyCd", ns)
    tx_code = "/".join(p for p in (_text(ntry, "BkTxCd/Domn/Cd", ns), fmly, subfmly) if p) or None

    base = {
        "date": booking,
        "booking_date": booking,
        "value_date": value_date,
        "currency": currency,
        "bank_tx_code": tx_code,
    }
    details = _findall(ntry, "NtryDtls/TxDtls", ns)
    if not details:
        return [
            StatementLine(
                external_ref=entry_ref,
                amount=amount,
                description=addtl_entry or f"Transaction {abs(amount)} {currency}",
                merchant_raw=addtl_entry or None,
                card_last4=card_last4(addtl_entry),
                **base,
            )
        ]

    amounts = _detail_amounts(details, amount, indicator, entry_no, ctx)
    if amounts is None:
        # Several details but no way to split the entry amount: keep one line, never double count.
        ctx.warnings.append(f"Entry {entry_no} has several details without amounts and was kept as one line")
        details, amounts = details[:1], [amount]
    refs = _detail_refs(details, entry_ref, ns)

    lines: list[StatementLine] = []
    for txd, ref, line_amount in zip(details, refs, amounts, strict=True):
        parties = _detail_fields(txd, ctx, fmly, addtl_entry, indicator)
        original_amount, original_currency = _original(txd, ctx, currency, indicator, entry_no)
        lines.append(
            StatementLine(
                external_ref=ref,
                amount=line_amount,
                original_amount=original_amount,
                original_currency=original_currency,
                description=parties.description or f"Transaction {abs(line_amount)} {currency}",
                merchant_raw=parties.merchant or None,
                counterparty_name=parties.counterparty or None,
                counterparty_iban=_counterparty_iban(txd, ctx, indicator),
                creditor_ref=_creditor_ref(txd, ns),
                card_last4=card_last4(parties.description) or card_last4(_text(txd, "AddtlTxInf", ns)),
                **base,
            )
        )
    return lines


def _detail_amounts(
    details: list[ET.Element], entry_amount: Decimal, indicator: str, entry_no: int, ctx: _Context
) -> list[Decimal] | None:
    if len(details) == 1:
        return [entry_amount]
    own = [_text(txd, "Amt", ctx.ns) for txd in details]
    if not all(own):
        return None
    amounts = [_signed(text, indicator, entry_no) for text in own]
    if sum(amounts, Decimal(0)) != entry_amount:
        ctx.warnings.append(f"Entry {entry_no}: the detail amounts do not add up to the entry amount")
    return amounts


def _detail_refs(details: list[ET.Element], entry_ref: str | None, ns: str) -> list[str | None]:
    """Plan B.2: the detail's own AcctSvcrRef, else `<entry ref>:<index>`; NOTPROVIDED counts as absent."""
    own_refs = [_usable_ref(_text(txd, "Refs/AcctSvcrRef", ns)) for txd in details]
    several = len(details) > 1
    out: list[str | None] = []
    for index, own in enumerate(own_refs):
        # Valiant gives every detail of one entry the same reference: that is no identity.
        shared = own is not None and several and (own == entry_ref or own_refs.count(own) > 1)
        if own is not None and not shared:
            out.append(own)
        elif entry_ref is not None:
            out.append(f"{entry_ref}:{index}")
        else:
            out.append(None)
    return out


def _disambiguate_refs(lines: list[StatementLine], ctx: _Context) -> None:
    """A reference repeated inside one statement would make the second line look like a duplicate."""
    seen: dict[str, int] = {}
    for index, line in enumerate(lines):
        ref = line.external_ref
        if ref is None:
            continue
        count = seen.get(ref, 0)
        seen[ref] = count + 1
        if count:
            lines[index] = line.model_copy(update={"external_ref": f"{ref}#{count}"})
            ctx.warnings.append("A reference occurs more than once in the statement and was made unique")


def _creditor_ref(txd: ET.Element, ns: str) -> str | None:
    """The structured creditor reference of a detail (`RmtInf/Strd/CdtrRefInf/Ref`: a QR reference or an
    ISO 11649 creditor reference), without spaces. It names what a payment is for, for example which
    card account a bill payment settles."""
    ref = "".join(_text(txd, "RmtInf/Strd/CdtrRefInf/Ref", ns).split()).upper()
    return ref or None


def _counterparty_iban(txd: ET.Element, ctx: _Context, indicator: str) -> str | None:
    path = "RltdPties/CdtrAcct/Id/IBAN" if indicator == "DBIT" else "RltdPties/DbtrAcct/Id/IBAN"
    return valid_iban(_text(txd, path, ctx.ns))


def _original(
    txd: ET.Element, ctx: _Context, currency: str, indicator: str, entry_no: int
) -> tuple[Decimal | None, str | None]:
    """Foreign-currency amount of the detail (AmtDtls/InstdAmt or TxAmt) when it differs from the booking."""
    for path in ("AmtDtls/InstdAmt/Amt", "AmtDtls/TxAmt/Amt"):
        el = _find(txd, path, ctx.ns)
        if el is None or not el.text:
            continue
        original_ccy = (el.get("Ccy") or "").upper()
        if original_ccy and original_ccy != currency:
            return _signed(el.text.strip(), indicator, entry_no), original_ccy
    return None, None


@dataclass
class _Parties:
    description: str
    merchant: str
    counterparty: str


def _real(name: str, owner_lower: str) -> bool:
    """True for a party name that is neither empty, NOTPROVIDED nor the account owner."""
    return bool(name) and name != NOTPROVIDED and name.lower() != owner_lower


def _name_with_remittance(name: str, remittance: str) -> str:
    return name + (f" - {remittance}" if remittance else "")


def _detail_fields(txd: ET.Element, ctx: _Context, fmly: str, addtl_entry: str, indicator: str) -> _Parties:
    """Smart merchant extraction. For card payments Cdtr is the account owner and the real
    merchant sits in the remittance text; for transfers the other party's name is the merchant."""
    ns = ctx.ns
    cdtr = _text(txd, "RltdPties/Cdtr/Nm", ns)
    dbtr = _text(txd, "RltdPties/Dbtr/Nm", ns)
    remittance = " ".join(
        el.text.strip() for el in _findall(txd, "RmtInf/Ustrd", ns) if el.text and el.text.strip()
    )
    addtl_tx = _text(txd, "AddtlTxInf", ns)
    cdtr_real = _real(cdtr, ctx.owner_lower)
    dbtr_real = _real(dbtr, ctx.owner_lower)

    description = ""
    merchant = ""
    if fmly == "CCRD":
        description = remittance or addtl_tx or addtl_entry
        merchant = extract_merchant(description)
    elif fmly == "ICDT":
        if cdtr_real:
            merchant = cdtr
            description = _name_with_remittance(cdtr, remittance)
        else:
            description = addtl_tx or remittance or addtl_entry
            merchant = extract_merchant(description)
    elif fmly == "RCDT":
        if dbtr_real:
            merchant, description = dbtr, _name_with_remittance(dbtr, remittance)
        elif cdtr_real:
            merchant, description = cdtr, _name_with_remittance(cdtr, remittance)
        else:
            description = addtl_tx or remittance or addtl_entry
            merchant = extract_merchant(description)
    else:
        description = addtl_tx or remittance or addtl_entry
        is_twint = "twint" in cdtr.lower() or "twint" in description.lower()
        if is_twint and description:
            merchant = extract_merchant(description)
        elif cdtr_real and not is_twint:
            merchant = cdtr
        elif dbtr_real:
            merchant = dbtr
        else:
            merchant = extract_merchant(description)

    merchant = merchant or extract_merchant(description)
    description = description or merchant
    other, other_real = (cdtr, cdtr_real) if indicator == "DBIT" else (dbtr, dbtr_real)
    counterparty = other if other_real else ""
    return _Parties(description=description, merchant=merchant, counterparty=counterparty)


def extract_merchant(text: str) -> str:
    """Merchant name from Swiss bank description text.

    "Zahlung - Lidl Emmenbruecke - 30.12.2023 14:32 - Karten-Nr. 535445******3303" -> "Lidl Emmenbruecke"
    "TWINT Belastung Migros Willisau 0400001234567" -> "Migros Willisau"
    "- PAYPAL *TWITCHINTER - 28.12.2023 00:00 - Karten-Nr. 535445******3303" -> "PAYPAL *TWITCHINTER"
    """
    if not text:
        return ""
    t = re.sub(r"^(?:Zahlung\s*)?-\s*", "", text.strip(), flags=re.IGNORECASE)
    twint = re.match(r"TWINT\s+(?:Belastung|Gutschrift)\s+(.+)", t, re.IGNORECASE)
    if twint:
        t = re.sub(r"\s*\+\d{10,}.*$", "", twint.group(1))
        t = re.sub(r"\s*\d{13,}.*$", "", t)
        return t.strip().rstrip(",")
    t = re.sub(r"\s*-\s*\d{2}\.\d{2}\.\d{4}\s+\d{2}:\d{2}.*$", "", t)
    t = re.sub(r"\s*-?\s*Karten?-?Nr\.?\s*\d+\*+\d+.*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+\d{10,}$", "", t)
    return t.strip().rstrip(",")
