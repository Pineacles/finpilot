"""The Viseca card bill connector: every figure is checked against the bill's own totals, and a bill that
does not reconcile to the cent is refused. Synthetic texts only (`viseca_text`)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.connectors import registry
from app.connectors.base import AccountKind, ParseError, ParseOptions, TxnKind
from app.connectors.pdf_sandbox import extract_pages
from app.connectors.postfinance_pdf import PostfinancePdf
from app.connectors.viseca_pdf import VisecaPdf, is_viseca_text, parse_pages
from app.core.config import settings
from tests.connectors import viseca_text as vt
from tests.connectors.pdf_builder import BANK_LINES, CARD_LINES, build_pdf

D = Decimal
OPTIONS = ParseOptions(currency="CHF")


def parse(bill: vt.Bill):
    return parse_pages(vt.pages(bill))


def test_bill_a_header_balances_and_account():
    stmt = parse(vt.bill_a())
    assert stmt.opening_balance == D("-100.00")
    assert stmt.closing_balance == D("-164.40")
    assert (stmt.period_start, stmt.period_end) == (date(2026, 4, 15), date(2026, 5, 14))
    assert stmt.account.kind is AccountKind.CARD
    assert stmt.account.institution == "Viseca"
    assert stmt.account.currency == "CHF"
    assert stmt.account.card_last4 == vt.CARD_LAST4
    assert stmt.account.name == "Cumulus Visa"
    assert stmt.account.settlement_iban == "CH5604835012345678009"
    assert stmt.account.settlement_reference == vt.QR_REF.replace(" ", "")
    assert stmt.statement_id == "4000-2026-05-14"
    assert stmt.meta["due_date"] == "2026-06-03"
    assert stmt.meta["limit"] == "1500.00"
    assert stmt.meta["minimum_due"] == "164.40"
    # the account number never appears whole in anything stored with the statement
    assert vt.ACCOUNT.replace(" ", "") not in repr(stmt.meta) + str(stmt.statement_id)


def test_lines_add_up_to_the_balances():
    stmt = parse(vt.bill_a())
    assert stmt.opening_balance + sum(line.amount for line in stmt.lines) == stmt.closing_balance


def test_bill_a_line_kinds_counts_and_signs():
    stmt = parse(vt.bill_a())
    kinds = [line.hint_kind for line in stmt.lines]
    assert kinds.count(TxnKind.SETTLEMENT) == 1
    assert len(stmt.lines) == 1 + 1 + 6  # payment, bill fee, six card lines
    payment = next(line for line in stmt.lines if line.hint_kind is TxnKind.SETTLEMENT)
    assert payment.amount == D("100.00")  # money into the card account
    assert payment.date == payment.booking_date == date(2026, 5, 6)  # Datum, not the odd Valuta
    fee = next(line for line in stmt.lines if line.merchant_raw == "Viseca fee")
    assert (fee.amount, fee.hint_kind, fee.date) == (D("-2.00"), None, date(2026, 5, 14))
    purchases = [line for line in stmt.lines if line.card_last4 == vt.CARD_LAST4]
    assert [line.amount for line in purchases] == [
        D("-20.95"), D("-23.20"), D("-95.30"), D("12.50"), D("-24.40"), D("-11.05"),
    ]  # fmt: skip


def test_purchase_dates_merchant_and_category():
    stmt = parse(vt.bill_a())
    grocer = next(line for line in stmt.lines if line.merchant_raw == "Example Grocer")
    assert (grocer.date, grocer.booking_date) == (date(2026, 4, 16), date(2026, 4, 17))
    assert "Supermärkte, Lebensmittel" in grocer.description
    assert grocer.description.startswith("Example Grocer, Zurich CH")
    assert grocer.original_amount is None and grocer.fx_rate is None


def test_foreign_purchase_keeps_original_amount_currency_and_rate():
    stmt = parse(vt.bill_a())
    krw = next(line for line in stmt.lines if line.merchant_raw == "EXAMPLE*NOODLES")
    assert krw.amount == D("-23.20")  # 5 Rappen rounding of the issuer is kept as printed
    assert (krw.original_amount, krw.original_currency) == (D("-38700.00"), "KRW")
    assert krw.fx_rate == D("0.000599322")
    whole = next(line for line in stmt.lines if line.merchant_raw == "Example Mart 5548")
    assert (whole.original_amount, whole.original_currency) == (D("-159300"), "KRW")
    usd = next(line for line in stmt.lines if line.original_currency == "USD")
    assert (usd.original_amount, usd.amount) == (D("-30.00"), D("-24.40"))


def test_refund_is_money_in_and_carries_its_card():
    stmt = parse(vt.bill_a())
    refund = next(line for line in stmt.lines if line.merchant_raw == "Example Shop")
    assert refund.amount == D("12.50")
    assert refund.hint_kind is None


def test_subtotal_and_carry_lines_are_ignored_and_not_double_counted():
    bill = vt.bill_a()
    assert bill.page_break_after is not None
    stmt = parse(bill)
    assert len(stmt.lines) == 8
    assert not any(
        "Zwischensumme" in line.description or "Übertrag" in line.description for line in stmt.lines
    )


def test_overdue_bill_has_interest_and_reminder_fee_as_fee_lines_and_no_payment():
    stmt = parse(vt.bill_overdue())
    assert stmt.opening_balance == D("-669.75")
    assert stmt.closing_balance == D("-669.75") - D("6.20") - D("30.00") - D("2.00") - D("14.00") - D("8.50")
    assert stmt.closing_balance == D("-730.45")
    by_merchant = {line.merchant_raw: line for line in stmt.lines if line.merchant_raw.startswith("Viseca")}
    assert by_merchant["Viseca interest"].amount == D("-6.20")
    assert not any(line.hint_kind is TxnKind.SETTLEMENT for line in stmt.lines)
    fees = [line for line in stmt.lines if line.merchant_raw == "Viseca fee"]
    assert sorted(line.amount for line in fees) == [D("-30.00"), D("-2.00")]
    assert stmt.meta["due_date"] == "on_receipt"
    assert (stmt.period_start, stmt.period_end) == (date(2025, 12, 13), date(2026, 1, 14))


def test_bill_c_with_eur_purchase_and_interest():
    stmt = parse(vt.bill_c())
    eur = next(line for line in stmt.lines if line.original_currency == "EUR")
    assert (eur.original_amount, eur.amount, eur.fx_rate) == (D("-101.40"), D("-95.80"), D("0.9449376"))
    assert stmt.closing_balance == D("-1109.80") + D("1109.80") - D("7.25") - D("2.00") - D("95.80") - D(
        "11.90"
    )
    assert stmt.closing_balance == -(D("7.25") + D("2.00") + D("95.80") + D("11.90"))


def test_bill_without_previous_line_starts_from_zero():
    lines = [
        line
        for line in vt.lines(
            vt.Bill(
                previous_total=D("0.00"),
                payments=[],
                purchases=[vt.Purchase("02.05.26", "03.05.26", "Example Grocer, Zurich CH", D("5.00"))],
            )
        )
        if "Totalbetrag letzte" not in line
    ]
    stmt = parse_pages(["\n".join(lines)])
    assert stmt.opening_balance == D("0.00")
    assert stmt.period_end == date(2026, 5, 14)


# --- refusing a bill that does not reconcile -----------------------------------------------


def test_refuses_a_bill_one_cent_off():
    bill = vt.bill_a()
    bill.wrong_total = bill.total() + D("0.01")
    with pytest.raises(ParseError, match="does not add up"):
        parse(bill)


def test_refuses_when_a_card_total_differs_from_its_lines():
    bill = vt.bill_a()
    bill.wrong_card_total = bill.card_total() - D("0.05")
    with pytest.raises(ParseError, match="card total"):
        parse(bill)


def test_refuses_a_bill_without_its_total():
    bill = vt.bill_a()
    bill.omit_total = True
    with pytest.raises(ParseError, match="total"):
        parse(bill)


def test_refuses_a_line_that_was_not_read():
    text = "\n".join(vt.lines(vt.bill_a())).replace(
        "22.04.26 23.04.26 Example Shop, Bern CH 12.50-", "22.04.26 Example Shop 12.50-"
    )
    with pytest.raises(ParseError):
        parse_pages([text])


def test_refuses_text_that_is_not_a_bill():
    with pytest.raises(ParseError, match="Viseca"):
        parse_pages(["Kontoauszug\nPostFinance AG"])


def test_a_foreign_line_whose_rate_row_names_another_chf_amount_is_refused():
    text = "\n".join(vt.lines(vt.bill_a())).replace(
        "Umrechnungskurs 0.000599322 vom 17.04.26 CHF 23.20",
        "Umrechnungskurs 0.000599322 vom 17.04.26 CHF 23.25",
    )
    with pytest.raises(ParseError, match="exchange"):
        parse_pages([text])


def test_credit_balance_bill_is_negative_owed():
    bill = vt.Bill(
        previous_total=D("10.00"), payments=[("06.05.26", "06.05.26", D("30.00"))], fees=[], purchases=[]
    )
    lines = vt.lines(bill)
    lines = [
        ln.replace("zu unseren Gunsten", "zu Ihren Gunsten") if ln.startswith("Total Rechnungsbetrag") else ln
        for ln in lines
    ]
    lines = [ln for ln in lines if not ln.startswith("Total Karte")]
    stmt = parse_pages(["\n".join(lines)])
    assert stmt.closing_balance == D("20.00")  # the card is in credit


def test_credit_balance_bill_with_short_total_line_is_negative_owed():
    # A bill paid twice shows only "Zu Ihren Gunsten <amount>" and no "Total Rechnungsbetrag" line.
    bill = vt.Bill(
        previous_total=D("10.00"), payments=[("06.05.26", "06.05.26", D("30.00"))], fees=[], purchases=[]
    )
    lines = []
    for ln in vt.lines(bill):
        if ln.startswith("Total Rechnungsbetrag"):
            lines.append("Zu Ihren Gunsten 20.00")
        elif ln.startswith("Fälliger Betrag") or ln.startswith("Total Karte"):
            continue
        else:
            lines.append(ln)
    stmt = parse_pages(["\n".join(lines)])
    assert stmt.closing_balance == D("20.00")


# --- recognising the PDF -----------------------------------------------------------------


def test_viseca_text_is_recognised_and_other_text_is_not():
    assert is_viseca_text("\n".join(vt.pages(vt.bill_a())))
    assert not is_viseca_text("\n".join(BANK_LINES))
    assert not is_viseca_text("\n".join(CARD_LINES))


def _pdf(bill: vt.Bill) -> bytes:
    return build_pdf(vt.lines(bill))


def _sniff(name, data, cfg):
    return registry.sniff_file(name, data, cfg, extract_pages(data, OPTIONS.max_pdf_pages))


def test_parse_of_a_real_pdf_file():
    (stmt,) = VisecaPdf().parse(_pdf(vt.bill_a()), OPTIONS)
    assert stmt.closing_balance == D("-164.40")
    assert len(stmt.lines) == 8


def test_sniff_routes_a_viseca_pdf_to_the_viseca_connector():
    found = _sniff("bill.pdf", _pdf(vt.bill_a()), settings)
    assert found is not None and found.code == "viseca_pdf"


def test_sniff_keeps_postfinance_pdfs_with_postfinance():
    for lines in (BANK_LINES, CARD_LINES):
        found = _sniff("statement.pdf", build_pdf(lines), settings)
        assert found is not None and found.code == "postfinance_pdf"


def test_postfinance_parser_refuses_a_viseca_bill_even_when_chosen_by_hand():
    with pytest.raises(ParseError, match="Viseca"):
        PostfinancePdf().parse(_pdf(vt.bill_a()), OPTIONS)


def test_a_disabled_viseca_connector_does_not_send_the_bill_to_postfinance():
    class Hidden:
        CONNECTORS_DISABLED = "viseca_pdf"

    assert _sniff("bill.pdf", _pdf(vt.bill_a()), Hidden()) is None


def test_a_long_bill_is_still_recognised_when_it_has_many_pages():
    bill = vt.bill_a()
    bill.purchases = [
        vt.Purchase("20.04.26", "21.04.26", f"Example Shop {n}, Bern CH", D("1.00")) for n in range(1, 121)
    ]
    data = _pdf(bill)
    assert data.count(b"/Type /Page ") >= 4
    found = _sniff("bill.pdf", data, settings)
    assert found is not None and found.code == "viseca_pdf"
    (stmt,) = found.parse(data, OPTIONS)
    assert len(stmt.lines) == 122


def test_sniff_file_never_extracts_by_itself(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("sniff_file must not read the PDF")

    monkeypatch.setattr("app.connectors.pdf_sandbox.extract_pages", boom)
    found = registry.sniff_file("bill.pdf", _pdf(vt.bill_a()), settings)  # head only
    assert found is not None and found.code == "postfinance_pdf"


async def test_pipeline_extracts_off_the_event_loop_with_the_page_limit_and_parses_the_same_pages(
    monkeypatch,
):
    import threading

    from app.ingest import pipeline

    seen = {}
    real = extract_pages

    def spy(data, max_pages):
        seen["thread"] = threading.current_thread()
        seen["max_pages"] = max_pages
        return real(data, max_pages)

    monkeypatch.setattr(pipeline, "extract_pages", spy)
    data = _pdf(vt.bill_a())
    connector, pages = await pipeline._select_connector("bill.pdf", data, None)
    assert connector.code == "viseca_pdf"
    assert seen["thread"] is not threading.main_thread()
    assert seen["max_pages"] == ParseOptions().max_pdf_pages
    assert pages is not None

    def boom(*_a, **_k):
        raise AssertionError("the parser must reuse the pages")

    monkeypatch.setattr("app.connectors.pdf_sandbox.extract_pages", boom)
    (stmt,) = connector.parse(data, ParseOptions(currency="CHF", pdf_pages=pages))
    assert stmt.closing_balance == D("-164.40")


async def test_a_pdf_over_the_page_limit_is_not_sniffed_by_its_text(monkeypatch):
    from app.ingest import pipeline

    data = _pdf(vt.bill_a())
    monkeypatch.setattr(pipeline, "ParseOptions", lambda **kw: ParseOptions(max_pdf_pages=1, **kw))
    connector, pages = await pipeline._select_connector("bill.pdf", data, None)
    assert pages is None and connector.code == "postfinance_pdf"  # head only; its parser then refuses
