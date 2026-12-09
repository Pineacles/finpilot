"""QR-bills endpoints: parse, scan an image or PDF, save, update, ownership, limits, audit.

Invented creditors; IBANs and references are built to pass the checksums."""

from __future__ import annotations

import datetime as dt
import io
from decimal import Decimal

import numpy as np
import pytest
import zxingcpp
from PIL import Image
from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.qr_bills import QrBill
from app.services import qr_bills as service
from app.services import user_time
from tests.services.test_qr_bill import IBAN, QR_IBAN, QRR, SCOR, payload

URL = "/api/dashboard/qr-bills"


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return dt.date(2026, 12, 9)

    monkeypatch.setattr(service, "user_today", fake)
    monkeypatch.setattr(user_time, "user_today", fake)


def qr_png(text: str, scale: int = 6) -> bytes:
    barcode = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    image = Image.fromarray(np.array(zxingcpp.write_barcode_to_image(barcode, scale)))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def as_pdf(png: bytes) -> bytes:
    out = io.BytesIO()
    page = Image.new("L", (1240, 1754), 255)  # A4 at 150 dpi
    page.paste(Image.open(io.BytesIO(png)).convert("L"), (100, 1100))
    page.save(out, "PDF", resolution=150)
    return out.getvalue()


async def test_parse_reports_fields_and_issues(auth_client):
    ok = (await auth_client.post(f"{URL}/parse", json={"payload": payload()})).json()
    assert ok["valid"] and ok["issues"] == [] and ok["amount"] == 1949.75 and ok["currency"] == "CHF"
    assert ok["creditor"] == {"name": "Muster Garten AG", "address": "Hauptstrasse 12, 3000 Bern, CH"}
    assert ok["iban"] == QR_IBAN and ok["reference"] == QRR and ok["debtor"]["name"] == "Beispiel Kunde"
    bad = (await auth_client.post(f"{URL}/parse", json={"payload": payload(ref="123")})).json()
    assert bad["valid"] is False and bad["issues"][0]["code"] == "qrr_format"
    assert (await auth_client.post(f"{URL}/parse", json={"payload": "hello"})).json()["issues"][0][
        "code"
    ] == "not_a_qr_bill"
    assert (await auth_client.post(f"{URL}/parse", json={"payload": ""})).status_code == 422
    assert (await auth_client.post(f"{URL}/parse", json={"payload": "x" * 4001})).status_code == 422


async def test_scan_an_image_and_a_pdf(auth_client):
    png = qr_png(payload())
    for name, data, mime in (("bill.png", png, "image/png"), ("bill.pdf", as_pdf(png), "application/pdf")):
        r = await auth_client.post(f"{URL}/scan", files={"file": (name, data, mime)})
        assert r.status_code == 200, (name, r.text)
        bills = r.json()["bills"]
        assert len(bills) == 1 and bills[0]["valid"] and bills[0]["creditor"]["name"] == "Muster Garten AG"
        assert bills[0]["payload"].startswith("SPC\n")


async def test_scan_without_a_qr_bill_or_with_garbage(auth_client):
    plain = qr_png("https://example.test/not-a-bill")
    r = await auth_client.post(f"{URL}/scan", files={"file": ("x.png", plain, "image/png")})
    assert r.status_code == 422 and "No Swiss QR-bill" in r.json()["detail"]
    r = await auth_client.post(f"{URL}/scan", files={"file": ("x.png", b"not an image", "image/png")})
    assert r.status_code == 422
    r = await auth_client.post(f"{URL}/scan", files={"file": ("x.pdf", b"%PDF-1.4 junk", "application/pdf")})
    assert r.status_code == 422


