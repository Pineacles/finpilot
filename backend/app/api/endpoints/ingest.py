"""Ingest endpoint for the phone notification forwarder (plan D.11).

`POST /api/ingest/notifications` with `X-API-Key: fp_i_...`: only an `ingest` key whose bound source
is a live connector that reads pushes. Read and write keys and browser sessions are refused. The
body is JSON, at most 8 KB, rate limited per key, and per client address before the key is checked. The contract is documented in
docs/notification-ingest.md.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import require_ingest_key
from app.connectors import registry
from app.connectors.base import NotSupported, PushPayload
from app.core import clock
from app.core.database import get_db
from app.core.ratelimit import INGEST_LIMIT, ingest_ip_gate, key_bucket, limiter
from app.ingest import live
from app.models.agent_key import AgentKey
from app.models.enums import NotificationStatus
from app.services.auth import agent_keys

router = APIRouter(prefix="/api/ingest", tags=["ingest"])

MAX_BODY_BYTES = 8 * 1024
MAX_AGE = dt.timedelta(days=7)
MAX_FUTURE = dt.timedelta(minutes=10)
_NEEDS_REVIEW = (NotificationStatus.UNPARSED.value, NotificationStatus.UNROUTED.value)
_NO_LEDGER_EFFECT = (NotificationStatus.IGNORED.value,)


class PushBody(BaseModel):
    """The generic forwarder payload. `app` may also be sent as `package`, `event_id` as `id`."""

    model_config = ConfigDict(extra="ignore")

    source: str | None = Field(default=None, max_length=32)
    app: str = Field(default="", max_length=128, validation_alias=AliasChoices("app", "package"))
    title: str = Field(default="", max_length=200)
    text: str = Field(max_length=2000)
    posted_at: dt.datetime
    event_id: str | None = Field(
        default=None, max_length=128, validation_alias=AliasChoices("event_id", "id")
    )

    @field_validator("posted_at")
    @classmethod
    def _aware(cls, value: dt.datetime) -> dt.datetime:
        if value.tzinfo is None:
            raise ValueError("posted_at must carry a timezone (for example 2026-11-11T14:03:00+01:00)")
        return value

    @field_validator("event_id")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


async def _read_json(request: Request) -> Any:
    """The JSON body, refusing anything that is not `application/json` (415) or exceeds 8 KB (413)."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(status_code=415, detail="The body must be JSON (Content-Type: application/json)")
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Body too large")
    buf = bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Body too large")
    try:
        return json.loads(bytes(buf))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The body is not valid JSON") from exc


def _parse_body(data: Any) -> PushBody:
    try:
        return PushBody.model_validate(data)
    except ValidationError as exc:
        # Field names and reasons only: never echo the notification text back or into a log.
        problems = [{"field": ".".join(str(p) for p in e["loc"]), "problem": e["msg"]} for e in exc.errors()]
        raise HTTPException(status_code=422, detail=problems) from exc


def _check_posted_at(posted_at: dt.datetime) -> None:
    now = clock.utcnow()
    if posted_at < now - MAX_AGE:
        raise HTTPException(status_code=422, detail="posted_at is older than 7 days")
    if posted_at > now + MAX_FUTURE:
        raise HTTPException(status_code=422, detail="posted_at is more than 10 minutes in the future")


def _status_code(status: str, created: bool) -> int:
    if not created or status in _NO_LEDGER_EFFECT:
        return 200  # a retry, or recognised and deliberately not booked (declined)
    if status in _NEEDS_REVIEW:
        return 202  # stored, waiting for a human
    return 201


@router.post("/notifications", dependencies=[Depends(ingest_ip_gate)])
@limiter.limit(INGEST_LIMIT, key_func=key_bucket)
async def post_notification(
    request: Request,
    key: AgentKey = Depends(require_ingest_key),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """Receive one forwarded notification. Responses carry only the status, never amounts or text."""
    source = key.ingest_source
    connector = registry.live_connector_for_source(source) if source else None
    if source is None or connector is None:
        raise HTTPException(status_code=403, detail="API key scope does not allow this request")
    body = _parse_body(await _read_json(request))
    if body.source is not None and body.source != source:
        raise HTTPException(status_code=403, detail="API key scope does not allow this request")
    _check_posted_at(body.posted_at)
    payload = PushPayload(
        source=source,
        app=body.app,
        title=body.title,
        text=body.text,
        posted_at=body.posted_at,
        event_id=body.event_id,
    )
    try:
        result = await live.ingest_push(db, agent_keys.actor_for_key(key), payload)
    except NotSupported as exc:
        raise HTTPException(status_code=403, detail="API key scope does not allow this request") from exc
    note = result.notification
    return JSONResponse(
        status_code=_status_code(note.status, result.created),
        content={"status": note.status, "notification_id": note.id, "retry": not result.created},
    )
