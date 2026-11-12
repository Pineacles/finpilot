"""Optional bring-your-own-AI categorization of rows the rule chain could not place.

Off unless the user configured a backend in Settings (`load_ai_config`). The model's answer is
untrusted: results are only ever applied to rows of the calling user that the caller listed, and
only to categories that belong to that user (`apply_results`). Outbound URLs of the OpenAI-style,
custom and search backends go through `url_guard`.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import anthropic
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings as env_settings
from app.core.money import default_currency
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services import outbound
from app.services.settings import get_setting
from app.services.url_guard import UnsafeURLError

logger = logging.getLogger(__name__)

CHUNK_SIZE = 20  # Max merchants per AI call
DEFAULT_AI_MODEL = "claude-haiku-4-5-20251001"
ANTHROPIC_API_URL = "https://api.anthropic.com"


@dataclass
class AiConfig:
    """Resolved, per-user AI backend configuration for one categorization run."""

    enabled: bool
    provider: str  # "anthropic" | "openai" | "custom"
    api_key: str
    model: str
    endpoint: str  # custom provider only
    auth_header: str  # custom provider only
    base_url: str  # openai provider only
    # Optional SearXNG instance used to enrich unknown merchants with a web
    # search snippet. Doesn't affect enabled/usability: purely additive.
    search_url: str = ""


async def load_ai_config(db: AsyncSession, user_id: str) -> AiConfig:
    """Load the user's AI settings once and resolve them into an AiConfig.

    Provider inference when ai_provider is unset: "custom" if ai_endpoint is
    set, else "anthropic". A provider is usable only when the setting it
    needs is present (custom: endpoint, anthropic: api key, openai: base
    url); ai_enabled="0" disables regardless of usability.
    """
    ai_enabled = await get_setting(db, user_id, "ai_enabled")
    provider = await get_setting(db, user_id, "ai_provider")
    api_key = await get_setting(db, user_id, "ai_api_key", env_fallback=False)
    model = await get_setting(db, user_id, "ai_model") or DEFAULT_AI_MODEL
    endpoint = await get_setting(db, user_id, "ai_endpoint")
    auth_header = await get_setting(db, user_id, "ai_auth_header")
    base_url = await get_setting(db, user_id, "ai_base_url")
    search_url = await get_setting(db, user_id, "ai_search_url")

    if not provider:
        provider = "custom" if endpoint else "anthropic"

    if provider == "anthropic" and not api_key:
        # The server's own ANTHROPIC_API_KEY belongs to the official API only: it is never
        # offered to an OpenAI-style base URL or a custom endpoint the user typed in.
        api_key = env_settings.ANTHROPIC_API_KEY

    if provider == "custom":
        usable = bool(endpoint)
    elif provider == "openai":
        usable = bool(base_url)
    else:  # anthropic
        usable = bool(api_key)

    enabled = ai_enabled != "0" and usable

    return AiConfig(
        enabled=enabled,
        provider=provider,
        api_key=api_key,
        model=model,
        endpoint=endpoint,
        auth_header=auth_header,
        base_url=base_url,
        search_url=search_url,
    )


async def _build_category_tree_prompt(db: AsyncSession, user_id: str) -> tuple[str, dict[str, str]]:
    """Build category list for AI prompt showing parent > sub hierarchy.

    Returns (prompt_text, name_to_id_map).
    """
    result = await db.execute(select(Category).where(Category.user_id == user_id))
    all_cats = result.scalars().all()
    cat_map = {c.name: c.id for c in all_cats}

    # Build tree structure
    parents = [c for c in all_cats if c.parent_id is None]
    children: dict[str, list[Category]] = {}
    for c in all_cats:
        if c.parent_id:
            children.setdefault(c.parent_id, []).append(c)

    lines = []
    for p in sorted(parents, key=lambda x: x.name):
        kids = children.get(p.id, [])
        if kids:
            kid_names = ", ".join(sorted(k.name for k in kids))
            lines.append(f"{p.name} ({kid_names})")
        else:
            lines.append(p.name)

    return "\n".join(lines), cat_map


async def _search_merchant_context(search_url: str, merchants: list[str]) -> dict[str, str]:
    """Look up unknown merchants against a local SearXNG instance so a small
    model has real context instead of guessing from the name alone.

    One GET {search_url}/search per unique merchant, run concurrently on a
    shared client. Best-effort: any failure for a merchant (network,
    non-200, bad JSON, empty results) simply omits that merchant from the
    result, never raises, and logs at most one warning per failing call.
    """
    unique_merchants = list(dict.fromkeys(merchants))  # de-dup, keep order
    if not unique_merchants:
        return {}

    base = search_url.rstrip("/")
    contexts: dict[str, str] = {}

    async def _lookup(merchant: str) -> None:
        try:
            data = await outbound.request_json(
                "GET",
                f"{base}/search",
                field="ai_search_url",
                params={"q": merchant, "format": "json"},
                deadline=5,
            )
            results = data.get("results") or [] if isinstance(data, dict) else []
            if not results:
                return
            lines = [f"{(r.get('title') or '')[:160]}: {(r.get('content') or '')[:160]}" for r in results[:2]]
            contexts[merchant] = " | ".join(lines)
        except UnsafeURLError:
            logger.warning("SearXNG lookup skipped: the search URL is not allowed")
        except Exception as e:
            logger.warning("SearXNG lookup failed (%s)", type(e).__name__)

    await asyncio.gather(*(_lookup(m) for m in unique_merchants))

    return contexts


def _build_prompt(
    cat_tree_prompt: str,
    chunk: list[dict],
    custom_rules: str | None = None,
    merchant_context: dict[str, str] | None = None,
) -> str:
    """Build the categorization prompt for one chunk of transactions.

    Shared by batch_categorize_with_ai and the settings "test AI" endpoint
    so both send the model the exact same instructions. custom_rules is an
    optional per-request instruction block (the transactions page lets the
    user steer a one-off AI categorization run); it takes priority over the
    built-in rules.
    """
    txn_lines = "\n".join(
        f"{i + 1}. {t['merchant']} | {t.get('currency') or default_currency()} {t['amount']}"
        for i, t in enumerate(chunk)
    )

    custom_block = (
        f"\nUser rules (follow these with priority over the rules below):\n{custom_rules}\n"
        if custom_rules
        else ""
    )

    context_lines = [
        f"- {t['merchant']}: {merchant_context[t['merchant']]}"
        for t in chunk
        if merchant_context and merchant_context.get(t["merchant"])
    ]
    context_block = (
        f"\nMerchant context from web search:\n{chr(10).join(context_lines)}\n" if context_lines else ""
    )

    return f"""Categorize these Swiss bank transactions. Use the MOST SPECIFIC subcategory.
{custom_block}

