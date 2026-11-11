from datetime import datetime

from pydantic import BaseModel


class SyncStatusResponse(BaseModel):
    source: str
    status: str
    records_synced: int
    synced_at: datetime | None
    error_message: str | None
    # Mail connection state (source "gmail" only): last failure class and backoff. Fixed codes.
    last_success_at: datetime | None = None
    error_class: str | None = None
    failing_since: datetime | None = None
    backoff_until: datetime | None = None
    consecutive_failures: int = 0

    model_config = {"from_attributes": True}
