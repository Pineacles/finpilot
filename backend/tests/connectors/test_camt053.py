from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.connectors.base import AccountKind, ParseError, ParseOptions
from app.connectors.valiant_camt053 import ValiantCamt053

CONNECTOR = ValiantCamt053()

NS = 'xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.04"'


def _doc(entries: str, *, extra: str = "") -> bytes:
    return (
        f'<?xml version="1.0"?><Document {NS}><BkToCstmrStmt><Stmt>'
        f"<Acct><Ccy>CHF</Ccy></Acct>{extra}{entries}</Stmt></BkToCstmrStmt></Document>"
    ).encode()


def _entry(
    *, ref: str = "R1", booking: str = "<BookgDt><Dt>2026-05-02</Dt></BookgDt>", details: str = ""
) -> str:
    return (
        f'<Ntry><Amt Ccy="CHF">10.00</Amt><CdtDbtInd>DBIT</CdtDbtInd>{booking}'
        f"<AcctSvcrRef>{ref}</AcctSvcrRef><NtryDtls>{details}</NtryDtls></Ntry>"
    )


def test_balances_and_period(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("camt053/statement.xml"), options)
    assert stmt.account.kind is AccountKind.BANK
    assert stmt.account.iban == "CH9300762011623852957"
    assert stmt.account.currency == "CHF"
    assert stmt.statement_id == "SYNTH-STMT-7"
    assert stmt.sequence_no == 7
    assert stmt.period_start == date(2026, 3, 1)
    assert stmt.period_end == date(2026, 3, 31)
    assert stmt.opening_balance == Decimal("500.00")
    assert stmt.closing_balance == Decimal("1281.65")
    assert sum(line.amount for line in stmt.lines) == stmt.closing_balance - stmt.opening_balance


def test_balance_sign_and_prcd_fallback(fixture_bytes, options):
    first, second = CONNECTOR.parse(fixture_bytes("camt053/two_statements.xml"), options)
    assert first.opening_balance == Decimal("-100.00")  # PRCD used when OPBD is absent, DBIT is negative
    assert first.closing_balance == Decimal("-80.00")
    assert first.period_start == date(2026, 4, 1)  # from the balance dates when FrToDt is absent
    assert first.period_end == date(2026, 4, 30)
    assert second.opening_balance is None


def test_multiple_statements_in_file(fixture_bytes, options):
    first, second = CONNECTOR.parse(fixture_bytes("camt053/two_statements.xml"), options)
    assert (first.statement_id, second.statement_id) == ("SYNTH-A", "SYNTH-B")
    assert (first.account.currency, second.account.currency) == ("CHF", "EUR")
    assert second.account.iban == "DE89370400440532013000"
    assert [line.currency for line in second.lines] == ["EUR"]
    assert second.lines[0].date == date(2026, 4, 12)  # booking date given as DtTm


def test_txdtls_get_distinct_refs(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("camt053/statement.xml"), options)
    batch = [line for line in stmt.lines if line.date == date(2026, 3, 20)]
    assert [line.external_ref for line in batch] == ["SYNTH-BATCH-1:0", "SYNTH-BATCH-1:1"]
    assert [line.amount for line in batch] == [Decimal("-100.00"), Decimal("-50.00")]
    assert [line.counterparty_name for line in batch] == ["Example Landlord AG", "Example Insurance AG"]
    assert batch[0].counterparty_iban == "DE89370400440532013000"
    refs = [line.external_ref for line in stmt.lines if line.external_ref]
    assert len(refs) == len(set(refs))


def test_shared_detail_ref_is_not_an_identity(options):
    detail = "<TxDtls><Refs><AcctSvcrRef>R1</AcctSvcrRef></Refs><Amt>{}</Amt></TxDtls>"
    data = _doc(_entry(details=detail.format("4.00") + detail.format("6.00")))
    (stmt,) = CONNECTOR.parse(data, options)
    assert [line.external_ref for line in stmt.lines] == ["R1:0", "R1:1"]


def test_details_without_amounts_stay_one_line(options):
    data = _doc(_entry(details="<TxDtls/><TxDtls/>"))
    (stmt,) = CONNECTOR.parse(data, options)
    assert len(stmt.lines) == 1
    assert stmt.lines[0].amount == Decimal("-10.00")
    assert any("several details" in w for w in stmt.warnings)


def test_notprovided_ref_is_none(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("camt053/statement.xml"), options)
    twint = next(line for line in stmt.lines if line.date == date(2026, 3, 22))
    assert twint.external_ref is None
    assert twint.merchant_raw == "Example Kiosk Bern"


def test_entity_bomb_rejected(options):
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
        b'<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">]>'
        b"<Document><BkToCstmrStmt><Stmt><AddtlStmtInf>&lol3;</AddtlStmtInf></Stmt></BkToCstmrStmt></Document>"
    )
    with pytest.raises(ParseError) as err:
        CONNECTOR.parse(bomb, options)
    assert "lol" not in str(err.value)


