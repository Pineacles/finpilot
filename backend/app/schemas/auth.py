"""Request and response bodies for the auth and agent-key endpoints."""

import datetime as dt
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import AgentScope


class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=4096)


class StatusResponse(BaseModel):
    status: Literal["ok", "totp_required"]


class TotpRequest(BaseModel):
    code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.code is None) == (self.recovery_code is None):
            raise ValueError("send either code or recovery_code")
        return self


class LogoutAllRequest(BaseModel):
    """Optional body of "sign out everywhere": also revoke every agent key of the account."""

    revoke_agent_keys: bool = False


class MeResponse(BaseModel):
    id: str
    email: str
    display_name: str
    base_currency: str
    timezone: str
    totp_enabled: bool


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    created_at: dt.datetime
    last_seen_at: dt.datetime
    user_agent: str | None
    ip: str | None
    current: bool


class PasswordRequest(BaseModel):
    password: str = Field(max_length=4096)


class TotpSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class TotpEnableRequest(BaseModel):
    code: str = Field(max_length=16)


class TotpEnableResponse(BaseModel):
    recovery_codes: list[str]


class TotpDisableRequest(BaseModel):
    password: str = Field(max_length=4096)
    code: str = Field(max_length=16)


class PasswordChangeRequest(BaseModel):
    """Change the password: the current one, a TOTP code when the account has TOTP, and the new one."""

    current_password: str = Field(max_length=4096)
    code: str | None = Field(default=None, max_length=16)
    new_password: str = Field(max_length=4096)


class RecoveryCodesRequest(BaseModel):
    """Regenerate the recovery codes: both factors are required."""

    password: str = Field(max_length=4096)
    code: str = Field(max_length=16)


class AgentKeyCreate(BaseModel):
    # Creating a key re-checks the password (and a TOTP code when the account has TOTP).
    password: str = Field(max_length=4096)
    code: str | None = Field(default=None, max_length=16)
    name: str = Field(min_length=1, max_length=100)
    scope: AgentScope
    ingest_source: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,32}$")
    expires_days: int | None = Field(default=None, ge=1, le=3650)

    @model_validator(mode="after")
    def _ingest_source_matches_scope(self) -> Self:
        if (self.scope == AgentScope.INGEST) != (self.ingest_source is not None):
            raise ValueError("ingest_source is required for ingest keys and only allowed for them")
        return self


class AgentKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    prefix: str
    scope: str
    ingest_source: str | None
    expires_at: dt.datetime | None
    last_used_at: dt.datetime | None
    revoked_at: dt.datetime | None
    created_at: dt.datetime


class AgentKeyCreated(AgentKeyOut):
    key: str
