import logging
import time
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.mail import config as mail_config
from app.models.user import User
from app.schemas.user_settings import (
    AiTestResponse,
    SettingsGetResponse,
    SettingsUpdate,
    SettingsUpdateResponse,
)
from app.services import review
from app.services.ai_categorize import (
    _build_category_tree_prompt,
    _build_prompt,
    _call_ai,
    _parse_ai_results,
    load_ai_config,
)
from app.services.settings import (
    HIDDEN_KEYS,
    SETTING_KEYS,
    delete_keys,
    get_all_settings,
    is_unchanged_secret,
    planning_error,
    secrets_to_clear,
    set_many,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])

AI_PROVIDERS = {"", "anthropic", "openai", "custom"}
AI_ENABLED_VALUES = {"", "0", "1"}

# Fixed sample transactions for POST /api/settings/ai/test: exercises a real
# call to the configured backend without touching the user's own data.
_AI_TEST_TRANSACTIONS = [
    {"id": "sample-1", "merchant": "Migros Zuerich", "amount": -23.50, "description": "Migros Zuerich"},
    {"id": "sample-2", "merchant": "SBB EasyRide", "amount": -8.40, "description": "SBB EasyRide"},
]


def _validate_url_setting(value: str, field_name: str) -> None:
    """Reject a non-empty setting that isn't a valid http(s) URL."""
    if not value:
        return
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(status_code=400, detail=f"{field_name}: must be a valid http:// or https:// URL")


@router.get("", response_model=SettingsGetResponse)
async def get_settings(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    all_settings = await get_all_settings(db, user.id)
    return {
        "settings": all_settings,
        "groups": {
            "agent": {
                "label": "Agent",
                "keys": ["agent_endpoint", "agent_auth_header"],
            },
            "planning": {
                "label": "Month planning",
                "keys": ["payday", "monthly_spending_plan"],
            },
            "mail": {
                "label": "Mail (Bank Notifications)",
                "keys": [
                    "mail_imap_host",
                    "mail_imap_port",
                    "mail_username",
                    "mail_password",
                    "mail_folder",
                    "mail_sender_overrides",
                    "mail_trusted_authserv",
                    "mail_poll_minutes",
                ],
            },
        },
    }


@router.put("", response_model=SettingsUpdateResponse)
async def update_settings(
    body: SettingsUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Filter out unknown keys and internal state (tokens, verifiers)
    valid = {
        k: v
        for k, v in body.settings.items()
        if k in SETTING_KEYS and k not in HIDDEN_KEYS and not is_unchanged_secret(k, v)
    }
    if "ai_provider" in valid and valid["ai_provider"] not in AI_PROVIDERS:
        raise HTTPException(
            status_code=400, detail="ai_provider must be one of '', 'anthropic', 'openai', 'custom'."
        )
    if "ai_enabled" in valid and valid["ai_enabled"] not in AI_ENABLED_VALUES:
        raise HTTPException(status_code=400, detail="ai_enabled must be '', '0', or '1'.")
    if "statement_reminder_day" in valid and not review.valid_reminder_day(valid["statement_reminder_day"]):
        raise HTTPException(
            status_code=400, detail="statement_reminder_day must be a day from 1 to 28 (or empty)."
        )
    for key in ("payday", "monthly_spending_plan"):
        if key in valid and (problem := planning_error(key, valid[key])):
            raise HTTPException(status_code=400, detail=problem)
    if "ai_base_url" in valid:
        _validate_url_setting(valid["ai_base_url"], "ai_base_url")
    if "ai_endpoint" in valid:
        _validate_url_setting(valid["ai_endpoint"], "ai_endpoint")
    if "ai_search_url" in valid:
        _validate_url_setting(valid["ai_search_url"], "ai_search_url")
    try:
        mail_config.validate_updates(valid)
    except mail_config.MailConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    cleared = await secrets_to_clear(db, user.id, valid)
    if cleared:
        await delete_keys(db, user.id, cleared)
    await set_many(db, user.id, valid)
    return {"status": "ok", "updated": list(valid.keys()), "cleared": cleared}


@router.delete("/{key}", response_model=SettingsUpdateResponse)
async def clear_setting(
    key: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Clear one setting (the way to remove a secret, since an empty or masked PUT means no change)."""
    if key not in SETTING_KEYS or key in HIDDEN_KEYS:
        raise HTTPException(status_code=404, detail="Unknown setting")
    await delete_keys(db, user.id, [key])
    return {"status": "ok", "updated": [key]}


@router.post("/ai/test", response_model=AiTestResponse)
async def test_ai(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run one live call against the user's configured AI backend using two
    hardcoded sample transactions. Read-only: never writes to the DB.
    """
    config = await load_ai_config(db, user.id)
    if not config.enabled:
        return {
            "ok": False,
            "provider": config.provider,
            "model": config.model,
            "latency_ms": 0,
            "error": "AI categorization is disabled or not configured. Set an API key or endpoint in Settings and enable it.",
            "results": [],
        }

    cat_tree_prompt, categories = await _build_category_tree_prompt(db, user.id)
    prompt = _build_prompt(cat_tree_prompt, _AI_TEST_TRANSACTIONS)

    start = time.monotonic()
    chunk_results, error = await _call_ai(config, prompt, _AI_TEST_TRANSACTIONS)
    latency_ms = int((time.monotonic() - start) * 1000)

    mapped = _parse_ai_results(chunk_results, _AI_TEST_TRANSACTIONS, categories)
    results = [
        {"merchant": txn["merchant"], "category": r["category_name"], "confidence": r["confidence"]}
        for txn, r in zip(_AI_TEST_TRANSACTIONS, mapped)
    ]
    matched = sum(1 for r in mapped if r["category_id"])

    return {
        "ok": error is None and matched > 0,
        "provider": config.provider,
        "model": config.model,
        "latency_ms": latency_ms,
        "error": error,
        "results": results,
    }
