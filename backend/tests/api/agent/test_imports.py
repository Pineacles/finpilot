"""Statement imports, the preview and the mail poll on the agent API."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import func, select

from app.models.agent_key import AgentIdempotency
from app.models.audit import AuditLog
from app.models.ledger import ImportBatch, Transaction
from app.services import mail_sync
from tests.ingest.helpers import camt, entry

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
CSV = b"Date;Text;Amount\n2030-01-01;Shop;-1.00\n"


def upload(data: bytes, name: str = "statement.xml"):
    return {"file": (name, data, "application/xml")}


async def test_import_with_a_write_key_is_audited_and_idempotent(db, agent_client):
    client = await agent_client("write")
    good = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    headers = {"Idempotency-Key": "import-1"}
    first = await client.post("/api/agent/imports", files=upload(good), headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["duplicate_file"] is False
    again = await client.post("/api/agent/imports", files=upload(good), headers=headers)
    assert again.json() == first.json()  # replayed, not re-run
    assert (await db.execute(select(func.count()).select_from(ImportBatch))).scalar_one() == 1
    assert (await db.execute(select(func.count()).select_from(AgentIdempotency))).scalar_one() == 1
    other = camt(
        [entry("2026-03-11", "-2.00", "B", ref="R2")], start="2026-03-01", end="2026-03-31", opening=None
    )
    assert (await client.post("/api/agent/imports", files=upload(other), headers=headers)).status_code == 409
    audit = (await db.execute(select(AuditLog).where(AuditLog.actor_kind == "agent"))).scalars().all()
    assert audit and all(a.agent_key_id for a in audit)

    listing = (await client.get("/api/agent/imports")).json()
    assert listing["total"] == 1 and listing["items"][0]["currency"] == "CHF"
    detail = await client.get(f"/api/agent/imports/{listing['items'][0]['id']}")
    assert detail.status_code == 200 and detail.json()["rows_total"] == 1
    assert (await db.execute(select(func.count()).select_from(Transaction))).scalar_one() == 1


async def test_a_read_key_cannot_import_or_preview_but_a_write_key_can_preview(agent_client):
    reader = await agent_client("read")
    good = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    assert (await reader.post("/api/agent/imports", files=upload(good))).status_code == 403
    files = {"file": ("x.csv", CSV, "text/csv")}
    assert (await reader.post("/api/agent/imports/preview", files=files)).status_code == 403
    writer = await agent_client("write")
    preview = await writer.post("/api/agent/imports/preview", files=files)
    body = preview.json()
    assert preview.status_code == 200 and body["recognized"] is False
    assert body["csv_layout"]["columns"] == ["Date", "Text", "Amount"]


async def test_import_into_a_foreign_account_is_404(db, agent_client, user):
    from app.models.account import Account

    client = await agent_client("write")
    victim = await user()
    theirs = Account(user_id=victim.id, name="Theirs", kind="bank", currency="CHF")
    db.add(theirs)
    await db.flush()
    resp = await client.post(
        "/api/agent/imports", files={"file": ("s.csv", CSV, "text/csv")}, data={"account_id": theirs.id}
    )
    assert resp.status_code == 404
    assert (await db.execute(select(func.count()).select_from(ImportBatch))).scalar_one() == 0


async def test_mail_poll_is_a_write_and_is_audited(db, agent_client, monkeypatch):
    calls = []

    async def fake_poll(_db, user_id):
        calls.append(user_id)
        return {"status": "ok", "new_transactions": 2, "balance": None, "errors": []}

    monkeypatch.setattr(mail_sync, "poll_now", fake_poll)
    reader = await agent_client("read")
    assert (await reader.post("/api/agent/mail/poll")).status_code == 403
    writer = await agent_client("write")
    resp = await writer.post("/api/agent/mail/poll")
    assert resp.status_code == 200 and resp.json()["new_transactions"] == 2
    assert calls == [writer.user.id]
    (entry_,) = (await db.execute(select(AuditLog).where(AuditLog.action == "mail.poll"))).scalars().all()
    assert entry_.actor_kind == "agent" and entry_.after == {"status": "ok", "new": 2}
