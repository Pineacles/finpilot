"""User settings service: DB-first with env var fallback.

Naming note: the AI-categorization settings used to be named
`analysis_model`/`analysis_endpoint`/`analysis_auth_header`, a name that
predates this app dropping AI *stock* analysis and reads confusingly next to
"analysis" of transactions/stats. They're renamed to `ai_model`/`ai_endpoint`/
`ai_auth_header`. Likewise `anthropic_api_key` (Anthropic-only) is renamed to
`ai_api_key` (provider-agnostic: Anthropic, OpenAI-compatible, or custom).
The old keys are kept in SETTING_KEYS (so old writes still validate) and
LEGACY_ALIASES maps new -> old so reads transparently fall back to a value
stored under the old name, and `get_all_settings` migrates it to the new key
on first read (a plain key/value table needs no schema migration for a
rename like this).
"""

from decimal import Decimal, InvalidOperation

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings as env_settings
from app.core.crypto import decrypt_value, encrypt_value
from app.models.settings import UserSetting

# Setting keys and their env var fallbacks
SETTING_KEYS = {
    # AI categorization (current names)
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "ai_model": "ANALYSIS_MODEL",
    "ai_endpoint": None,
    "ai_auth_header": None,
    # Provider-agnostic AI categorization settings: bring-your-own-AI.
    # ai_provider: "" (infer from ai_endpoint/ai_api_key), "anthropic", "openai", "custom"
    "ai_enabled": None,  # "" or "1" = enabled, "0" = disabled
    "ai_provider": None,
    "ai_api_key": "ANTHROPIC_API_KEY",
    "ai_base_url": None,  # OpenAI-compatible base URL, e.g. http://localhost:11434/v1
    "ai_search_url": None,  # SearXNG base URL, e.g. http://172.17.0.1:8082 (no env fallback)
    # Deprecated aliases, kept so old reads/writes (and any external agent
    # still using the old names) keep working. New code should use the
    # ai_* keys above. See LEGACY_ALIASES / migrate_legacy_settings().
    "analysis_model": "ANALYSIS_MODEL",
    "analysis_endpoint": None,
    "analysis_auth_header": None,
    # Agent: can scrape banks, fetch data, run tasks
    "agent_endpoint": None,  # e.g. https://your-agent.example.com/api/finpilot
    "agent_auth_header": None,
    # Mail reader: any IMAP provider over TLS (docs/mail-reader.md)
    "mail_imap_host": None,
    "mail_imap_port": None,  # default 993
    "mail_username": None,
    "mail_password": None,  # secret: an app password
    "mail_folder": None,  # default INBOX
    "mail_poll_minutes": None,  # default 5, 0 = off
    "mail_sender_overrides": None,  # JSON: {"<connector code>": "sender, other.example", ...}
    "mail_trusted_authserv": None,  # authserv-id(s) of the mailbox provider, comma separated
    # Day of the month (1 to 28) from which a missing statement of the previous month is reminded; empty = 5.
    "statement_reminder_day": None,
    # Month tile (design 15): the day of the month money arrives (1 to 31; a weekend moves to the
    # Friday before, a short month clamps to its last day) and the monthly spending plan in the base
    # currency. Empty = not set up yet.
    "payday": None,
    "monthly_spending_plan": None,
    # Cash reserve goal: months of spending the bank cash should cover. Empty = 3.
    "cash_reserve_target_months": None,
    # Percent a card issuer adds on foreign purchases; used ONLY to estimate the amount of a live
    # notification in a foreign currency (the statement replaces it). Empty = 1.75.
    "fx_estimate_markup_percent": None,
    # Dashboard customization: JSON-encoded, read/written verbatim by the
    # frontend (this table is a plain string k/v store; no schema needed).
    "dashboard_layout": None,  # JSON: [{id, visible, order}] widget config
    # First-run guide on the Overview: "1" once the owner skipped it (it only shows without accounts).
    "onboarding_dismissed": None,
    "dismissed_recurring_suggestions": None,  # JSON: string[] of normalized merchant keys
    # Broker import: JSON {instrument key: {"ticker": ..., "manual": bool}}; the user's overrides for
    # instruments the exchange-suffix rule cannot map (services/portfolio/symbol_map.py).
    "portfolio_symbol_map": None,
}

# new key -> deprecated key it replaces
LEGACY_ALIASES = {
    "ai_model": "analysis_model",
    "ai_endpoint": "analysis_endpoint",
    "ai_auth_header": "analysis_auth_header",
    "ai_api_key": "anthropic_api_key",
}

