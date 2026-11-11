"""Response schemas for sync endpoints (app.api.endpoints.sync).

SyncStatusResponse lives in app.schemas.stock (shared with the broker sync
history model); this module holds the sync-trigger response.
"""

from pydantic import BaseModel

from app.core.money import MoneyOut


class GmailPollResponse(BaseModel):
    status: str
    new_transactions: int
    balance: MoneyOut | None
    errors: list[str]


class MailTestResponse(BaseModel):
    ok: bool
    stage: str
    error_class: str | None
    message: str
