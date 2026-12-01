"""Broker transaction exports (Excel or CSV) -> normalized portfolio events (pure).

`parse_export` reads the file with a profile (a built-in one such as the Saxo transactions
export, or one built from the user's column mapping), finds the header row, and turns every
row into a `PortfolioEvent`. No database, no network, no clock. Bad structure raises
`ParseError`; single bad rows are skipped and reported as warnings (row numbers only).
"""

from __future__ import annotations

import hashlib
import io
import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from app.connectors._common import SkipLog, csv_rows, decode_text, excerpt
from app.connectors.base import ParseError, ParseOptions
from app.connectors.broker_events import (
    APPLIED_KINDS,
    CASH_ONLY_KINDS,
    EventKind,
    ParsedExport,
    PortfolioEvent,
)
from app.connectors.broker_profiles import (
    FIELDS,
    PROFILES,
    REQUIRED,
    BrokerMapping,
    BrokerProfile,
    norm_header,
    profile_from_mapping,
)
from app.connectors.broker_saxo import instrument_type_word, merge_saxo
from app.connectors.broker_values import cell_date, cell_decimal, cell_text, valid_isin
from app.connectors.broker_xlsx import is_xlsx, read_workbook
from app.connectors.generic_csv import sniff_delimiter

_HEADER_SCAN_ROWS = 40
_MAX_REF_ID = 70


def _match_columns(profile: BrokerProfile, header: Sequence[Any]) -> dict[str, int]:
    """field -> column index; one header serves one field, aliases tried in order."""
    keys = [norm_header(h) for h in header]
    taken: set[int] = set()
    found: dict[str, int] = {}
    for fld in FIELDS:
        for alias in profile.aliases.get(fld, ()):
            idx = next(
                (i for i, k in enumerate(keys) if k and k == norm_header(alias) and i not in taken), None
            )
            if idx is not None:
                found[fld] = idx
                taken.add(idx)
                break
    return found


def _find_header(rows: list[list[Any]], profile: BrokerProfile) -> tuple[int, dict[str, int]] | None:
    best: tuple[int, dict[str, int]] | None = None
    for i, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        found = _match_columns(profile, row)
        if all(f in found for f in REQUIRED) and (best is None or len(found) > len(best[1])):
            best = (i, found)
    return best


def _no_header_error(profile: BrokerProfile, rows: list[list[Any]]) -> ParseError:
    first = next((r for r in rows[:_HEADER_SCAN_ROWS] if any(cell_text(c) for c in r)), [])
    headers = [excerpt(cell_text(c), 30) for c in first if cell_text(c)][:40]
    found = _match_columns(profile, first)
    missing = [f for f in REQUIRED if f not in found]
    expected = "; ".join(f"{f}: {', '.join(profile.aliases.get(f, ())[:6])}" for f in missing)
    return ParseError(
        f"Could not find the columns of the {profile.label}. Headers found: {headers or 'none'}. "
        f"Missing fields: {', '.join(missing)} (accepted headers, {expected}). "
        "Add the file's header names to the profile aliases, or use the mapped mode."
    )


def classify_type(raw: str, profile: BrokerProfile) -> str:
    """Kind word for a type text: an EventKind value, or "trade"/"cash" (decided by sign)."""
    text = raw.strip().lower()
    if text in profile.type_map:
        return profile.type_map[text]
    for pattern, kind in profile.type_rules:
        if re.search(pattern, text):
            return kind
    return EventKind.UNSUPPORTED.value


def _resolve_kind(word: str, qty: Decimal | None, amount: Decimal | None) -> EventKind:
    """A generic "trade" is a sell when the quantity is negative (or, without one, cash comes in);
    a generic "cash" row is a deposit or withdrawal by the sign of its amount."""
    if word == "trade":
        if qty:
            return EventKind.SELL if qty < 0 else EventKind.BUY
        return EventKind.BUY if amount is not None and amount < 0 else EventKind.SELL
    if word == "cash":
        return EventKind.WITHDRAWAL if amount is not None and amount < 0 else EventKind.DEPOSIT
    return EventKind(word)


def _cash_amount(kind: EventKind, amount: Decimal | None) -> Decimal | None:
    """The signed cash effect: the kind decides the direction, dividends and interest keep the file's sign."""
    if amount is None:
        return None
    if kind in (EventKind.DEPOSIT, EventKind.SELL):
        return abs(amount)
    if kind in (EventKind.WITHDRAWAL, EventKind.FEE, EventKind.BUY):
        return -abs(amount)
    return amount


def _ref(event_id: str, kind: EventKind) -> str:
    ident = event_id if len(event_id) <= _MAX_REF_ID else hashlib.sha256(event_id.encode()).hexdigest()[:40]
    return f"{ident}:{kind.value}"


def _content_hash(ev: dict[str, Any]) -> str:
    parts = [ev["kind"].value, ev["executed_at"].isoformat(), ev["symbol"] or "", ev["isin"] or ""]
    parts += [str(ev["quantity"]), str(ev["price"]), str(ev["amount"]), ev["instrument_currency"] or ""]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:40]


