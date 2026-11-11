"""Liveness (`/health`) and readiness (`/health/ready`).

Both are public. `/health` says nothing but that the process answers. `/health/ready` reports
only ok or fail per component: no versions, paths, hostnames or error text, because anyone who
can reach the port can call it. The details live in `job_runs` and the logs.
"""

import asyncio
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.jobs.backup_check import read_backup_state

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])

OK = "ok"
FAIL = "fail"
_ALEMBIC_DIR = Path(__file__).resolve().parents[3] / "alembic"


@router.get("/health")
async def health(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "service": "finpilot"}


@lru_cache(maxsize=1)
def _expected_head() -> str | None:
    return ScriptDirectory(str(_ALEMBIC_DIR)).get_current_head()


async def _database_ok(db: AsyncSession) -> bool:
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("readiness: database check failed: %s", type(exc).__name__)
        return False
    return True


async def _migrations_ok(db: AsyncSession) -> bool:
    try:
        current = (await db.execute(text("SELECT version_num FROM alembic_version"))).scalars().all()
        return list(current) == [_expected_head()]
    except Exception as exc:
        logger.warning("readiness: migration check failed: %s", type(exc).__name__)
        await db.rollback()
        return False


def _jobs_ok(request: Request) -> bool:
    runner = getattr(request.app.state, "runner", None)
    return bool(runner is not None and runner.is_alive())


@router.get("/health/ready")
async def ready(request: Request, db: AsyncSession = Depends(get_db)):
    components: dict[str, Any] = {"database": OK if await _database_ok(db) else FAIL}
    components["migrations"] = OK if components["database"] == OK and await _migrations_ok(db) else FAIL
    if settings.JOBS_ENABLED:
        components["jobs"] = OK if _jobs_ok(request) else FAIL
    backup = await asyncio.to_thread(read_backup_state)
    components["backup"] = OK if backup.healthy else FAIL

    if FAIL in (components["database"], components["migrations"]):
        status, code = "fail", 503
    elif FAIL in components.values():
        status, code = "degraded", 200
    else:
        status, code = OK, 200
    return JSONResponse({"status": status, "components": components}, status_code=code)
