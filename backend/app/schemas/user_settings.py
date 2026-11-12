"""Response/request schemas for user settings (app.api.endpoints.user_settings)."""

from pydantic import BaseModel


class SettingsGroup(BaseModel):
    label: str
    keys: list[str]


class SettingsGetResponse(BaseModel):
    settings: dict[str, str]
    groups: dict[str, SettingsGroup]


class SettingsUpdate(BaseModel):
    settings: dict[str, str]


class SettingsUpdateResponse(BaseModel):
    status: str
    updated: list[str]
    # Stored secrets removed because their destination changed in the same request.
    cleared: list[str] = []


class AiTestResult(BaseModel):
    merchant: str
    category: str
    confidence: float


class AiTestResponse(BaseModel):
    ok: bool
    provider: str
    model: str
    latency_ms: int
    error: str | None = None
    results: list[AiTestResult] = []
