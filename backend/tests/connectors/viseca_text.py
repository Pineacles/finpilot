"""Builds the page texts of synthetic Viseca card bills (tests only).

Everything is invented: merchants, amounts, card digits, names, the account number and the payee
IBAN. The layout mirrors what pdfplumber returns for a real bill: one line per table row, the
previous total with only a Valuta, payments with a trailing minus, foreign purchases with a rate
line, merchant category lines, subtotal and carry lines at page breaks and the payment slip.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

D = Decimal
CARD = "1234 56XX XXXX 7777"
CARD_LAST4 = "7777"
ACCOUNT = "1000 2000 3000 4000"
PAYEE_IBAN = "CH56 0483 5012 3456 7800 9"
QR_REF = "00 00000 00011 07568 11098 94787"


def chf(amount: Decimal, minus: bool = False) -> str:
    whole, cents = f"{abs(amount):.2f}".split(".")
    groups: list[str] = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    return "'".join(groups) + "." + cents + ("-" if minus else "")


@dataclass
class Purchase:
    day: str  # dd.mm.yy
    booked: str
    details: str  # "Example Grocer, Zurich CH"
    amount: Decimal  # CHF, positive owed; negative is a refund
    category: str | None = None
    foreign: tuple[str, str, str, str] | None = None  # (ccy, printed original, rate, rate date)


@dataclass
class Bill:
    bill_date: str = "14.05.2026"
    previous_date: str = "14.04.26"
    previous_total: Decimal = Decimal("100.00")
    payments: list[tuple[str, str, Decimal]] = field(
        default_factory=lambda: [("06.05.26", "06.05.26", Decimal("100.00"))]
    )
    fees: list[tuple[str, Decimal]] = field(default_factory=lambda: [("Rechnungsgebühr", Decimal("2.00"))])
    interest: tuple[int, Decimal] | None = None
    purchases: list[Purchase] = field(default_factory=list)
    due: str | None = "03.06.2026"
    limit: str = "CHF 1'500"
    page_break_after: int | None = None  # insert subtotal and carry lines after this many purchases
    # overrides to build a broken bill
    wrong_total: Decimal | None = None
    wrong_card_total: Decimal | None = None
    omit_total: bool = False

    def card_total(self) -> Decimal:
        return sum((p.amount for p in self.purchases), D("0.00"))

    def total(self) -> Decimal:
        paid = sum((p[2] for p in self.payments), D("0.00"))
        fee_sum = sum((f[1] for f in self.fees), D("0.00"))
        interest = self.interest[1] if self.interest else D("0.00")
        return self.previous_total - paid + fee_sum + interest + self.card_total()


def _short(day: str) -> str:
    return day[:6] + day[-2:]


def lines(bill: Bill) -> list[str]:
    total = bill.total()
    d = bill.bill_date
    short = _short(d)
    out = [
        "Example Bank AG",
        "Postfach",
        "8010 Zürich",
        "P.P. example.test",
        "Herr",
        "Max Example",
        "Examplestrasse 1",
        "8000 Zürich",
        f"Abrechnung vom {d}",
        f"Globallimite {bill.limit}",
        f"Zahlbar bis {bill.due}" if bill.due else "Zahlungstermin Fällig bei Erhalt der Rechnung",
        f"Kartenkontonummer {ACCOUNT}",
        "Kontoinhaber Max Example",
        f"Fälliger Betrag {chf(total)}",
        f"Fälliger Mindestzahlungsbetrag {chf(total)}",
        "Datum Valuta Details Währung Betrag Betrag in CHF",
        f"{bill.previous_date} Totalbetrag letzte Abrechnung {chf(bill.previous_total)}",
    ]
    for day, valuta, amount in bill.payments:
        out.append(f"{day} {valuta} Ihre Zahlung - Danke {chf(amount, minus=True)}")
    if bill.interest:
        days, amount = bill.interest
        out += [f"{short} {short} Verzugszins für {days} Tage {chf(amount)}", "Jahreszins 10.40%"]
    for name, amount in bill.fees:
        out.append(f"{short} {short} {name} {chf(amount)}")
    out += [f"{CARD} Cumulus Kreditkarte, Max Example", "Kartenlimite CHF 1'500"]
    running = D("0.00")
    for index, p in enumerate(bill.purchases, start=1):
        if p.foreign:
            ccy, original, rate, rate_day = p.foreign
            out.append(f"{p.day} {p.booked} {p.details} {ccy} {original} {chf(p.amount, p.amount < 0)}")
        else:
            out.append(f"{p.day} {p.booked} {p.details} {chf(p.amount, p.amount < 0)}")
        if p.category:
            out.append(p.category)
        if p.foreign:
            out.append(f"Umrechnungskurs {rate} vom {rate_day} CHF {chf(p.amount, p.amount < 0)}")
        running += p.amount
        if bill.page_break_after == index and index < len(bill.purchases):
            out += [
                f"Zwischensumme Karte {chf(running)}",
                f"Zwischensumme Total {chf(running + 2)}",
                "Example Bank AG",
                "Postfach",
                "8010 Zürich",
                f"Übertrag Total {chf(running + 2)}",
                f"{CARD} Cumulus Kreditkarte, Max Example",
                "Kartenlimite CHF 1'500",
                f"Übertrag Karte {chf(running)}",
            ]
    card_total = bill.wrong_card_total if bill.wrong_card_total is not None else bill.card_total()
    out.append(f"Total Karte Cumulus Kreditkarte {CARD} {chf(card_total)}")
    if not bill.omit_total:
        shown = bill.wrong_total if bill.wrong_total is not None else total
        out.append(f"Total Rechnungsbetrag zu unseren Gunsten {chf(shown)}")
    out += [
        f"Fälliger Betrag {chf(total)}",
        "Seite 1/2 Einzug der Forderung durch",
        "Viseca Payment Services SA,",
    ]
    out += [
        "Empfangsschein Zahlteil Konto / Zahlbar an",
        PAYEE_IBAN,
        "Viseca Payment Services SA",
        f"Referenz {QR_REF}",
        QR_REF,
        "Zahlbar durch",
    ]
    return out


def pages(bill: Bill) -> list[str]:
    """Two page texts: the bill and the slip, as the connector receives them."""
    everything = lines(bill)
    cut = next(i for i, line in enumerate(everything) if line.startswith("Seite 1/2")) + 2
    return ["\n".join(everything[:cut]), "\n".join(everything[cut:])]


def bill_a() -> Bill:
    """Previous total paid in full on a date that differs from its Valuta, CHF and foreign purchases,
    a refund, two pages (subtotal and carry lines), a 5 Rappen rounded foreign amount."""
    return Bill(
        previous_total=D("100.00"),
        payments=[("06.05.26", "15.04.26", D("100.00"))],
        purchases=[
            Purchase(
                "16.04.26", "17.04.26", "Example Grocer, Zurich CH", D("20.95"), "Supermärkte, Lebensmittel"
            ),
            Purchase(
                "17.04.26",
                "20.04.26",
                "EXAMPLE*NOODLES, SEOUL KR",
                D("23.20"),
                None,
                ("KRW", "38'700.00", "0.000599322", "17.04.26"),
            ),
            Purchase(
                "20.04.26",
                "22.04.26",
                "Example Mart 5548, ANSAN-SI KR",
                D("95.30"),
                "Discounter",
                ("KRW", "159'300", "0.000598203", "20.04.26"),
            ),
            Purchase("22.04.26", "23.04.26", "Example Shop, Bern CH", D("-12.50"), "Bekleidung"),
            Purchase(
                "30.04.26",
                "04.05.26",
                "EXAMPLE AI, WWW.EXAMPLE.TEST US",
                D("24.40"),
                "Computersoftware",
                ("USD", "30.00", "0.8140732", "30.04.26"),
            ),
            Purchase("10.05.26", "11.05.26", "Example Charge A.G., Gossau SG CH", D("11.05")),
        ],
        page_break_after=3,
    )


def bill_overdue() -> Bill:
    """Nothing paid: interest, a reminder fee and the bill fee, plus a few purchases."""
    return Bill(
        bill_date="14.01.2026",
        previous_date="12.12.25",
        previous_total=D("669.75"),
        payments=[],
        interest=(33, D("6.20")),
        fees=[("Bearbeitungsgebühr", D("30.00")), ("Rechnungsgebühr", D("2.00"))],
        due=None,
        purchases=[
            Purchase("15.12.25", "16.12.25", "EXAMPLE *PAYPAL, 4029350000 US", D("14.00"), "Digitalprodukte"),
            Purchase("06.01.26", "07.01.26", "Example Grocer, Kappel SO CH", D("8.50"), "Supermärkte"),
        ],
    )


def bill_c() -> Bill:
    """Interest and one EUR purchase, paid in full."""
    return Bill(
        bill_date="13.05.2026",
        previous_date="14.04.26",
        previous_total=D("1109.80"),
        payments=[("08.05.26", "08.05.26", D("1109.80"))],
        interest=(23, D("7.25")),
        purchases=[
            Purchase(
                "23.04.26",
                "24.04.26",
                "example shop, Luxembourg LU",
                D("95.80"),
                "Discounter",
                ("EUR", "101.40", "0.9449376", "23.04.26"),
            ),
            Purchase("03.05.26", "04.05.26", "Example Charge A.G., Gossau SG CH", D("11.90")),
        ],
    )
