"""Builders for synthetic statement files and a thin wrapper around the pipeline (tests only).

Everything here is invented: no real account numbers, people or amounts.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingest.pipeline import ingest_statement_file
from app.ingest.report import ImportReport
from app.models.account import Account
from app.models.enums import ActorKind
from app.models.ledger import Transaction
from app.services.actor import Actor

IBAN = "CH0000000000000000000"
OTHER_IBAN = "CH1111111111111111111"
NS = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.04"


def entry(
    day: str,
    amount: str,
    text: str,
    ref: str | None = None,
    value: str | None = None,
    sign: str | None = None,
    iban: str | None = None,
    qrr: str | None = None,
) -> dict[str, Any]:
    """One camt entry. `amount` is signed (`-12.30`); `ref` None leaves the reference out; `iban` is the
    creditor account and `qrr` the structured QR reference of a payment."""
    return {
        "day": day,
        "amount": amount,
        "text": text,
        "ref": ref,
        "value": value or day,
        "iban": iban,
        "qrr": qrr,
    }


def _ntry(e: dict[str, Any]) -> str:
    amount = Decimal(e["amount"])
    indicator = "DBIT" if amount < 0 else "CRDT"
    ref = f"<AcctSvcrRef>{e['ref']}</AcctSvcrRef>" if e["ref"] else ""
    detail_ref = f"<Refs><AcctSvcrRef>{e['ref']}</AcctSvcrRef></Refs>" if e["ref"] else ""
    parties = (
        f"<RltdPties><CdtrAcct><Id><IBAN>{e['iban']}</IBAN></Id></CdtrAcct></RltdPties>"
        if e.get("iban")
        else ""
    )
    strd = (
        "<Strd><CdtrRefInf><Tp><CdOrPrtry><Prtry>QRR</Prtry></CdOrPrtry></Tp>"
        f"<Ref>{e['qrr']}</Ref></CdtrRefInf></Strd>"
        if e.get("qrr")
        else ""
    )
    return (
        f'<Ntry><Amt Ccy="CHF">{abs(amount):.2f}</Amt><CdtDbtInd>{indicator}</CdtDbtInd><Sts>BOOK</Sts>'
        f"<BookgDt><Dt>{e['day']}</Dt></BookgDt><ValDt><Dt>{e['value']}</Dt></ValDt>{ref}"
        "<BkTxCd><Domn><Cd>PMNT</Cd><Fmly><Cd>CCRD</Cd><SubFmlyCd>POSD</SubFmlyCd></Fmly></Domn></BkTxCd>"
        f"<NtryDtls><TxDtls>{detail_ref}{parties}<RmtInf>{strd}<Ustrd>{escape(e['text'])}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>"
    )


def stmt(
    entries: list[dict[str, Any]],
    *,
    start: str,
    end: str,
    opening: str | None,
    closing: str | None = None,
    iban: str | None = IBAN,
    currency: str = "CHF",
    stmt_id: str = "S1",
    label: str | None = None,
) -> str:
    """One `<Stmt>`. `closing` defaults to opening plus the entries (a consistent statement)."""
    if opening is not None and closing is None:
        closing = str(Decimal(opening) + sum((Decimal(e["amount"]) for e in entries), Decimal(0)))

    def bal(code: str, value: str, day: str) -> str:
        amount = Decimal(value)
        sign = "CRDT" if amount >= 0 else "DBIT"
        return (
            f'<Bal><Tp><CdOrPrtry><Cd>{code}</Cd></CdOrPrtry></Tp><Amt Ccy="{currency}">{abs(amount):.2f}</Amt>'
            f"<CdtDbtInd>{sign}</CdtDbtInd><Dt><Dt>{day}</Dt></Dt></Bal>"
        )

    balances = ""
    if opening is not None and closing is not None:
        balances = bal("OPBD", opening, start) + bal("CLBD", closing, end)
    acct_id = (f"<Id><IBAN>{iban}</IBAN></Id>" if iban else "") + (f"<Nm>{label}</Nm>" if label else "")
    return (
        f"<Stmt><Id>{stmt_id}</Id>"
        f"<FrToDt><FrDtTm>{start}T00:00:00</FrDtTm><ToDtTm>{end}T23:59:59</ToDtTm></FrToDt>"
        f"<Acct>{acct_id}<Ccy>{currency}</Ccy><Ownr><Nm>Example Owner</Nm></Ownr></Acct>"
        f"{balances}{''.join(_ntry(e) for e in entries)}</Stmt>"
    )


def camt_file(*statements: str) -> bytes:
    body = "".join(statements)
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><Document xmlns="{NS}"><BkToCstmrStmt>'
        f"<GrpHdr><MsgId>M</MsgId></GrpHdr>{body}</BkToCstmrStmt></Document>"
    ).encode()


def camt(entries: list[dict[str, Any]], **kw: Any) -> bytes:
    return camt_file(stmt(entries, **kw))


def valiant_csv(rows: list[tuple[str, str, str]]) -> bytes:
    """`(dd.mm.yy, text, amount)` rows of the legacy Valiant CSV (no references, no balances)."""
    lines = ["Datum;Buchungstext;Betrag;Saldo;Valuta"]
    lines.extend(f"{d};{text};{amount};0.00;{d}" for d, text, amount in rows)
    return ("\n".join(lines) + "\n").encode()


def actor(user_id: str, kind: ActorKind = ActorKind.USER) -> Actor:
    return Actor(kind=kind, user_id=user_id)


async def run_import(
    db: AsyncSession, user_id: str, data: bytes, name: str = "statement.xml", **kw: Any
) -> ImportReport:
    return await ingest_statement_file(db, actor(user_id), data=data, filename=name, **kw)


async def make_account(
    db: AsyncSession,
    user_id: str,
    *,
    name: str = "Main",
    kind: str = "bank",
    iban: str | None = IBAN,
    **kw: Any,
) -> Account:
    account = Account(user_id=user_id, name=name, kind=kind, currency="CHF", iban=iban, **kw)
    db.add(account)
    await db.flush()
    return account


async def rows_of(db: AsyncSession, account_id: str, *, status: str | None = None) -> list[Transaction]:
    stmt_ = select(Transaction).where(Transaction.account_id == account_id)
    if status:
        stmt_ = stmt_.where(Transaction.status == status)
    return list(
        (await db.execute(stmt_.order_by(Transaction.date, Transaction.created_at, Transaction.id))).scalars()
    )


async def add_pending(
    db: AsyncSession,
    user_id: str,
    account_id: str,
    day: date,
    amount: str,
    *,
    merchant: str = "Pending shop",
    **fields: Any,
) -> Transaction:
    row = Transaction(
        user_id=user_id,
        account_id=account_id,
        status="pending",
        date=day,
        amount=Decimal(amount),
        currency="CHF",
        merchant=merchant,
        merchant_raw=fields.pop("merchant_raw", None),
        source=fields.pop("source", "valiant_mail"),
        **fields,
    )
    db.add(row)
    await db.flush()
    return row