async def test_scan_is_killed_when_it_takes_too_long(auth_client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setenv("QR_WORKER_TEST_HOOK", "hang")
    monkeypatch.setattr(settings, "PDF_PARSE_TIMEOUT_SECONDS", 2)
    r = await auth_client.post(f"{URL}/scan", files={"file": ("x.png", qr_png(payload()), "image/png")})
    assert r.status_code == 422 and "too long" in r.json()["detail"]


async def test_save_list_update_delete(auth_client, db):
    created = await auth_client.post(
        URL, json={"payload": payload(iban=IBAN, rtype="SCOR", ref=SCOR), "due_date": "2026-12-30"}
    )
    assert created.status_code == 201
    bill = created.json()
    assert (bill["status"], bill["due_date"], bill["amount"], bill["reference_type"]) == (
        "open",
        "2026-12-30",
        1949.75,
        "SCOR",
    )
    assert bill["creditor_address"] == "Hauptstrasse 12, 3000 Bern, CH" and bill["message"] == "Order 4711"

    assert [b["id"] for b in (await auth_client.get(URL)).json()] == [bill["id"]]
    again = await auth_client.post(
        f"{URL}/parse", json={"payload": payload(iban=IBAN, rtype="SCOR", ref=SCOR)}
    )
    assert again.json()["already_saved_as"] == bill["id"]

    paid = (await auth_client.patch(f"{URL}/{bill['id']}", json={"status": "paid"})).json()
    assert paid["status"] == "paid" and paid["paid_on"] == "2026-12-09"
    reopened = (
        await auth_client.patch(f"{URL}/{bill['id']}", json={"status": "open", "clear_due_date": True})
    ).json()
    assert reopened["paid_on"] is None and reopened["due_date"] is None

    assert (await auth_client.delete(f"{URL}/{bill['id']}")).status_code == 204
    assert (await auth_client.get(URL)).json() == []
    assert (await auth_client.delete(f"{URL}/{bill['id']}")).status_code == 404


async def test_invalid_and_duplicate_bills_are_refused(auth_client):
    bad = await auth_client.post(URL, json={"payload": payload(ref="123")})
    assert bad.status_code == 422 and bad.json()["detail"]["issues"][0]["code"] == "qrr_format"
    assert (await auth_client.get(URL)).json() == []
    first = await auth_client.post(URL, json={"payload": payload()})
    # the same bill with other line ends is the same bill
    dup = await auth_client.post(URL, json={"payload": payload().replace("\r\n", "\n")})
    assert dup.status_code == 409 and dup.json()["detail"]["id"] == first.json()["id"]


async def test_open_amount_bill_is_saved_without_an_amount(auth_client):
    r = await auth_client.post(URL, json={"payload": payload(amount="")})
    assert r.status_code == 201 and r.json()["amount"] is None


async def test_writes_are_audited_without_the_payload(auth_client, db):
    uid = auth_client.user.id
    bill = (await auth_client.post(URL, json={"payload": payload()})).json()
    await auth_client.patch(f"{URL}/{bill['id']}", json={"status": "paid"})
    await auth_client.post(f"{URL}/scan", files={"file": ("b.png", qr_png(payload()), "image/png")})
    await auth_client.delete(f"{URL}/{bill['id']}")
    rows = (
        (
            await db.execute(
                select(AuditLog).where(AuditLog.action.like("qr_bill.%")).order_by(AuditLog.created_at)
            )
        )
        .scalars()
        .all()
    )
    assert {r.action for r in rows} == {
        "qr_bill.created",
        "qr_bill.updated",
        "qr_bill.deleted",
        "qr_bill.scanned",
    }
    assert all(r.user_id == uid for r in rows)
    everything = "".join(str(r.after) + str(r.before) for r in rows)
    assert QR_IBAN not in everything and "Muster" not in everything


async def test_user_never_sees_or_changes_another_users_bills(auth_client, user, db):
    stranger = await user()
    theirs = QrBill(
        user_id=stranger.id,
        payload_hash="a" * 64,
        creditor_name="Secret Landlord AG",
        iban=IBAN,
        amount=Decimal("5000.00"),
        currency="CHF",
        reference_type="NON",
    )
    db.add(theirs)
    await db.flush()
    mine = (await auth_client.post(URL, json={"payload": payload()})).json()
    body = await auth_client.get(URL)
    assert "Secret Landlord" not in body.text and [b["id"] for b in body.json()] == [mine["id"]]
    assert (await auth_client.patch(f"{URL}/{theirs.id}", json={"status": "paid"})).status_code == 404
    assert (await auth_client.delete(f"{URL}/{theirs.id}")).status_code == 404
    await db.refresh(theirs)
    assert theirs.status == "open"
    # a payload another user saved is not "already saved" for me
    other = payload(name="Other GmbH")
    await auth_client.post(URL, json={"payload": other})
    assert (await auth_client.post(f"{URL}/parse", json={"payload": other})).json()[
        "already_saved_as"
    ] is not None


async def test_same_bill_can_be_saved_by_two_users(auth_client, user, db):
    from app.services.qr_bill import payload_hash

    stranger = await user()
    db.add(
        QrBill(
            user_id=stranger.id,
            payload_hash=payload_hash(payload()),
            creditor_name="Muster Garten AG",
            iban=QR_IBAN,
            currency="CHF",
            reference_type="QRR",
            reference=QRR,
        )
    )
    await db.flush()
    assert (await auth_client.post(URL, json={"payload": payload()})).status_code == 201


async def test_needs_a_session(client, agent_client):
    assert (await client.get(URL)).status_code == 401
    assert (await client.post(f"{URL}/parse", json={"payload": payload()})).status_code == 401
    assert (await client.post(f"{URL}/scan", files={"file": ("a.png", b"x", "image/png")})).status_code == 401
    key = await agent_client("write")
    assert (await key.get(URL)).status_code in (401, 403)


async def test_parse_and_scan_are_rate_limited(auth_client):
    from app.core.ratelimit import limiter

    limiter.enabled = True
    limiter.reset()
    codes = [(await auth_client.post(f"{URL}/parse", json={"payload": "x"})).status_code for _ in range(32)]
    assert codes[:30] == [200] * 30 and codes[30:] == [429, 429]
    limiter.reset()
    codes = [
        (await auth_client.post(f"{URL}/scan", files={"file": ("a.png", b"x", "image/png")})).status_code
        for _ in range(12)
    ]
    assert codes[:10] == [422] * 10 and codes[10:] == [429, 429]


async def test_open_bills_with_a_due_date_enter_the_cash_flow_projection(auth_client, db, monkeypatch):
    from app.services import cashflow_forecast
    from tests.ingest.helpers import make_account

    async def fake(db, user_id):
        return dt.date(2026, 12, 9)

    monkeypatch.setattr(cashflow_forecast, "user_today", fake)
    uid = auth_client.user.id
    await make_account(db, uid)
    await auth_client.post(URL, json={"payload": payload(), "due_date": "2026-12-20"})
    await auth_client.post(
        URL, json={"payload": payload(amount="10.00"), "due_date": "2026-11-01"}
    )  # overdue
    await auth_client.post(URL, json={"payload": payload(amount="20.00")})  # no due date: not projected
    got = (await auth_client.get("/api/dashboard/cashflow/forecast")).json()
    bills = {(e["date"], e["amount"]) for e in got["events"] if e["kind"] == "bill"}
    assert bills == {("2026-12-20", -1949.75), ("2026-12-10", -10.0)}
    assert any(a["kind"] == "bills" for a in got["assumptions"])


async def test_export_archive_holds_my_bills_and_nobody_elses(auth_client, user, db):
    import json
    import zipfile

    stranger = await user()
    db.add(
        QrBill(
            user_id=stranger.id,
            payload_hash="b" * 64,
            creditor_name="Secret Landlord AG",
            iban=IBAN,
            currency="CHF",
            reference_type="NON",
        )
    )
    await db.flush()
    await auth_client.post(URL, json={"payload": payload()})
    zf = zipfile.ZipFile(io.BytesIO((await auth_client.get("/api/export/all.zip")).content))
    rows = json.loads(zf.read("qr_bills.json"))
    assert [r["creditor_name"] for r in rows] == ["Muster Garten AG"]
    assert "Secret Landlord" not in "".join(zf.read(n).decode() for n in zf.namelist())
    assert zf.read("subscription_states.json") is not None


async def test_concurrent_scans_run_one_at_a_time(auth_client, monkeypatch):
    import asyncio
    import threading
    import time

    active = 0
    peak = 0
    lock = threading.Lock()

    def slow_scan(data: bytes) -> list[str]:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.15)
        with lock:
            active -= 1
        return [payload()]

    monkeypatch.setattr(service, "scan_file", slow_scan)
    files = {"file": ("b.png", b"x", "image/png")}
    results = await asyncio.gather(*(auth_client.post(f"{URL}/scan", files=files) for _ in range(3)))
    assert [r.status_code for r in results] == [200, 200, 200]
    assert peak == 1


async def test_a_scan_does_not_block_the_event_loop(auth_client, monkeypatch):
    import asyncio
    import time

    monkeypatch.setattr(service, "scan_file", lambda data: (time.sleep(0.4), [payload()])[1])
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.02)
            ticks += 1

    task = asyncio.create_task(ticker())
    r = await auth_client.post(f"{URL}/scan", files={"file": ("b.png", b"x", "image/png")})
    task.cancel()
    assert r.status_code == 200 and ticks >= 5