# Keys that are never shown as their own group/field in the settings UI:
# they're superseded by their ai_* counterpart (still readable/writable for
# compatibility, just not enumerated).
DEPRECATED_KEYS = set(LEGACY_ALIASES.values())

# Secret keys: always stored encrypted at rest (see app.core.crypto) and never
# returned by the API. GET shows MASK when one is set and "" when not.
SECRET_KEYS = frozenset(
    {
        "mail_password",
        "ai_api_key",
        "anthropic_api_key",
        "ai_auth_header",
        "analysis_auth_header",
        "agent_auth_header",
    }
)

# Constant shown instead of a secret. Reveals nothing about the value.
MASK = "********"


MAX_SPENDING_PLAN = Decimal(10) ** 9


def planning_error(key: str, value: str) -> str | None:
    """Why `value` is not acceptable for `payday` or `monthly_spending_plan` (None when it is, or the
    key is another one). An empty value clears the setting."""
    text = value.strip()
    if key == "payday":
        if text and not (text.isascii() and text.isdigit() and 1 <= int(text) <= 31):
            return "payday must be a day of the month from 1 to 31 (or empty)."
    elif key == "monthly_spending_plan" and text:
        try:
            amount = Decimal(text)
        except InvalidOperation:
            return "monthly_spending_plan must be an amount such as 3200 or 3200.50 (or empty)."
        if (
            not amount.is_finite()
            or amount < 0
            or amount > MAX_SPENDING_PLAN
            or amount != amount.quantize(Decimal("0.01"))
        ):
            return "monthly_spending_plan must be zero or more, with at most two decimals."
    return None


def is_secret(key: str) -> bool:
    return key in SECRET_KEYS


def _enc(key: str, value: str) -> str:
    return encrypt_value(value) if is_secret(key) else value


def _dec(key: str, value: str) -> str:
    return decrypt_value(value) if is_secret(key) else value


def is_unchanged_secret(key: str, value: str | None) -> bool:
    """True for a write that means "leave this secret as it is": the mask or an empty value."""
    return is_secret(key) and value in (MASK, "", None)


# Keys that should NEVER be returned in any API response, even masked.
# Internal state (verifiers, short-lived tokens) that the UI never needs goes here.
HIDDEN_KEYS: set[str] = set()


# A stored secret is bound to the destination it was entered for. When the destination changes,
# the secret is cleared unless a new one comes in the same request, so a saved mailbox password
# or AI key can never be sent to a host the owner (or a hijacked session) types in afterwards.
DESTINATION_BOUND_SECRETS: dict[str, tuple[str, ...]] = {
    "mail_password": ("mail_imap_host", "mail_imap_port", "mail_username"),
    "ai_api_key": ("ai_base_url", "ai_endpoint", "analysis_endpoint", "ai_provider"),
    "anthropic_api_key": ("ai_base_url", "ai_endpoint", "analysis_endpoint", "ai_provider"),
    "ai_auth_header": ("ai_endpoint", "analysis_endpoint", "ai_base_url", "ai_provider"),
    "analysis_auth_header": ("ai_endpoint", "analysis_endpoint", "ai_base_url", "ai_provider"),
    "agent_auth_header": ("agent_endpoint",),
}


async def secrets_to_clear(db: AsyncSession, user_id: str, updates: dict[str, str]) -> list[str]:
    """Stored secrets whose destination `updates` changes and that `updates` does not replace.

    `updates` already has "leave unchanged" secret writes (mask, empty) filtered out, so a secret
    still present in it is a replacement and stays."""
    clear: list[str] = []
    for secret, destinations in DESTINATION_BOUND_SECRETS.items():
        if secret in updates:
            continue
        changed = False
        for key in destinations:
            if key not in updates:
                continue
            current = (await _stored(db, user_id, key)).strip()
            if updates[key].strip() != current:
                changed = True
                break
        if changed and await _stored(db, user_id, secret):
            clear.append(secret)
    return clear


async def _stored(db: AsyncSession, user_id: str, key: str) -> str:
    """The value stored in the database for one key (no legacy or environment fallback)."""
    row = (
        await db.execute(
            select(UserSetting).where(and_(UserSetting.user_id == user_id, UserSetting.key == key))
        )
    ).scalar_one_or_none()
    return _dec(key, row.value) if row and row.value else ""


