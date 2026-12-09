"""Scopes of the agent API: every route names its scope, a read key cannot write, an ingest key reaches
nothing here, and no route outside the agent API accepts an agent key (except the reviewed ones)."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import func, select, text

from app.api.deps import agent as agent_deps
from app.api.deps import auth as deps
from app.main import app
from app.models.audit import AuditLog
from app.services import docs_service
from tests.api.agent import helpers

# Key-accepting dependencies outside this module's own: factories and plain functions.
KEY_DEPENDENCIES = {
    deps.agent_key_or_session,
    agent_deps.agent_read,
    agent_deps.agent_write,
}


def calls(dependant) -> set:
    found = {dependant.call}
    for sub in dependant.dependencies:
        found |= calls(sub)
    return found


def accepts_a_key(dependant) -> bool:
    found = calls(dependant)
    if found & KEY_DEPENDENCIES:
        return True
    return any(
        getattr(c, "__qualname__", "").startswith(("require_key", "require_ingest", "authenticate"))
        or getattr(c, "__name__", "") == "require_ingest_key"
        for c in found
    )


def sample(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "00000000-0000-4000-8000-000000000001", path)


def agent_route_table() -> list[tuple[str, str, str]]:
    return sorted(
        (m, r.path, docs_service._scope_of(r))
        for r in docs_service.agent_routes(app)
        for m in r.methods
        if m != "HEAD"
    )


def test_every_agent_route_declares_its_scope_explicitly():
    table = agent_route_table()
    assert len(table) > 30
    assert {scope for _, _, scope in table} == {"read", "write"}
    for route in docs_service.agent_routes(app):
        scopes = {s for c in calls(route.dependant) if (s := getattr(c, "agent_scope", None))}
        assert len(scopes) == 1, route.path  # exactly one scope dependency, never the method heuristic
    # reads are GET; every other method needs write, previews included (they parse untrusted files).
    # The one reviewed exception: a bulk lookup takes its ids in a body (a GET cannot), changes nothing,
    # parses no file and so is a read. The rule preview likewise: a draft rule in the body, a dry run.
    # The loan calculator likewise: the scenario in the body, worked out and thrown away.
    read_posts = {
        ("POST", "/api/agent/transactions/lookup"),
        ("POST", "/api/agent/rules/preview"),
        ("POST", "/api/agent/loans/calculate"),
    }
    for method, path, scope in table:
        if method != "GET" and (method, path) not in read_posts:
            assert scope == "write", (method, path)
    assert {(m, p) for m, p, s in table if m != "GET" and s == "read"} == read_posts


@pytest.mark.parametrize(("method", "path", "scope"), agent_route_table())
async def test_read_key_gets_403_on_write_routes_and_ingest_key_on_all(agent_client, method, path, scope):
    reader = await agent_client("read")
    if scope == "write":
        resp = await reader.request(method, sample(path))
        assert resp.status_code == 403, (method, path)
    ingest = await agent_client("ingest")
    assert (await ingest.request(method, sample(path))).status_code == 403, (method, path)


async def test_read_key_gets_403_on_write(db, agent_client):
    """A valid but under-scoped key is 403 (not 401), nothing is written."""
    reader = await agent_client("read")
    acct = await helpers.account(db, reader.user.id, kind="cash")
    row = await helpers.txn(db, reader.user.id, acct, "-5.00")
    before = (await db.execute(text("SELECT count(*) FROM audit_log"))).scalar_one()
    for method, path, body in (
        ("PATCH", f"/api/agent/transactions/{row.id}", {"notes": "x"}),
        ("DELETE", f"/api/agent/transactions/{row.id}", None),
        ("POST", "/api/agent/transactions/categorize", {"transaction_ids": [row.id], "category_id": row.id}),
        ("POST", "/api/agent/mail/poll", None),
    ):
        assert (await reader.request(method, path, json=body)).status_code == 403
    await db.refresh(row)
    assert row.notes is None and row.status == "booked"
    assert (await db.execute(text("SELECT count(*) FROM audit_log"))).scalar_one() == before
    # a read key reads, a write key reads too
    assert (await reader.get("/api/agent/transactions")).status_code == 200
    assert (await (await agent_client("write")).get("/api/agent/transactions")).status_code == 200


async def test_missing_or_unknown_key_is_401(client):
    assert (await client.get("/api/agent/summary")).status_code == 401
    assert (await client.get("/api/agent/summary", headers={"X-API-Key": "fp_r_nope"})).status_code == 401


# Reachable with a key on purpose: the agent API itself, the ingest endpoint (ingest keys only) and the
# read-only reference (any key or a session).
def allowed_key_path(path: str) -> bool:
    return (
        docs_service.is_agent_path(path)
        or path == "/api/ingest/notifications"
        or path.startswith("/api/docs/agent")
    )


def all_routes():
    return [(m, r.path, r) for r in docs_service.effective_routes(app) for m in r.methods if m != "HEAD"]


def test_no_route_outside_the_agent_api_accepts_a_key_structurally():
    offenders = [
        (m, path) for m, path, r in all_routes() if accepts_a_key(r.dependant) and not allowed_key_path(path)
    ]
    assert offenders == []
    accepted = {path for _, path, r in all_routes() if accepts_a_key(r.dependant)}
    assert "/api/ingest/notifications" in accepted and "/api/docs/agent" in accepted  # the check can see them


PUBLIC_PATHS = ("/api/auth/login", "/health", "/api/public/")


@pytest.mark.parametrize("scope", ["read", "write", "ingest"])
async def test_no_route_outside_the_agent_api_accepts_a_key_over_http(agent_client, scope):
    """Every other route answers a key as a stranger: 401 (session needed), never a success."""
    client = await agent_client(scope)
    unexpected = []
    for method, path, _ in all_routes():
        if (
            allowed_key_path(path)
            or path.startswith(PUBLIC_PATHS)
            or path in ("/openapi.json", "/docs", "/redoc")
        ):
            continue
        resp = await client.request(method, sample(path))
        if resp.status_code != 401:
            unexpected.append((method, path, resp.status_code))
    assert unexpected == []


async def test_agent_cannot_reach_settings_or_keys(agent_client):
    """test_agent_cannot_reach_settings_or_keys: settings, key management, auth/TOTP, user lifecycle,
    card settlement configuration, accept difference, backup and job control are all session only."""
    write = await agent_client("write")
    forbidden = [
        ("GET", "/api/settings"),
        ("PUT", "/api/settings"),
        ("GET", "/api/agent-keys"),
        ("POST", "/api/agent-keys"),
        ("GET", "/api/agent-keys/activity"),
        ("DELETE", "/api/agent-keys/00000000-0000-4000-8000-000000000001"),
        ("GET", "/api/auth/me"),
        ("GET", "/api/auth/sessions"),
        ("POST", "/api/auth/logout"),
        ("PUT", "/api/cards/00000000-0000-4000-8000-000000000001/settlement"),
        ("POST", "/api/cards/statements/00000000-0000-4000-8000-000000000001/resolve"),
        ("POST", "/api/review/batches/00000000-0000-4000-8000-000000000001/accept-difference"),
        ("POST", "/api/sync/mail"),
        ("GET", "/api/sync/status"),
        ("POST", "/api/dashboard/accounts/00000000-0000-4000-8000-000000000001/set-balance"),
        ("POST", "/api/dashboard/portfolio/trade"),
        ("POST", "/api/dashboard/portfolio/public/toggle"),
    ]
    for method, path in forbidden:
        assert (await write.request(method, path)).status_code == 401, (method, path)
    # the agent API itself has no route for them either
    table = {path for _, path, _ in agent_route_table()}
    for fragment in (
        "settings",
        "agent-keys",
        "auth",
        "settlement",
        "accept-difference",
        "set-balance",
        "backup",
        "jobs",
    ):
        assert not any(fragment in p for p in table), fragment


async def test_agent_write_creates_audit_row_with_diff(db, agent_client):
    """test_agent_write_creates_audit_row_with_diff: who (key id and name), what, before/after of the
    changed fields only, written in the same transaction as the change."""
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    groceries = await helpers.category(db, uid, "Groceries")
    row = await helpers.txn(db, uid, acct, "-12.50", merchant="Migros")

    resp = await client.patch(
        f"/api/agent/transactions/{row.id}", json={"category_id": groceries.id, "notes": "weekly shop"}
    )
    assert resp.status_code == 200, resp.text
    assert sorted(resp.json()["changed"]) == ["category_id", "category_source", "notes", "notes_source"]

    entry = (await db.execute(select(AuditLog).where(AuditLog.action == "transaction.update"))).scalar_one()
    assert entry.actor_kind == "agent" and entry.entity_type == "transaction" and entry.entity_id == row.id
    assert entry.user_id == uid
    assert entry.agent_key_id is not None
    assert entry.before == {"category_id": None, "category_source": None, "notes": None, "notes_source": None}
    assert entry.after == {
        "category_id": groceries.id,
        "category_source": "agent",
        "notes": "weekly shop",
        "notes_source": "agent",
    }
    assert "merchant" not in entry.after  # only changed fields

    feed = (await client.get("/api/agent/audit")).json()
    assert feed["total"] == 1
    (item,) = feed["items"]
    assert item["agent_key_id"] == entry.agent_key_id and item["agent_key_name"] == "test-write"
    assert item["action"] == "transaction.update" and item["after"]["notes"] == "weekly shop"


async def test_audit_feed_filters_and_scopes(db, agent_client, auth_client):
    client = await agent_client("write")
    acct = await helpers.account(db, client.user.id, kind="cash")
    await client.post(
        "/api/agent/transactions",
        json={"account_id": acct.id, "date": "2026-03-01", "merchant": "Kiosk", "amount": "-3.20"},
    )
    assert (await client.get("/api/agent/audit?since=2099-01-01")).json()["items"] == []
    assert (await client.get("/api/agent/audit?since=2000-01-01T00:00:00Z")).json()["total"] == 1
    assert (await client.get("/api/agent/audit?entity_type=rule")).json()["total"] == 0
    # another user's agent writes are not visible
    other = await agent_client("read")
    assert (await other.get("/api/agent/audit")).json()["total"] == 0
    # the user lists agent activity in the dashboard; a key cannot
    mine = await auth_client.get("/api/agent-keys/activity")
    assert mine.status_code == 200 and mine.json()["total"] == 0
    assert (await client.get("/api/agent-keys/activity")).status_code == 401


async def test_ui_agent_activity_lists_what_the_agent_changed(db, auth_client):
    from app.core.tokens import agent_key_prefix, new_agent_key, sha256_hex
    from app.models.agent_key import AgentKey
    from app.models.enums import ActorKind, AgentScope
    from app.services import audit
    from app.services.actor import Actor

    key = new_agent_key(AgentScope.WRITE)
    row = AgentKey(
        user_id=auth_client.user.id,
        name="assistant",
        prefix=agent_key_prefix(key),
        key_hash=sha256_hex(key),
        scope="write",
    )
    db.add(row)
    await db.flush()
    actor = Actor(kind=ActorKind.AGENT, user_id=auth_client.user.id, agent_key_id=row.id)
    await audit.record_for_actor(
        db, actor, "transaction.update", entity_type="transaction", after={"notes": "n"}
    )
    listing = (await auth_client.get("/api/agent-keys/activity")).json()
    assert listing["total"] == 1 and listing["items"][0]["agent_key_name"] == "assistant"
    assert (await db.execute(select(func.count()).select_from(AuditLog))).scalar_one() == 1
