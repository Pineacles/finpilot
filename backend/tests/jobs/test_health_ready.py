"""/health/ready: ok or fail per component, nothing else for an unauthenticated caller."""

from __future__ import annotations

import json

from app.core.config import settings


async def test_ready_ok_and_minimal_body(client, monkeypatch):
    monkeypatch.setattr(settings, "BACKUP_STATUS_FILE", "")
    monkeypatch.setattr(settings, "JOBS_ENABLED", False)
    resp = await client.get("/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert set(body["components"]) == {"database", "migrations", "backup"}
    assert set(body["components"].values()) == {"ok"}


async def test_ready_body_has_no_detail_strings(client, monkeypatch, tmp_path):
    marker = tmp_path / ".last_success"
    marker.write_text("ok 2000-01-01T00:00:00Z secret-name.dump.age\n")
    monkeypatch.setattr(settings, "BACKUP_STATUS_FILE", str(marker))
    monkeypatch.setattr(settings, "JOBS_ENABLED", True)  # no runner in this app: reported as fail
    resp = await client.get("/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["components"]["backup"] == "fail" and body["components"]["jobs"] == "fail"
    raw = json.dumps(body)
    for leak in (str(tmp_path), "secret-name", "2000", "alembic", "postgres", "asyncpg", "Error"):
        assert leak not in raw
    assert set(body) == {"status", "components"}
    assert set(body["components"].values()) <= {"ok", "fail"}


async def test_ready_fails_when_migrations_not_at_head(client, db, monkeypatch):
    from sqlalchemy import text

    monkeypatch.setattr(settings, "JOBS_ENABLED", False)
    monkeypatch.setattr(settings, "BACKUP_STATUS_FILE", "")
    await db.execute(text("UPDATE alembic_version SET version_num = 'stale'"))
    resp = await client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.json()["components"]["migrations"] == "fail"


async def test_liveness_stays_minimal(client):
    resp = await client.get("/health")
    assert resp.json() == {"status": "ok", "service": "finpilot"}


async def test_sync_status_reads_job_runs(auth_client, db):
    import datetime as dt

    from app.models.jobs import JobRun

    now = dt.datetime.now(dt.UTC)
    db.add(JobRun(job="quotes_refresh", started_at=now, finished_at=now, status="ok", items=7))
    await db.flush()
    resp = await auth_client.get("/api/sync/status")
    assert resp.status_code == 200
    by_source = {r["source"]: r for r in resp.json()}
    assert by_source["quotes"]["status"] == "success" and by_source["quotes"]["records_synced"] == 7
    assert by_source["gmail"]["status"] == "never"
