"""Swiss QR-bill payload: parsing and validation, entirely local.

Follows the Swiss Payment Standards, "Implementation Guidelines QR-bill" (SIX), data structure of the
QR code (version 2.x of the payload, header `SPC` / `0200` / `1`):

     1 QRType `SPC`, 2 Version `0200`, 3 Coding `1`, 4 IBAN of the creditor (CH or LI, 21 characters),
   5-11 creditor: address type `S` or `K`, name, street or line 1, building or line 2, postal code, town, country,
  12-18 ultimate creditor (reserved: must be empty),
     19 amount (optional, 0.01 to 999999999.99, two decimals), 20 currency `CHF` or `EUR`,
  21-27 ultimate debtor (optional, same layout as the creditor),
     28 reference type `QRR` (QR reference, 27 digits with a mod 10 check digit), `SCOR` (creditor
        reference ISO 11649, `RF` plus check digits) or `NON`, 29 reference, 30 unstructured message,
     31 trailer `EPD`, 32 billing information, 33-34 alternative procedures (optional).

A QR-IBAN (institution id 30000 to 31999) goes with a QR reference; a normal IBAN goes with a creditor
reference or none. The payload is at most 997 characters. Nothing here talks to a network.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Literal

MAX_PAYLOAD_CHARS = 997
QR_CURRENCIES = ("CHF", "EUR")  # allow-chf-literal: the only currencies the QR-bill standard allows
_QRR_TABLE = (0, 9, 4, 6, 8, 2, 7, 1, 3, 5)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class Issue:
    field: str
    code: str
    message: str
    severity: Literal["error", "warning"] = "error"


@dataclass
class Party:
    address_type: str = ""
    name: str = ""
    line1: str = ""  # street, or address line 1 for a combined address
    line2: str = ""  # building number, or postal code and town for a combined address
    postal_code: str = ""
    town: str = ""
    country: str = ""

    @property
    def empty(self) -> bool:
        return not any(asdict(self).values())


@dataclass
class QrBillData:
    version: str = ""
    iban: str = ""
    qr_iban: bool = False
    creditor: Party = field(default_factory=Party)
    amount: Decimal | None = None
    currency: str = ""
    debtor: Party = field(default_factory=Party)
    reference_type: str = ""
    reference: str = ""
    message: str = ""
    billing_info: str = ""
    issues: list[Issue] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not any(i.severity == "error" for i in self.issues)


def normalize_payload(text: str) -> str:
    """LF line ends, no trailing blank lines, no surrounding space on the whole text."""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip("\n ")


def payload_hash(text: str) -> str:
    """The same bill pasted twice (or scanned from two copies) hashes the same."""
    return hashlib.sha256(normalize_payload(text).encode("utf-8")).hexdigest()


# --- Checksums ---------------------------------------------------------------------------------


def _mod97(text: str) -> int:
    digits = "".join(str(int(c, 36)) for c in text)
    return int(digits) % 97


def iban_valid(iban: str) -> bool:
    """Format and ISO 7064 mod 97-10 check of an IBAN (no spaces)."""
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        return False
    return _mod97(iban[4:] + iban[:4]) == 1


def qr_iban(iban: str) -> bool:
    """A QR-IBAN has an institution identification between 30000 and 31999."""
    return len(iban) == 21 and iban[4:9].isdigit() and 30000 <= int(iban[4:9]) <= 31999


def qrr_check_digit(first26: str) -> int:
    carry = 0
    for ch in first26:
        carry = _QRR_TABLE[(carry + int(ch)) % 10]
    return (10 - carry) % 10


def qrr_valid(reference: str) -> bool:
    """27 digits whose last digit is the recursive mod 10 check digit of the first 26."""
    return bool(re.fullmatch(r"\d{27}", reference)) and qrr_check_digit(reference[:26]) == int(reference[26])


def scor_valid(reference: str) -> bool:
    """ISO 11649 creditor reference: `RF`, two check digits, up to 21 letters or digits, mod 97 equals 1."""
    if not re.fullmatch(r"RF\d{2}[A-Z0-9]{1,21}", reference):
        return False
    return _mod97(reference[4:] + reference[:4]) == 1


# --- Parsing -----------------------------------------------------------------------------------


def _party(lines: list[str], start: int) -> Party:
    cells = [(lines[start + i] if start + i < len(lines) else "").strip() for i in range(7)]
    return Party(*cells)


def _check_party(p: Party, who: str, issues: list[Issue], *, required: bool) -> None:
    if p.empty:
        if required:
            issues.append(Issue(who, "missing", f"The {who} address is missing."))
        return
    if p.address_type not in ("S", "K"):
        issues.append(Issue(who, "address_type", f"The {who} address type must be S or K."))
    if not p.name:
        issues.append(Issue(who, "name", f"The {who} name is missing."))
    if len(p.name) > 70 or len(p.line1) > 70:
        issues.append(Issue(who, "length", f"The {who} name or street is longer than 70 characters."))
    if not re.fullmatch(r"[A-Za-z]{2}", p.country) or p.country != p.country.upper():
        issues.append(Issue(who, "country", f"The {who} country must be a two-letter code such as CH."))
    if p.address_type == "S":
        if not p.town:
            issues.append(Issue(who, "town", f"The {who} town is missing."))
        if len(p.line2) > 16 or len(p.postal_code) > 16:
            issues.append(
                Issue(who, "length", f"The {who} building number or postal code is longer than 16.")
            )
        if len(p.town) > 35:
            issues.append(Issue(who, "length", f"The {who} town is longer than 35 characters."))
    elif p.address_type == "K":
        if not p.line2:
            issues.append(Issue(who, "line2", f"The {who} address line 2 (postal code and town) is missing."))
        if p.postal_code or p.town:
            issues.append(
                Issue(who, "combined", f"A combined {who} address must leave postal code and town empty.")
            )
        issues.append(
            Issue(
                who,
                "combined_address",
                f"The {who} uses a combined address (type K), which is being phased out.",
                "warning",
            )
        )


def _amount(raw: str, issues: list[Issue]) -> Decimal | None:
    if raw == "":
        return None  # open amount: the payer enters it
    if not re.fullmatch(r"\d{1,9}\.\d{2}", raw):
        issues.append(
            Issue("amount", "format", "The amount must have two decimals and a dot, up to 999999999.99.")
        )
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:  # pragma: no cover - the pattern above rules it out
        return None
    if value == 0:
        issues.append(Issue("amount", "zero", "The amount is 0.00, so nothing is due.", "warning"))
    return value


def parse(text: str) -> QrBillData:
    """Parse and validate a QR-bill payload. Never raises: every problem is an `Issue`; `valid` is false
    when there is an error. A payload that is not a QR-bill at all has the single issue `not_a_qr_bill`."""
    data = QrBillData()
    issues = data.issues
    if len(text) > MAX_PAYLOAD_CHARS + 64:
        issues.append(
            Issue("payload", "too_long", f"A QR-bill payload has at most {MAX_PAYLOAD_CHARS} characters.")
        )
        return data
    payload = normalize_payload(text)
    if _CONTROL.search(payload):
        issues.append(Issue("payload", "characters", "The payload contains control characters."))
        return data
    lines = payload.split("\n")
    if lines[0].strip() != "SPC":
        issues.append(
            Issue("header", "not_a_qr_bill", "This is not a Swiss QR-bill (it does not start with SPC).")
        )
        return data
    if len(payload) > MAX_PAYLOAD_CHARS:
        issues.append(
            Issue("payload", "too_long", f"A QR-bill payload has at most {MAX_PAYLOAD_CHARS} characters.")
        )
    if len(lines) < 31:
        issues.append(
            Issue("payload", "too_short", "The payload is cut off: a QR-bill has at least 31 lines.")
        )
    lines = [ln.strip() for ln in lines] + [""] * 40

    data.version = lines[1]
    if not re.fullmatch(r"02\d\d", data.version):
        issues.append(Issue("version", "version", "Only QR-bill version 2.x (0200) is supported."))
    if lines[2] != "1":
        issues.append(Issue("coding", "coding", "The coding type must be 1 (UTF-8)."))

    iban = lines[3].replace(" ", "")
    data.iban = iban
    if not re.fullmatch(r"(CH|LI)\d{19}", iban):
        issues.append(
            Issue("iban", "iban_format", "The account must be a Swiss or Liechtenstein IBAN (21 characters).")
        )
    elif not iban_valid(iban):
        issues.append(Issue("iban", "iban_checksum", "The IBAN check digits are wrong."))
    data.qr_iban = qr_iban(iban)

    data.creditor = _party(lines, 4)
    _check_party(data.creditor, "creditor", issues, required=True)
    if not _party(lines, 11).empty:
        issues.append(
            Issue("ultimate_creditor", "reserved", "The ultimate creditor is reserved and must stay empty.")
        )

    data.amount = _amount(lines[18], issues)
    data.currency = lines[19]
    if data.currency not in QR_CURRENCIES:
        issues.append(Issue("currency", "currency", "The currency must be CHF or EUR."))

    data.debtor = _party(lines, 20)
    _check_party(data.debtor, "debtor", issues, required=False)

    data.reference_type = lines[27]
    data.reference = lines[28].replace(" ", "")
    if data.reference_type not in ("QRR", "SCOR", "NON"):
        issues.append(
            Issue("reference_type", "reference_type", "The reference type must be QRR, SCOR or NON.")
        )
    elif data.reference_type == "QRR":
        if not data.qr_iban:
            issues.append(Issue("reference", "qrr_needs_qr_iban", "A QR reference needs a QR-IBAN."))
        if not re.fullmatch(r"\d{27}", data.reference):
            issues.append(Issue("reference", "qrr_format", "A QR reference has exactly 27 digits."))
        elif not qrr_valid(data.reference):
            issues.append(Issue("reference", "qrr_checksum", "The QR reference check digit is wrong."))
    elif data.reference_type == "SCOR":
        if data.qr_iban:
            issues.append(
                Issue(
                    "reference",
                    "qr_iban_needs_qrr",
                    "A QR-IBAN needs a QR reference, not a creditor reference.",
                )
            )
        if not scor_valid(data.reference):
            issues.append(Issue("reference", "scor_checksum", "The creditor reference (RF...) is not valid."))
    else:
        if data.qr_iban:
            issues.append(Issue("reference", "qr_iban_needs_qrr", "A QR-IBAN needs a QR reference."))
        if data.reference:
            issues.append(
                Issue("reference", "non_with_reference", "Reference type NON must have no reference.")
            )

    data.message = lines[29]
    if lines[30] != "EPD":
        issues.append(Issue("trailer", "trailer", "The payload must end its fixed part with EPD."))
    data.billing_info = lines[31]
    if len(data.message) + len(data.billing_info) > 140:
        issues.append(
            Issue("message", "length", "Message and billing information together exceed 140 characters.")
        )
    if data.reference_type == "NON" and not data.message and not data.billing_info:
        pass  # nothing to match the payment by is allowed
    return data
