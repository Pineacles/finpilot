"""Broker export import on the agent API: scopes, ownership, caps, audit."""

from __future__ import annotations

import io
import json
import zipfile

from sqlalchemy import select

from app.models.account import Account
from app.models.audit import AuditLog
from app.models.portfolio import StockTransaction
from app.services.portfolio import import_flow
from tests.fixtures.broker import ROWS, make_xlsx

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DASH = "/api/dashboard/portfolio/imports"
AGENT = "/api/agent/portfolio/imports"


async def _account(db, user_id, kind="broker"):
    acct = Account(user_id=user_id, name=f"Broker {kind}", kind=kind, currency="CHF")
    db.add(acct)
    await db.flush()
    return acct


def _files(data: bytes | None = None, name: str = "t.xlsx"):
    return {"file": (name, data if data is not None else make_xlsx(ROWS), XLSX)}


async def test_agent_read_key_can_neither_preview_nor_commit_a_write_key_previews(db, agent_client):
    read = await agent_client("read")
    acct = await _account(db, read.user.id)
    form = {"account_id": acct.id}
    assert (await read.post(f"{AGENT}/preview", files=_files(), data=form)).status_code == 403
    write = await agent_client("write")
    acct = await _account(db, write.user.id)
    form = {"account_id": acct.id}
    resp = await write.post(f"{AGENT}/preview", files=_files(), data=form)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["counts"]["add"] == 5 and body["profile"] == "saxo_transactions"
    assert (await read.post(f"{AGENT}/commit", files=_files(), data=form)).status_code == 403
    assert (await write.post(f"{AGENT}/preview", files=_files(), data=form)).status_code == 200
    assert (await read.delete(f"{AGENT}/00000000-0000-4000-8000-0000000000aa")).status_code == 403
    assert (await db.execute(select(StockTransaction))).scalars().all() == []


async def test_agent_write_key_commits_is_idempotent_and_undoes(db, agent_client):
    write = await agent_client("write")
    acct = await _account(db, write.user.id)
    form = {"account_id": acct.id}
    first = await write.post(f"{AGENT}/commit", files=_files(), data=form)
    assert first.status_code == 200, first.text
    batch_id = first.json()["batch_id"]
    assert batch_id and first.json()["counts"]["add"] == 5
    again = (await write.post(f"{AGENT}/commit", files=_files(), data=form)).json()
    assert again["batch_id"] is None and again["counts"]["duplicate"] == 5
    listing = (await write.get(AGENT)).json()["items"]
    assert [b["id"] for b in listing] == [batch_id] and listing[0]["rows_inserted"] == 5
    undone = await write.delete(f"{AGENT}/{batch_id}")
    assert undone.status_code == 200 and undone.json()["removed"] == 5
    assert (await write.get(AGENT)).json()["items"] == []
    actions = [a.action for a in (await db.execute(select(AuditLog))).scalars().all()]
    assert "portfolio.import.commit" in actions and "portfolio.import.undo" in actions
    audit = (
        await db.execute(select(AuditLog).where(AuditLog.action == "portfolio.import.commit"))
    ).scalar_one()
    assert audit.actor_kind == "agent" and audit.agent_key_id is not None


async def test_foreign_account_is_404_and_changes_nothing(db, agent_client, user):
    write = await agent_client("write")
    other = await user()
    theirs = await _account(db, other.id)
    for path in ("preview", "commit"):
        resp = await write.post(f"{AGENT}/{path}", files=_files(), data={"account_id": theirs.id})
        assert resp.status_code == 404
    bank = await _account(db, write.user.id, kind="bank")
    assert (
        await write.post(f"{AGENT}/preview", files=_files(), data={"account_id": bank.id})
    ).status_code == 400
    assert (
        await write.post(f"{AGENT}/preview", files=_files(), data={"account_id": "not-a-uuid"})
    ).status_code == 404
    assert (await write.delete(f"{AGENT}/00000000-0000-4000-8000-0000000000aa")).status_code == 404


