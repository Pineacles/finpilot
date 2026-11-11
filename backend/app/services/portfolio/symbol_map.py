"""The user's own broker-symbol overrides, kept as JSON in the `portfolio_symbol_map` setting.

There is no table for them: `symbol_classifications` maps a ticker to an asset type, not one
identifier to another, so the overrides live in user settings (a plain key/value row).
"""

import json
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.settings import UserSetting
from app.services.market.symbols import SymbolOverride, override_key
from app.services.market.yahoo import is_valid_ticker

SETTING_KEY = "portfolio_symbol_map"
MAX_OVERRIDES = 1000
MAX_KEY_CHARS = 64


def parse_overrides(raw: str | dict[str, Any] | None) -> dict[str, SymbolOverride]:
    """Validate {key: "TICKER" | {"ticker": ..., "manual": bool}}; ValueError when malformed."""
    if raw is None or raw == "":
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError as exc:
        raise ValueError("overrides must be a JSON object") from exc
    if not isinstance(data, dict) or len(data) > MAX_OVERRIDES:
        raise ValueError(f"overrides must be a JSON object of at most {MAX_OVERRIDES} entries")
    out: dict[str, SymbolOverride] = {}
    for key, value in data.items():
        spec = {"ticker": value} if isinstance(value, str) else value
        if not isinstance(key, str) or not isinstance(spec, dict) or not isinstance(spec.get("ticker"), str):
            raise ValueError("each override needs a ticker")
        norm = override_key(key, None)
        ticker = spec["ticker"].strip().upper()
        if not norm or len(norm) > MAX_KEY_CHARS or not is_valid_ticker(ticker):
            raise ValueError(f"invalid override for {key[:20]!r}")
        out[norm] = SymbolOverride(ticker=ticker, manual=bool(spec.get("manual", False)))
    return out


async def _row(db: AsyncSession, user_id: str) -> UserSetting | None:
    return (
        await db.execute(
            select(UserSetting).where(and_(UserSetting.user_id == user_id, UserSetting.key == SETTING_KEY))
        )
    ).scalar_one_or_none()


async def load_overrides(db: AsyncSession, user_id: str) -> dict[str, SymbolOverride]:
    row = await _row(db, user_id)
    if row is None or not row.value:
        return {}
    try:
        return parse_overrides(row.value)
    except ValueError:
        return {}  # a damaged value must not block imports; the user can save a new map


async def save_overrides(
    db: AsyncSession, user_id: str, overrides: dict[str, SymbolOverride], *, replace: bool = False
) -> dict[str, SymbolOverride]:
    """Merge into (or, with `replace`, overwrite) the stored map; flushed, not committed."""
    merged = overrides if replace else {**await load_overrides(db, user_id), **overrides}
    if len(merged) > MAX_OVERRIDES:
        raise ValueError(f"at most {MAX_OVERRIDES} overrides")
    value = json.dumps({k: v.model_dump() for k, v in sorted(merged.items())})
    row = await _row(db, user_id)
    if row is None:
        db.add(UserSetting(user_id=user_id, key=SETTING_KEY, value=value, is_secret=False))
    else:
        row.value = value
    await db.flush()
    return merged
