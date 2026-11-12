"""Login, TOTP, logout and session management (cookie sessions, no tokens in bodies)."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import current_session, pending_session
from app.core import clock
from app.core.client_ip import get_client_ip
from app.core.csrf import enforce_origin
from app.core.database import get_db
from app.core.ratelimit import LOGIN_LIMIT, limiter
from app.core.tokens import is_uuid
from app.models.enums import ActorKind, SessionState
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    LogoutAllRequest,
    MeResponse,
    PasswordChangeRequest,
    PasswordRequest,
    RecoveryCodesRequest,
    SessionOut,
    StatusResponse,
    TotpDisableRequest,
    TotpEnableRequest,
    TotpEnableResponse,
    TotpRequest,
    TotpSetupResponse,
)
from app.services import audit
from app.services.actor import Actor
from app.services.auth import agent_keys, sessions, totp_setup
from app.services.auth import login as login_svc
from app.services.auth.admin import AdminError, check_password_strength
from app.services.auth.login import PasswordOutcome
from app.services.auth.sessions import SessionContext
from app.services.auth.users import end_all_sessions, set_new_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

INVALID_CREDENTIALS = "Invalid credentials"
INVALID_CODE = "Invalid code"


async def _start_session(
    db: AsyncSession, request: Request, response: Response, ctx_user: User, state: SessionState
) -> None:
    """Issue a new session (new random token) and set its cookie; any old cookie session is deleted."""
    await sessions.delete_session_by_token(db, sessions.request_cookie_token(request))
    now = clock.utcnow()
    token, row = await sessions.create_session(db, ctx_user, state, request, now)
    sessions.set_session_cookie(response, token, sessions.cookie_max_age(row, now))


@router.post("/login", response_model=StatusResponse, dependencies=[Depends(enforce_origin)])
@limiter.limit(LOGIN_LIMIT)
async def login(
    request: Request, response: Response, body: LoginRequest, db: AsyncSession = Depends(get_db)
) -> StatusResponse:
    result = await login_svc.check_password(
        db, body.email, body.password, clock.utcnow(), get_client_ip(request)
    )
    if result.outcome == PasswordOutcome.INVALID or result.user is None:
        await db.commit()  # keep the failure counter, lock and audit row
        raise HTTPException(status_code=401, detail=INVALID_CREDENTIALS)
    if result.outcome == PasswordOutcome.TOTP_REQUIRED:
        await _start_session(db, request, response, result.user, SessionState.MFA_PENDING)
        await db.commit()
        return StatusResponse(status="totp_required")
    await _start_session(db, request, response, result.user, SessionState.ACTIVE)
    await db.commit()
    return StatusResponse(status="ok")


@router.post("/totp", response_model=StatusResponse)
@limiter.limit(LOGIN_LIMIT)
async def totp_step(
    request: Request,
    response: Response,
    body: TotpRequest,
    ctx: SessionContext = Depends(pending_session),
    db: AsyncSession = Depends(get_db),
) -> StatusResponse:
    user = await login_svc.check_second_factor(
        db,
        ctx.user.id,
        code=body.code,
        recovery_code=body.recovery_code,
        now=clock.utcnow(),
        ip=get_client_ip(request),
    )
    if user is None:
        await db.commit()
        raise HTTPException(status_code=401, detail=INVALID_CODE)
    await sessions.delete_session(db, ctx.session)  # the pending session is replaced, never upgraded
    await _start_session(db, request, response, user, SessionState.ACTIVE)
    await db.commit()
    return StatusResponse(status="ok")


@router.post("/logout", status_code=204)
async def logout(
    response: Response, ctx: SessionContext = Depends(current_session), db: AsyncSession = Depends(get_db)
) -> None:
    await sessions.delete_session(db, ctx.session)
    await db.commit()
    sessions.clear_session_cookie(response)


@router.post("/logout-all", status_code=204)
async def logout_all(
    response: Response,
    body: LogoutAllRequest | None = None,
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Sign out everywhere; with `revoke_agent_keys` the account's agent keys stop working too."""
    await end_all_sessions(db, ctx.user)
    if body is not None and body.revoke_agent_keys:
        await agent_keys.revoke_all_keys(db, Actor(kind=ActorKind.USER, user_id=ctx.user.id), clock.utcnow())
    await db.commit()
    sessions.clear_session_cookie(response)


