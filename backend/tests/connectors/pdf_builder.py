"""Writes tiny text-only PDFs for the PostFinance fixtures (synthetic content, no real data).

Regenerate the committed fixtures with `python -m tests.connectors.pdf_builder` from backend/.
"""

from __future__ import annotations

from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "postfinance"
LINES_PER_PAGE = 45

BANK_LINES = [
    "Kontoauszug",
    "PostFinance AG",
    "IBAN CH93 0076 2011 6238 5295 7",
    "Datum Avisierungstext Gutschrift in CHF Lastschrift in CHF Valuta Saldo in CHF",
    "01.03.26 Kontostand 1'000.00",
    "05.03.26 GUTSCHRIFT AUFTRAGGEBER: Example Employer AG 5'000.00 05.03.26",
    "10.03.26 KAUF/DIENSTLEISTUNG VOM 08.03.26 KARTEN NR. XXXX1234 Example Grocer Zurich (CH) 89.50 11.03.26",
    "TWINT GELD EMPFANGEN VON TELEFON-NR. +41790000000 Example Friend",
    "20.00 12.03.26",
    "Seite 1 von 1",
    "31.03.26 Kontostand 5'930.50",
]

CARD_LINES = [
    "Kreditkartenrechnung Mastercard",
    "1'035.05 0.00 64.98 1'100.05 301.00 1.65",
    "Buchung Einkauf Detail Betrag CHF",
    "12.03.26 10.03.26 Example Hotel Paris EUR 45.00 50.00",
    "15.03.26 Example Shop Zurich 20.00",
    "20.03.26 Example Refund Shop -12.50",
    "Total Belastungen 70.00",
]


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf(lines: list[str]) -> bytes:
    """A PDF with one Helvetica line per text row, `LINES_PER_PAGE` rows per page."""
    pages = [lines[i : i + LINES_PER_PAGE] for i in range(0, len(lines), LINES_PER_PAGE)] or [[]]
    objects: list[bytes] = []  # object n is objects[n - 1]
    page_ids = [4 + 2 * i for i in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    for page_no, page_lines in enumerate(pages):
        content_id = page_ids[page_no] + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {content_id} 0 R "
            f"/Resources << /Font << /F1 3 0 R >> >> >>".encode()
        )
        ops = ["BT", "/F1 6 Tf"]
        for row, line in enumerate(page_lines):
            ops.append(f"1 0 0 1 30 {800 - row * 12} Tm ({_escape(line)}) Tj")
        ops.append("ET")
        stream = "\n".join(ops).encode("cp1252")
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


if __name__ == "__main__":
    (FIXTURES / "statement.pdf").write_bytes(build_pdf(BANK_LINES))
    (FIXTURES / "card_bill.pdf").write_bytes(build_pdf(CARD_LINES))