async def test_bad_files_are_400_with_a_useful_message(db, agent_client):
    write = await agent_client("write")
    acct = await _account(db, write.user.id)
    form = {"account_id": acct.id}
    resp = await write.post(
        f"{AGENT}/preview", files=_files(make_xlsx([[1, 2]], header=["Foo", "Bar"])), data=form
    )
    assert resp.status_code == 400
    assert "Foo" in resp.json()["detail"] and "Missing fields" in resp.json()["detail"]
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(make_xlsx(ROWS))) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item.filename))
        dst.writestr("xl/vbaProject.bin", b"x")
    macro = await write.post(f"{AGENT}/preview", files=_files(out.getvalue()), data=form)
    assert macro.status_code == 400 and "acro" in macro.json()["detail"]
    unknown = await write.post(f"{AGENT}/preview", files=_files(), data={**form, "profile": "nope"})
    assert unknown.status_code == 400
    bad_json = await write.post(f"{AGENT}/preview", files=_files(), data={**form, "overrides": "{"})
    assert bad_json.status_code == 400


async def test_upload_cap_is_413(db, agent_client, monkeypatch):
    write = await agent_client("write")
    acct = await _account(db, write.user.id)
    monkeypatch.setattr(import_flow, "MAX_IMPORT_BYTES", 1000)
    resp = await write.post(f"{AGENT}/preview", files=_files(), data={"account_id": acct.id})
    assert resp.status_code == 413


async def test_mapped_mode_and_overrides_over_http(db, agent_client):
    write = await agent_client("write")
    acct = await _account(db, write.user.id)
    csv = b"Day,What,Ticker,Qty,Px,Cash\n2026-03-03,Buy,FOO:xzzz,2,10,-20\n"
    mapping = {
        "columns": {
            "date": "Day",
            "type": "What",
            "symbol": "Ticker",
            "quantity": "Qty",
            "price": "Px",
            "amount": "Cash",
        },
        "date_format": "%Y-%m-%d",
    }
    form = {"account_id": acct.id, "profile": "mapped_export", "mapping": json.dumps(mapping)}
    prev = (await write.post(f"{AGENT}/preview", files=_files(csv, "x.csv"), data=form)).json()
    assert prev["counts"]["unresolved"] == 1 and prev["unresolved_instruments"][0]["key"] == "FOO:XZZZ"
    put = await write.put(f"{AGENT}/symbol-map", json={"FOO:xzzz": "FOO.XX"})
    assert put.status_code == 200 and put.json()["FOO:XZZZ"] == {"ticker": "FOO.XX", "manual": False}
    assert (await write.get(f"{AGENT}/symbol-map")).json()["FOO:XZZZ"]["ticker"] == "FOO.XX"
    done = (await write.post(f"{AGENT}/commit", files=_files(csv, "x.csv"), data=form)).json()
    assert done["counts"]["add"] == 1 and done["counts"]["unresolved"] == 0
    assert (await write.put(f"{AGENT}/symbol-map", json={"A": "a/b"})).status_code == 400
    missing = await write.post(f"{AGENT}/preview", files=_files(csv, "x.csv"), data={**form, "mapping": ""})
    assert missing.status_code == 400
    bad_map = await write.post(
        f"{AGENT}/preview", files=_files(csv, "x.csv"), data={**form, "mapping": '{"columns": {}}'}
    )
    assert bad_map.status_code == 400 and "mapping" in bad_map.json()["detail"].lower()


async def test_dashboard_session_surface(db, auth_client):
    acct = await _account(db, auth_client.user.id)
    form = {"account_id": acct.id}
    profiles = (await auth_client.get(f"{DASH}/profiles")).json()
    assert {p["code"] for p in profiles} == {"saxo_transactions", "mapped_export"}
    assert "date" in next(p for p in profiles if p["code"] == "saxo_transactions")["fields"]
    assert (await auth_client.post(f"{DASH}/preview", files=_files(), data=form)).json()["counts"]["add"] == 5
    done = await auth_client.post(f"{DASH}/commit", files=_files(), data=form)
    assert done.status_code == 200
    assert (await auth_client.delete(f"{DASH}/{done.json()['batch_id']}")).json()["removed"] == 5


async def test_dashboard_requires_a_session(client):
    resp = await client.post(f"{DASH}/preview", files=_files(), data={"account_id": "x"})
    assert resp.status_code == 401