def test_external_entity_rejected(options):
    xxe = (
        b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><Document>&x;</Document>'
    )
    with pytest.raises(ParseError):
        CONNECTOR.parse(xxe, options)


def test_missing_booking_date_is_parse_error(options):
    with pytest.raises(ParseError) as err:
        CONNECTOR.parse(_doc(_entry(booking="")), options)
    assert err.value.line_no == 1


def test_unreadable_booking_date_is_parse_error(options):
    with pytest.raises(ParseError):
        CONNECTOR.parse(_doc(_entry(booking="<BookgDt><Dt>soon</Dt></BookgDt>")), options)


def test_missing_indicator_is_parse_error(options):
    entry = '<Ntry><Amt Ccy="CHF">10.00</Amt><BookgDt><Dt>2026-05-02</Dt></BookgDt></Ntry>'
    with pytest.raises(ParseError):
        CONNECTOR.parse(_doc(entry), options)


def test_amounts_are_decimal(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("camt053/statement.xml"), options)
    assert all(isinstance(line.amount, Decimal) for line in stmt.lines)
    assert stmt.lines[0].amount == Decimal("1000.05")
    assert stmt.lines[1].amount == Decimal("-25.90")


def test_line_fields_for_card_payment(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("camt053/statement.xml"), options)
    card = stmt.lines[1]
    assert card.merchant_raw == "Example Grocer Zuerich"
    assert card.card_last4 == "5678"
    assert card.bank_tx_code == "PMNT/CCRD/POSD"
    assert (card.date, card.booking_date, card.value_date) == (
        date(2026, 3, 15),
        date(2026, 3, 15),
        date(2026, 3, 16),
    )
    assert card.original_amount == Decimal("-24.00")
    assert card.original_currency == "EUR"
    salary = stmt.lines[0]
    assert salary.counterparty_name == "Example Employer AG"
    assert salary.bank_tx_code == "PMNT/RCDT/SALA"


def test_no_statement_is_parse_error(options):
    with pytest.raises(ParseError):
        CONNECTOR.parse(b"<Document><BkToCstmrStmt/></Document>", options)


def test_not_xml_is_parse_error(options):
    with pytest.raises(ParseError) as err:
        CONNECTOR.parse(b"Datum;Buchungstext", options)
    assert "Datum" not in str(err.value)


def test_size_cap(options):
    with pytest.raises(ParseError):
        CONNECTOR.parse(b"<a/>" * 20, ParseOptions(max_bytes=10))


def test_entry_cap(options):
    entries = "".join(_entry(ref=f"R{i}") for i in range(5))
    with pytest.raises(ParseError):
        CONNECTOR.parse(_doc(entries), ParseOptions(currency="CHF", max_rows=3))


def test_sniff():
    head = b'<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.04"><BkToCstmrStmt>'
    assert CONNECTOR.sniff("any.bin", head) == 1.0
    assert CONNECTOR.sniff("a.xml", b"<other/>") < 0.5
    assert CONNECTOR.sniff("a.csv", b"Datum;Betrag") == 0.0


def _detail(amount: str, ref_block: str = "", n: int = 0) -> str:
    return f"<TxDtls><Refs><AcctSvcrRef>D{n}</AcctSvcrRef></Refs><Amt>{amount}</Amt>{ref_block}</TxDtls>"


def _strd(kind: str, value: str, tag: str = "Prtry") -> str:
    return (
        f"<RmtInf><Strd><CdtrRefInf><Tp><CdOrPrtry><{tag}>{kind}</{tag}></CdOrPrtry></Tp>"
        f"<Ref>{value}</Ref></CdtrRefInf></Strd></RmtInf>"
    )


def test_creditor_reference_of_one_detail_among_five(options):
    qrr = "00 00000 00011 07568 11098 94787"
    details = "".join(_detail("2.00", _strd("QRR", qrr) if n == 3 else "", n) for n in range(5))
    (stmt,) = CONNECTOR.parse(_doc(_entry(details=details)), options)
    assert [line.creditor_ref for line in stmt.lines] == [
        None,
        None,
        None,
        "000000000011075681109894787",
        None,
    ]


def test_iso_creditor_reference_is_kept_without_its_spaces(options):
    scor = _strd("SCOR", "RF18 5390 0754 7034", tag="Cd")
    data = _doc(_entry(details=f"<TxDtls>{scor}</TxDtls>"))
    (stmt,) = CONNECTOR.parse(data, options)
    assert stmt.lines[0].creditor_ref == "RF18539007547034"


def test_no_structured_reference_means_none(options):
    data = _doc(_entry(details="<TxDtls><RmtInf><Ustrd>plain text</Ustrd></RmtInf></TxDtls>"))
    (stmt,) = CONNECTOR.parse(data, options)
    assert stmt.lines[0].creditor_ref is None
