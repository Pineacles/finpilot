"""Swiss QR-bill payload: parsing and every checksum. Invented creditors, IBANs built to pass the checks."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services import qr_bill


# A valid QR-IBAN (institution 30000) and normal IBAN, built with the mod 97 rule.
def _iban(country: str, bban: str) -> str:
    rearranged = bban + country + "00"
    digits = "".join(str(int(c, 36)) for c in rearranged)
    check = 98 - int(digits) % 97
    return f"{country}{check:02d}{bban}"


QR_IBAN = _iban("CH", "30000" + "0" * 12)
IBAN = _iban("CH", "00762" + "1" * 12)
LI_IBAN = _iban("LI", "08800" + "2" * 12)


def qrr(first26: str) -> str:
    return first26 + str(qr_bill.qrr_check_digit(first26))


def scor(body: str) -> str:
    digits = "".join(str(int(c, 36)) for c in body + "RF00")
    return f"RF{98 - int(digits) % 97:02d}{body}"


QRR = qrr("21000000000313947143000901")
SCOR = scor("ABC123")


def payload(**over) -> str:
    f = {
        "iban": QR_IBAN,
        "ct": "S",
        "name": "Muster Garten AG",
        "street": "Hauptstrasse",
        "bldg": "12",
        "zip": "3000",
        "town": "Bern",
        "country": "CH",
        "amount": "1949.75",
        "ccy": "CHF",
        "dt": "S",
        "dname": "Beispiel Kunde",
        "dstreet": "Nebenweg",
        "dbldg": "3",
        "dzip": "8000",
        "dtown": "Zuerich",
        "dcountry": "CH",
        "rtype": "QRR",
        "ref": QRR,
        "msg": "Order 4711",
        "bill": "",
    }
    f.update(over)
    lines = [
        "SPC",
        "0200",
        "1",
        f["iban"],
        f["ct"],
        f["name"],
        f["street"],
        f["bldg"],
        f["zip"],
        f["town"],
        f["country"],
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        f["amount"],
        f["ccy"],
        f["dt"],
        f["dname"],
        f["dstreet"],
        f["dbldg"],
        f["dzip"],
        f["dtown"],
        f["dcountry"],
        f["rtype"],
        f["ref"],
        f["msg"],
        "EPD",
        f["bill"],
    ]
    return "\r\n".join(lines)


def codes(text: str) -> set[str]:
    return {i.code for i in qr_bill.parse(text).issues if i.severity == "error"}


def test_a_valid_bill_has_no_errors_and_exposes_its_fields() -> None:
    bill = qr_bill.parse(payload())
    assert bill.valid and bill.issues == []
    assert (bill.iban, bill.qr_iban, bill.currency, bill.amount) == (QR_IBAN, True, "CHF", Decimal("1949.75"))
    assert bill.creditor.name == "Muster Garten AG" and bill.creditor.town == "Bern"
    assert (bill.reference_type, bill.reference, bill.message) == ("QRR", QRR, "Order 4711")
    assert bill.debtor.name == "Beispiel Kunde"


def test_line_ends_can_be_lf_or_crlf_and_the_hash_ignores_them() -> None:
    a = payload()
    b = a.replace("\r\n", "\n")
    assert qr_bill.parse(b).valid
    assert qr_bill.payload_hash(a) == qr_bill.payload_hash(b + "\n")


def test_normal_iban_with_creditor_reference_and_with_none() -> None:
    assert qr_bill.parse(payload(iban=IBAN, rtype="SCOR", ref=SCOR)).valid
    assert qr_bill.parse(payload(iban=IBAN, rtype="NON", ref="")).valid
    assert qr_bill.parse(payload(iban=LI_IBAN, rtype="NON", ref="")).valid


def test_iban_checks() -> None:
    assert qr_bill.iban_valid(IBAN) and qr_bill.iban_valid(QR_IBAN)
    wrong = IBAN[:-1] + ("0" if IBAN[-1] != "0" else "1")
    assert "iban_checksum" in codes(payload(iban=wrong, rtype="NON", ref=""))
    assert "iban_format" in codes(payload(iban="DE89370400440532013000", rtype="NON", ref=""))
    assert "iban_format" in codes(payload(iban="CH12"))


def test_qr_iban_detection_and_pairing_rules() -> None:
    assert qr_bill.qr_iban(QR_IBAN) and not qr_bill.qr_iban(IBAN)
    assert "qrr_needs_qr_iban" in codes(payload(iban=IBAN))  # QRR with a normal IBAN
    assert "qr_iban_needs_qrr" in codes(payload(rtype="SCOR", ref=SCOR))
    assert "qr_iban_needs_qrr" in codes(payload(rtype="NON", ref=""))


def test_qr_reference_checksum() -> None:
    assert qr_bill.qrr_valid(QRR)
    bad = QRR[:-1] + str((int(QRR[-1]) + 1) % 10)
    assert not qr_bill.qrr_valid(bad)
    assert "qrr_checksum" in codes(payload(ref=bad))
    assert "qrr_format" in codes(payload(ref="12345"))
    # spaces in the printed form are tolerated
    spaced = " ".join([QRR[:2], QRR[2:7], QRR[7:12], QRR[12:17], QRR[17:22], QRR[22:]])
    assert qr_bill.parse(payload(ref=spaced)).valid


def test_creditor_reference_checksum() -> None:
    assert (
        qr_bill.scor_valid(SCOR)
        and not qr_bill.scor_valid("RF00ABC123")
        and not qr_bill.scor_valid("XX12ABC")
    )
    assert "scor_checksum" in codes(payload(iban=IBAN, rtype="SCOR", ref="RF99ABC123"))


def test_non_with_a_reference_is_refused() -> None:
    assert "non_with_reference" in codes(payload(iban=IBAN, rtype="NON", ref="123"))
    assert "reference_type" in codes(payload(iban=IBAN, rtype="XXX", ref=""))


def test_amount_rules() -> None:
    assert qr_bill.parse(payload(amount="")).amount is None and qr_bill.parse(payload(amount="")).valid
    for bad in ("12", "12.5", "12,50", "-3.00", "1234567890.00", "abc"):
        assert "format" in codes(payload(amount=bad)), bad
    zero = qr_bill.parse(payload(amount="0.00"))
    assert zero.valid and [i.code for i in zero.issues] == ["zero"]


def test_currency_and_header() -> None:
    assert "currency" in codes(payload(ccy="USD"))
    assert codes("hello world") == {"not_a_qr_bill"}
    assert "version" in codes(payload().replace("0200", "0100", 1))
    assert "coding" in codes(payload().replace("\r\n1\r\n", "\r\n2\r\n", 1))
    assert "trailer" in codes(payload().replace("EPD", "XXX"))


def test_creditor_address_rules() -> None:
    assert "name" in codes(payload(name=""))
    assert "country" in codes(payload(country="ch"))
    assert "town" in codes(payload(town=""))
    assert "address_type" in codes(payload(ct="X"))
    combined = qr_bill.parse(payload(ct="K", street="Hauptstrasse 12", bldg="3000 Bern", zip="", town=""))
    assert combined.valid and [i.code for i in combined.issues] == ["combined_address"]
    assert "combined" in codes(payload(ct="K", street="Hauptstrasse 12", bldg="3000 Bern"))


def test_reserved_ultimate_creditor_and_missing_creditor() -> None:
    lines = payload().split("\r\n")
    lines[11] = "S"
    assert "reserved" in codes("\r\n".join(lines))
    blank = payload(ct="", name="", street="", bldg="", zip="", town="", country="")
    assert "missing" in codes(blank)


def test_debtor_is_optional() -> None:
    bill = qr_bill.parse(payload(dt="", dname="", dstreet="", dbldg="", dzip="", dtown="", dcountry=""))
    assert bill.valid and bill.debtor.empty


def test_limits_and_hostile_input() -> None:
    assert "length" in codes(payload(msg="x" * 141))
    assert "too_long" in codes("SPC\n" + "A" * 2000)
    assert "characters" in codes("SPC\n0200\n1\x00")
    assert "too_short" in codes("SPC\n0200\n1\nCH00")
    assert qr_bill.parse("").valid is False


@pytest.mark.parametrize("text", ["SPC", "SPC\n0200", "\n\n", "SPC\r\n\r\n\r\n"])
def test_truncated_payloads_never_raise(text: str) -> None:
    assert not qr_bill.parse(text).valid


def test_the_published_example_reference_is_valid() -> None:
    # SIX example reference: 21 00000 00003 13947 14300 09017
    assert qr_bill.qrr_valid("210000000003139471430009017")
    assert not qr_bill.qrr_valid("210000000003139471430009018")