async def get_setting(db: AsyncSession, user_id: str, key: str, *, env_fallback: bool = True) -> str:
    """Get a setting value. DB first, then legacy-key fallback, then env var (unless disabled)."""
    result = await db.execute(
        select(UserSetting).where(and_(UserSetting.user_id == user_id, UserSetting.key == key))
    )
    setting = result.scalar_one_or_none()
    if setting and setting.value:
        return _dec(key, setting.value)

    # Legacy-key fallback (e.g. "ai_model" falls back to "analysis_model")
    legacy_key = LEGACY_ALIASES.get(key)
    if legacy_key:
        legacy_result = await db.execute(
            select(UserSetting).where(and_(UserSetting.user_id == user_id, UserSetting.key == legacy_key))
        )
        legacy_setting = legacy_result.scalar_one_or_none()
        if legacy_setting and legacy_setting.value:
            return _dec(legacy_key, legacy_setting.value)

    # Env var fallback
    env_key = SETTING_KEYS.get(key)
    if env_key and env_fallback:
        return getattr(env_settings, env_key, "")
    return ""


async def get_all_settings(db: AsyncSession, user_id: str) -> dict[str, str]:
    """Get all settings for a user, merged with env fallbacks.

    Hidden keys (internal token/verifier state) are stripped entirely.
    Deprecated keys (old ai_* names) are not enumerated on their own; their
    value is folded into the new key instead. Sensitive keys are masked.
    Values still stored under an old key are migrated (copied) to the new key
    so subsequent reads/writes stay on the new name.
    """
    result = await db.execute(select(UserSetting).where(UserSetting.user_id == user_id))
    db_settings = {s.key: _dec(s.key, s.value) for s in result.scalars().all()}

    await _migrate_legacy_settings(db, user_id, db_settings)

    merged = {}
    for key, env_key in SETTING_KEYS.items():
        if key in HIDDEN_KEYS or key in DEPRECATED_KEYS:
            continue
        value = db_settings.get(key, "")
        if not value and env_key:
            value = getattr(env_settings, env_key, "")
        if is_secret(key):
            merged[key] = MASK if value else ""
        else:
            merged[key] = value
    return merged


async def _migrate_legacy_settings(db: AsyncSession, user_id: str, db_settings: dict[str, str]) -> None:
    """Copy any value still stored under a deprecated key to its new key.

    No-op if the new key already has a value, or the old key has none.
    """
    migrated = False
    for new_key, legacy_key in LEGACY_ALIASES.items():
        legacy_value = db_settings.get(legacy_key)
        if legacy_value and not db_settings.get(new_key):
            await set_setting(db, user_id, new_key, legacy_value)
            db_settings[new_key] = legacy_value
            migrated = True
    # set_setting already commits per key; nothing more to do here.
    _ = migrated


async def set_setting(db: AsyncSession, user_id: str, key: str, value: str) -> None:
    """Set a setting value in DB."""
    if key not in SETTING_KEYS:
        raise ValueError(f"Unknown setting key: {key}")

    result = await db.execute(
        select(UserSetting).where(and_(UserSetting.user_id == user_id, UserSetting.key == key))
    )
    existing = result.scalar_one_or_none()
    value = _enc(key, value)
    if existing:
        existing.value = value
    else:
        db.add(UserSetting(user_id=user_id, key=key, value=value, is_secret=is_secret(key)))
    await db.commit()


async def set_many(db: AsyncSession, user_id: str, settings: dict[str, str]) -> None:
    """Set multiple settings at once. A secret sent as the mask or empty is left unchanged."""
    for key, value in settings.items():
        if key in SETTING_KEYS and value is not None and not is_unchanged_secret(key, value):
            await set_setting(db, user_id, key, value)


async def set_many_atomic(db: AsyncSession, user_id: str, settings: dict[str, str]) -> None:
    """Upsert many settings in a single transaction: commits once at the end.

    Use this when multiple keys must move together (e.g. an access+refresh+expiry
    triple after an OAuth token exchange). A crash before the commit leaves the
    DB in its pre-call state.
    """
    unknown = [k for k in settings if k not in SETTING_KEYS]
    if unknown:
        raise ValueError(f"Unknown setting keys: {unknown}")

    existing = await db.execute(
        select(UserSetting).where(
            and_(UserSetting.user_id == user_id, UserSetting.key.in_(list(settings.keys())))
        )
    )
    by_key = {s.key: s for s in existing.scalars().all()}
    for key, value in settings.items():
        if value is None:
            continue
        value = _enc(key, value)
        if key in by_key:
            by_key[key].value = value
        else:
            db.add(UserSetting(user_id=user_id, key=key, value=value, is_secret=is_secret(key)))
    await db.commit()


async def delete_keys(db: AsyncSession, user_id: str, keys: list[str]) -> None:
    """Delete the given settings for a user. Used by disconnect flows."""
    if not keys:
        return
    result = await db.execute(
        select(UserSetting).where(and_(UserSetting.user_id == user_id, UserSetting.key.in_(keys)))
    )
    for setting in result.scalars().all():
        await db.delete(setting)
    await db.commit()