@router.get("/me", response_model=MeResponse)
async def me(ctx: SessionContext = Depends(current_session)) -> MeResponse:
    user = ctx.user
    return MeResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        base_currency=user.base_currency,
        timezone=user.timezone,
        totp_enabled=user.totp_enabled_at is not None,
    )


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(
    ctx: SessionContext = Depends(current_session), db: AsyncSession = Depends(get_db)
) -> list[SessionOut]:
    rows = await sessions.list_sessions(db, ctx.user.id)
    return [
        SessionOut(
            id=r.id,
            created_at=r.created_at,
            last_seen_at=r.last_seen_at,
            user_agent=r.user_agent,
            ip=r.ip,
            current=r.id == ctx.session.id,
        )
        for r in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(
    session_id: str,
    response: Response,
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> None:
    if not is_uuid(session_id) or not await sessions.revoke_user_session(db, ctx.user.id, session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    await db.commit()
    if session_id == ctx.session.id:
        sessions.clear_session_cookie(response)


@router.post("/totp/setup", response_model=TotpSetupResponse)
@limiter.limit(LOGIN_LIMIT)
async def totp_setup_start(
    request: Request,
    body: PasswordRequest,
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> TotpSetupResponse:
    if not await login_svc.check_reauth_password(
        db, ctx.user.id, body.password, clock.utcnow(), get_client_ip(request)
    ):
        await db.commit()
        raise HTTPException(status_code=401, detail=INVALID_CREDENTIALS)
    try:
        secret, uri = await totp_setup.begin_setup(db, ctx.user)
    except totp_setup.TotpSetupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="TOTP is not available on this server") from exc
    await db.commit()
    return TotpSetupResponse(secret=secret, otpauth_uri=uri)


@router.post("/totp/enable", response_model=TotpEnableResponse)
@limiter.limit(LOGIN_LIMIT)
async def totp_enable(
    request: Request,
    body: TotpEnableRequest,
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> TotpEnableResponse:
    try:
        codes = await totp_setup.enable(
            db, ctx.user, ctx.session, body.code, clock.utcnow(), get_client_ip(request)
        )
    except totp_setup.TotpSetupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if codes is None:
        await db.commit()  # keep the failure count and audit row
        raise HTTPException(status_code=401, detail=INVALID_CODE)
    await db.commit()
    return TotpEnableResponse(recovery_codes=codes)


@router.post("/totp/disable", status_code=204)
@limiter.limit(LOGIN_LIMIT)
async def totp_disable(
    request: Request,
    body: TotpDisableRequest,
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> None:
    now = clock.utcnow()
    ip = get_client_ip(request)
    user = ctx.user
    if user.totp_enabled_at is None:
        raise HTTPException(status_code=409, detail="TOTP is not enabled")
    ok = await login_svc.check_reauth_password(db, user.id, body.password, now, ip)
    ok = ok and await login_svc.verify_totp_checked(db, user.id, body.code, now, ip)
    if not ok:
        await db.commit()
        raise HTTPException(status_code=401, detail=INVALID_CREDENTIALS)
    await totp_setup.disable(db, user, ctx.session)
    await db.commit()


@router.post("/password", status_code=204)
@limiter.limit(LOGIN_LIMIT)
async def change_password(
    request: Request,
    response: Response,
    body: PasswordChangeRequest,
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Change the password of the signed-in account.

    Needs the current password (and a TOTP code when the account has TOTP), checked on the same
    locked, counted path as login: wrong answers count toward the lockout and a locked account
    refuses everything. The new password follows the same policy as `create-user` and
    `reset-password`. On success every OTHER session ends; this one stays signed in under a new
    token (the cookie is replaced, the old token stops working). Agent keys are not touched (sign
    out everywhere can revoke them)."""
    now = clock.utcnow()
    if not await login_svc.check_reauth(
        db, ctx.user, body.current_password, body.code, now, get_client_ip(request)
    ):
        await db.commit()  # keep the failure count, lock and audit row
        raise HTTPException(status_code=401, detail=INVALID_CREDENTIALS)
    try:
        check_password_strength(body.new_password, ctx.user.email)
    except AdminError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.new_password == body.current_password:
        raise HTTPException(status_code=422, detail="The new password must differ from the current one")
    token = await set_new_password(db, ctx.user, ctx.session, body.new_password)
    await audit.record(db, action="auth.password_changed", actor_kind=ActorKind.USER, user_id=ctx.user.id)
    await db.commit()
    sessions.set_session_cookie(response, token, sessions.cookie_max_age(ctx.session, now))


@router.post("/recovery-codes", response_model=TotpEnableResponse)
@limiter.limit(LOGIN_LIMIT)
async def regenerate_recovery_codes(
    request: Request,
    body: RecoveryCodesRequest,
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> TotpEnableResponse:
    """Replace all recovery codes with ten new ones; the old ones stop working at once and the
    new ones are in this answer only. Needs the password and a TOTP code (409 when TOTP is off)."""
    if ctx.user.totp_enabled_at is None:
        raise HTTPException(status_code=409, detail="TOTP is not enabled")
    if not await login_svc.check_reauth(
        db, ctx.user, body.password, body.code, clock.utcnow(), get_client_ip(request), require_totp=True
    ):
        await db.commit()
        raise HTTPException(status_code=401, detail=INVALID_CREDENTIALS)
    codes = await totp_setup.new_recovery_codes(db, ctx.user)
    await audit.record(db, action="auth.recovery_codes_new", actor_kind=ActorKind.USER, user_id=ctx.user.id)
    await db.commit()
    return TotpEnableResponse(recovery_codes=codes)