Category hierarchy (Parent > Subcategories):
{cat_tree_prompt}

Transactions:
{txn_lines}
{context_block}
Return ONLY a JSON array, one object per transaction, \"n\" is the transaction's number above:
[{{"n":1,"m":"merchant","c":"SUBCATEGORY name","s":0.9}}]

Rules:
- c MUST be a SUBCATEGORY name whenever the parent has subcategories (the names in parentheses above); a parent name is only valid when it has no subcategories listed
- s = confidence 0.0-1.0: use LOW confidence when you're guessing from the merchant name alone, and HIGH confidence only when you're certain or the web search context above confirms the category
- Person names (first+last name only) = Transfer
- Food delivery apps = Delivery
- Restaurants / cafes = Restaurants or Cafe & Snacks
- Digital subscriptions (Netflix, Spotify, OpenAI, YouTube, gaming subs) = Subscriptions
- Video games / gaming platforms = Gaming
- Supermarkets = Supermarket, convenience stores = Convenience
- Online stores (Amazon, BRACK, Galaxus) = Online Shopping
- Government offices / Strassenverkehrsamt / fines = Government Fees
- Bank fees / Setgebuehr / card fees = Bank Fees
- Health insurance (Concordia, CSS, Helsana) = Insurance
- University / school = Tuition
- Fuel stations (Shell, BP, Migrol, Tankomat) = Fuel
- Parking (Parkingpay) = Parking
- Car maintenance / garage = Maintenance
- Train / bus = Public Transport
JSON only, no explanation."""


def _confidence(raw: Any) -> float:
    """A confidence from a model answer: a real number clamped to 0..1, else 0.5 (unknown)."""
    if isinstance(raw, bool) or not isinstance(raw, int | float) or raw != raw:
        return 0.5
    return min(max(float(raw), 0.0), 1.0)


def _parse_ai_results(
    chunk_results: list[Any], chunk: list[dict[str, Any]], categories: dict[str, str]
) -> list[dict[str, Any]]:
    """Map the model's answer items onto the chunk's transactions, by the number `n` the prompt
    gave each one (by position only when no item carries a number). Items that are not objects,
    carry an unknown number or a non-text category are ignored; confidences are clamped to 0..1."""
    items = [r for r in chunk_results if isinstance(r, dict)]
    numbered = any(isinstance(r.get("n"), int) and not isinstance(r.get("n"), bool) for r in items)
    answers: dict[int, dict[str, Any]] = {}
    if numbered:
        for r in items:
            n = r.get("n")
            if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= len(chunk):
                answers.setdefault(n - 1, r)
    else:
        answers = {i: r for i, r in enumerate(items[: len(chunk)])}
    results = []
    for i, txn in enumerate(chunk):
        found = answers.get(i)
        cat_name = (found.get("c") or found.get("category") or "Other") if found else "Other"
        if not isinstance(cat_name, str):
            cat_name = "Other"
        confidence_raw = (
            (found.get("s") if found.get("s") is not None else found.get("confidence")) if found else None
        )
        results.append(
            {
                "id": txn["id"],
                "category_id": categories.get(cat_name) if found else None,
                "category_name": cat_name,
                "confidence": _confidence(confidence_raw) if found else 0.0,
            }
        )
    return results


async def batch_categorize_with_ai(
    db: AsyncSession,
    user_id: str,
    transactions: list[dict],
    custom_rules: str | None = None,
) -> tuple[list[dict], list[str]]:
    """Batch categorize using AI. Sends in chunks of CHUNK_SIZE.

    transactions: [{"id": ..., "description": ..., "amount": ..., "merchant": ...}]
    custom_rules: optional per-request user instructions, see _build_prompt.
    Returns: (results, errors).
    results: [{"id": ..., "category_id": ..., "category_name": ..., "confidence": ...}]
    errors: one human-readable message per chunk that failed to call the AI backend.
    """
    if not transactions:
        return [], []
    # Amounts travel as strings: a Decimal is not JSON, and the model needs no more than the text.
    transactions = [{**t, "amount": str(t.get("amount", ""))} for t in transactions]

    config = await load_ai_config(db, user_id)
    if not config.enabled:
        logger.warning("AI categorization disabled or not configured for user %s", user_id[:8])
        return [], ["AI categorization disabled or not configured"]

    cat_tree_prompt, categories = await _build_category_tree_prompt(db, user_id)

    all_results: list[dict] = []
    errors: list[str] = []
    for chunk_start in range(0, len(transactions), CHUNK_SIZE):
        chunk = transactions[chunk_start : chunk_start + CHUNK_SIZE]
        chunk_num = chunk_start // CHUNK_SIZE + 1
        total_chunks = (len(transactions) + CHUNK_SIZE - 1) // CHUNK_SIZE
        logger.info("AI categorize chunk %d/%d (%d merchants)", chunk_num, total_chunks, len(chunk))

        merchant_context = None
        if config.search_url:
            merchant_context = await _search_merchant_context(
                config.search_url, [t["merchant"] for t in chunk]
            )

        prompt = _build_prompt(cat_tree_prompt, chunk, custom_rules, merchant_context)
        chunk_results, error = await _call_ai(config, prompt, chunk)
        if error:
            errors.append(error)

        all_results.extend(_parse_ai_results(chunk_results, chunk, categories))

    return all_results, errors


async def _call_ai(
    config: AiConfig,
    prompt: str,
    transactions: list[dict],
) -> tuple[list[dict], str | None]:
    """Call the configured AI provider and parse its response.

    Returns (results, error). On failure results is [] and error is a short
    human-readable message identifying the provider and the cause.
    """
    try:
        if config.provider == "anthropic":
            ai_client = anthropic.AsyncAnthropic(
                api_key=config.api_key, base_url=ANTHROPIC_API_URL, timeout=60.0
            )
            response = await ai_client.messages.create(
                model=config.model,
                max_tokens=2048,
                messages=[{"role": "user", "content": prompt}],
            )
            text = str(getattr(response.content[0], "text", "")).strip()
            return _parse_json_text(text), None

        if config.provider == "openai":
            headers: dict[str, str] = {}
            if config.api_key:
                headers["Authorization"] = f"Bearer {config.api_key}"
            data = await outbound.request_json(
                "POST",
                f"{config.base_url.rstrip('/')}/chat/completions",
                field="ai_base_url",
                headers=headers,
                json_body={
                    "model": config.model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0,
                },
            )
            content = data["choices"][0]["message"]["content"]
            return _parse_json_text(content), None

        # custom
        headers = {"Content-Type": "application/json"}
        if config.auth_header:
            headers["Authorization"] = config.auth_header
        result_data = await outbound.request_json(
            "POST",
            config.endpoint,
            field="ai_endpoint",
            headers=headers,
            json_body={
                "analysis_type": "categorize",
                "model": config.model,
                "system_prompt": "You are a Swiss personal finance assistant. Return ONLY valid JSON.",
                "user_prompt": prompt,
                "transactions": transactions,
            },
        )
        return _parse_ai_response(result_data), None
    except outbound.OutboundStatusError as e:
        logger.error("AI categorization chunk failed: %s endpoint answered %s", config.provider, e.status)
        return [], f"{config.provider} endpoint returned HTTP {e.status}"
    except UnsafeURLError as e:
        # The message names the setting and the rule, never a response.
        logger.error("AI categorization chunk refused: %s", e)
        return [], f"{config.provider} call refused: {e}"
    except Exception as e:
        # Only the class of the failure: provider and model output must not reach the log.
        logger.error("AI categorization chunk failed: %s", type(e).__name__)
        return [], f"{config.provider} call failed ({type(e).__name__})"


def _parse_ai_response(result_data: dict | list) -> list[dict]:
    """Parse various AI response formats into a list of dicts."""
    if isinstance(result_data, list):
        return result_data

    for key in ("content", "text", "results"):
        if key not in result_data:
            continue
        val = result_data[key]
        if isinstance(val, list):
            return val
        if isinstance(val, str):
            return _parse_json_text(val)
        if isinstance(val, dict):
            return [val]

    logger.warning("Could not parse the AI response (%d keys)", len(result_data))
    return []


def _parse_json_text(text: str) -> list[dict]:
    """Parse JSON from text that may be wrapped in markdown code blocks."""
    text = text.strip()
    if not text:
        return []
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    try:
        result = json.loads(text)
        return result if isinstance(result, list) else [result]
    except json.JSONDecodeError as e:
        logger.error("Failed to parse AI JSON (%d characters, at position %d)", len(text), e.pos)
        return []


MIN_IMPORT_CONFIDENCE = 0.6


PROTECTED_CATEGORY_SOURCES = ("user", "agent")


async def apply_results(
    db: AsyncSession,
    user_id: str,
    results: Iterable[Mapping[str, Any]],
    *,
    allowed_ids: Iterable[str] | None = None,
    min_confidence: float = 0.0,
    only_uncategorized: bool = False,
) -> list[str]:
    """Write AI category answers onto transactions; returns the ids that changed.

    The answer is untrusted: a row is only touched when it belongs to `user_id` (and is in
    `allowed_ids` when given), and a category only when it belongs to `user_id`. An existing
    subcategory is never replaced by its own parent, which models sometimes answer with.

    Each write is ONE conditional UPDATE that looks at the row as it is when the statement runs
    (an AI call takes seconds, the row may have changed meanwhile, and a session keeps stale copies):
    a void or deleted row, or a category a user or an agent set, is never touched, and with
    `only_uncategorized` (the import step) neither is a row that already has a category.
    """
    allowed = set(allowed_ids) if allowed_ids is not None else None
    cats = (
        await db.execute(select(Category.id, Category.parent_id).where(Category.user_id == user_id))
    ).all()
    parent_of = {cid: parent for cid, parent in cats}
    changed: list[str] = []
    for result in results:
        if not isinstance(result, Mapping):
            continue
        txn_id = result.get("id")
        cat_id = result.get("category_id")
        confidence = _confidence(result.get("confidence")) if result.get("confidence") is not None else 0.0
        if not isinstance(txn_id, str) or cat_id not in parent_of or confidence < min_confidence:
            continue
        if allowed is not None and txn_id not in allowed:
            continue
        conditions = [
            Transaction.id == txn_id,
            Transaction.user_id == user_id,
            Transaction.status != "void",
            func.coalesce(Transaction.category_source, "").not_in(PROTECTED_CATEGORY_SOURCES),
        ]
        if only_uncategorized:
            conditions.append(Transaction.category_id.is_(None))
        else:
            children = [cid for cid, parent in parent_of.items() if parent == cat_id]
            if children:
                conditions.append(
                    or_(Transaction.category_id.is_(None), Transaction.category_id.not_in(children))
                )
        result_row = await db.execute(
            update(Transaction)
            .where(*conditions)
            .values(
                category_id=cat_id,
                category_source="ai",
                category_confidence=Decimal(str(round(min(max(confidence, 0.0), 1.0), 3))),
            )
            .execution_options(synchronize_session=False)
        )
        if result_row.rowcount:
            changed.append(txn_id)
    if changed:  # copies of these rows the session already holds must show what the UPDATE wrote
        await db.execute(
            select(Transaction).where(Transaction.id.in_(changed)).execution_options(populate_existing=True)
        )
    return changed


async def categorize_by_ids(
    db: AsyncSession, user_id: str, transaction_ids: list[str], custom_prompt: str | None = None
) -> dict[str, Any]:
    """Send the caller's own transactions to their configured AI backend and store the answers that
    are safe to apply. The backend (provider/model/endpoint) comes from Settings > AI; `custom_prompt`
    only adds per-request instructions. Foreign ids raise `NotOwnedError`; no valid row is `Invalid`."""
    from app.core.errors import Invalid
    from app.services.ownership import get_owned_many

    owned = await get_owned_many(db, Transaction, user_id, transaction_ids)
    txns = [
        {
            "id": txn.id,
            "description": txn.notes or txn.merchant,
            "amount": txn.amount,
            "merchant": txn.merchant,
        }
        for txn in owned
    ]
    if not txns:
        raise Invalid("No valid transactions found")
    results, _ai_errors = await batch_categorize_with_ai(db, user_id, txns, custom_rules=custom_prompt)
    # The model's answer is untrusted: only the caller's own rows and categories are written, and
    # a subcategory is never replaced by its own parent.
    applied = len(await apply_results(db, user_id, results, allowed_ids=[str(t["id"]) for t in txns]))
    await db.commit()
    return {"status": "ok", "sent": len(txns), "categorized": applied, "results": results}