def _row_event(
    row: list[Any], row_no: int, cols: dict[str, int], profile: BrokerProfile, account_ccy: str | None
) -> dict[str, Any]:
    def raw(fld: str) -> Any:
        i = cols.get(fld)
        return row[i] if i is not None and i < len(row) else None

    sep = profile.decimal_separator
    raw_type = cell_text(raw("type"))
    quantity = cell_decimal(raw("quantity"), sep)
    amount = cell_decimal(raw("amount"), sep)
    kind = _resolve_kind(classify_type(raw_type, profile), quantity, amount)
    isin = valid_isin(cell_text(raw("isin")))
    return {
        "row_no": row_no,
        "kind": kind,
        "executed_at": cell_date(raw("date"), profile.date_formats),
        "symbol": cell_text(raw("symbol")) or None,
        "isin": isin,
        "name": cell_text(raw("name"))[:255] or None,
        "quantity": abs(quantity) if quantity is not None else Decimal(0),
        "price": abs(cell_decimal(raw("price"), sep) or Decimal(0)),
        "instrument_currency": cell_text(raw("instrument_currency")) or None,
        "amount": _cash_amount(kind, amount),
        "account_currency": (cell_text(raw("account_currency")) or account_ccy or None),
        "fees": abs(cell_decimal(raw("fees"), sep) or Decimal(0)),
        "event_id": cell_text(raw("external_ref")),
        "raw_type": raw_type[:40],
        "instrument_type": instrument_type_word(raw("instrument_type")),
    }


def _validate(ev: dict[str, Any]) -> str | None:
    """A reason to skip the row, or None."""
    kind: EventKind = ev["kind"]
    if kind in CASH_ONLY_KINDS or kind in (EventKind.DIVIDEND, EventKind.FEE, EventKind.INTEREST):
        return None if ev["amount"] is not None else "no amount"
    if kind in (EventKind.BUY, EventKind.SELL):
        if not ev["quantity"]:
            return "no quantity"
        if not (ev["symbol"] or ev["isin"]):
            return "no instrument"
        if not ev["price"] and ev["amount"] is None:
            return "no price or amount"
    return None


def _events(rows: list[list[Any]], head: int, cols: dict[str, int], profile: BrokerProfile,
            account_ccy: str | None, skipped: SkipLog) -> list[PortfolioEvent]:  # fmt: skip
    seen: dict[str, int] = {}
    content_seen: set[str] = set()
    out: list[PortfolioEvent] = []
    for offset, row in enumerate(rows[head + 1 :], start=head + 2):
        if not any(cell_text(c) for c in row):
            continue
        if not cell_text(row[cols["date"]] if cols["date"] < len(row) else None):
            skipped.skip(offset, "no date (summary or blank row)")
            continue
        try:
            ev = _row_event(row, offset, cols, profile, account_ccy)
        except ValueError:
            skipped.skip(offset, "unreadable date, number or type")
            continue
        reason = _validate(ev)
        if reason:
            skipped.skip(offset, reason)
            continue
        digest = _content_hash(ev)
        if ev["event_id"]:
            key = _ref(ev["event_id"], ev["kind"])
            if f"{key}|{digest}" in content_seen:
                skipped.skip(offset, "exact duplicate of an earlier row")
                continue
            content_seen.add(f"{key}|{digest}")
        else:
            key = f"h:{digest}"
        seen[key] = seen.get(key, 0) + 1
        ref = key if seen[key] == 1 else f"{key}#{seen[key]}"
        fields = {k: v for k, v in ev.items() if k != "event_id"}
        out.append(PortfolioEvent(external_ref=ref, **fields))
    out.sort(key=lambda e: (e.executed_at, e.row_no))
    return out


def _csv_rows(data: bytes, options: ParseOptions) -> list[list[Any]]:
    text = decode_text(data).strip()
    if not text:
        raise ParseError("The file is empty")
    return list(csv_rows(io.StringIO(text), sniff_delimiter(text), options))


def parse_export(
    data: bytes,
    filename: str,
    *,
    profile: BrokerProfile | None = None,
    mapping: BrokerMapping | None = None,
    options: ParseOptions | None = None,
    account_currency: str | None = None,
) -> ParsedExport:
    """Parse an Excel or CSV export. Give a profile (default: the Saxo one) or a mapping."""
    opts = options or ParseOptions()
    prof = profile_from_mapping(mapping) if mapping else (profile or PROFILES["saxo_transactions"])
    ccy = (mapping.account_currency if mapping else None) or account_currency
    sheets = (
        read_workbook(filename, data, opts) if is_xlsx(filename, data) else [("csv", _csv_rows(data, opts))]
    )
    first_rows: list[list[Any]] = []
    if prof.code == "saxo_transactions":
        sheets = merge_saxo(list(sheets))
    for _name, rows in sheets:
        first_rows = first_rows or rows
        located = _find_header(rows, prof)
        if located is None:
            continue
        head, cols = located
        skipped = SkipLog()
        events = _events(rows, head, cols, prof, ccy.upper() if ccy else None, skipped)
        total = sum(1 for r in rows[head + 1 :] if any(cell_text(c) for c in r))
        warnings = skipped.warnings()
        ignored = [e for e in events if e.kind not in APPLIED_KINDS]
        if ignored:
            warnings.append(
                f"{len(ignored)} row(s) are not applied (corporate actions, currency conversions or unknown types)"
            )
        return ParsedExport(profile=prof.code, events=events, warnings=warnings, rows_total=total)
    raise _no_header_error(prof, first_rows)
