"""Optional AI categorization: config resolution, provider dispatch, prompts, search context.

Hermetic: no network, the SSRF guard's DNS lookup is skipped and transports are faked.
"""

from __future__ import annotations

import httpx
import pytest

# Captured before any test monkeypatches ai_categorize.httpx.AsyncClient (the same module-level
# attribute this file's `httpx` sees): the mock-transport factories need the *real* class.
_RealAsyncClient = httpx.AsyncClient

from app.services import ai_categorize
from app.services.ai_categorize import batch_categorize_with_ai
from app.services.url_guard import assert_public_http_url as _real_guard


@pytest.fixture(autouse=True)
def _no_dns_in_url_guard(monkeypatch):
    """The SSRF guard resolves hostnames; these tests use fake hosts and a mocked transport, so skip
    the DNS lookup (the guard itself is tested in test_security_hardening.py)."""

    async def _ok(url, *, field):
        return None

    monkeypatch.setattr(ai_categorize, "assert_public_http_url", _ok)


async def test_batch_categorize_with_ai_short_circuits_without_backend(db, user_id, monkeypatch):
    """No ai_endpoint / ai_api_key configured -> early return before any
    network call. Proves the function never reaches _call_ai when no AI
    backend is configured, regardless of the real environment's settings."""

    async def _no_setting(db_arg, user_id_arg, key):
        return None

    async def _must_not_be_called(*args, **kwargs):
        raise AssertionError("should not be called")

    monkeypatch.setattr(ai_categorize, "get_setting", _no_setting)
    monkeypatch.setattr(ai_categorize, "_call_ai", _must_not_be_called)

    results, errors = await batch_categorize_with_ai(
        db,
        user_id,
        [{"id": "x", "merchant": "Some Unknown Shop", "description": "Some Unknown Shop", "amount": -10.0}],
    )

    assert results == []
    assert errors == ["AI categorization disabled or not configured"]


async def test_batch_categorize_with_ai_short_circuits_when_disabled(db, user_id, monkeypatch):
    """ai_enabled="0" disables the AI fallback even if a provider is otherwise
    fully configured, and never reaches _call_ai."""

    async def _fake_setting(db_arg, user_id_arg, key):
        return {"ai_enabled": "0", "ai_api_key": "sk-test"}.get(key, "")

    async def _must_not_be_called(*args, **kwargs):
        raise AssertionError("should not be called")

    monkeypatch.setattr(ai_categorize, "get_setting", _fake_setting)
    monkeypatch.setattr(ai_categorize, "_call_ai", _must_not_be_called)

    results, errors = await batch_categorize_with_ai(
        db,
        user_id,
        [{"id": "x", "merchant": "Some Unknown Shop", "description": "Some Unknown Shop", "amount": -10.0}],
    )

    assert results == []
    assert errors == ["AI categorization disabled or not configured"]


# ── load_ai_config: provider inference and usability ────────────────────


async def test_load_ai_config_infers_anthropic_when_api_key_set(db, user_id, monkeypatch):
    async def _fake_setting(db_arg, user_id_arg, key):
        return {"ai_api_key": "sk-test"}.get(key, "")

    monkeypatch.setattr(ai_categorize, "get_setting", _fake_setting)

    config = await ai_categorize.load_ai_config(db, user_id)
    assert config.provider == "anthropic"
    assert config.enabled is True


async def test_load_ai_config_infers_custom_when_endpoint_set(db, user_id, monkeypatch):
    async def _fake_setting(db_arg, user_id_arg, key):
        return {"ai_endpoint": "https://agent.example.com/categorize"}.get(key, "")

    monkeypatch.setattr(ai_categorize, "get_setting", _fake_setting)

    config = await ai_categorize.load_ai_config(db, user_id)
    assert config.provider == "custom"
    assert config.enabled is True


async def test_load_ai_config_openai_disabled_without_base_url(db, user_id, monkeypatch):
    async def _fake_setting(db_arg, user_id_arg, key):
        return {"ai_provider": "openai"}.get(key, "")

    monkeypatch.setattr(ai_categorize, "get_setting", _fake_setting)

    config = await ai_categorize.load_ai_config(db, user_id)
    assert config.provider == "openai"
    assert config.enabled is False


# ── _call_ai: provider dispatch ──────────────────────────────────────────


class _FakeAsyncClient:
    """Minimal async-context-manager stand-in for httpx.AsyncClient."""

    def __init__(self, captured: list, response_json):
        self._captured = captured
        self._response_json = response_json

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None):
        self._captured.append({"url": url, "headers": headers, "json": json})
        return _FakeResponse(self._response_json)


class _FakeResponse:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


async def test_call_ai_openai_provider_parses_chat_completions_response(monkeypatch):
    captured: list = []
    response_json = {"choices": [{"message": {"content": '[{"m":"Migros","c":"Supermarket","s":0.9}]'}}]}
    monkeypatch.setattr(
        ai_categorize.httpx,
        "AsyncClient",
        lambda *a, **k: _FakeAsyncClient(captured, response_json),
    )

    config = ai_categorize.AiConfig(
        enabled=True,
        provider="openai",
        api_key="sk-openai",
        model="gpt-4o-mini",
        endpoint="",
        auth_header="",
        base_url="http://localhost:11434/v1",
    )
    results, error = await ai_categorize._call_ai(config, "prompt text", [{"id": "x"}])

    assert error is None
    assert results == [{"m": "Migros", "c": "Supermarket", "s": 0.9}]
    assert captured[0]["url"] == "http://localhost:11434/v1/chat/completions"
    assert captured[0]["headers"]["Authorization"] == "Bearer sk-openai"
    assert captured[0]["json"]["model"] == "gpt-4o-mini"


async def test_call_ai_custom_provider_sends_configured_model(monkeypatch):
    captured: list = []
    response_json = [{"m": "Migros", "c": "Supermarket", "s": 0.8}]
    monkeypatch.setattr(
        ai_categorize.httpx,
        "AsyncClient",
        lambda *a, **k: _FakeAsyncClient(captured, response_json),
    )

    config = ai_categorize.AiConfig(
        enabled=True,
        provider="custom",
        api_key="",
        model="claude-opus-4",
        endpoint="https://agent.example.com/categorize",
        auth_header="Bearer secret",
        base_url="",
    )
    results, error = await ai_categorize._call_ai(config, "prompt text", [{"id": "x"}])

    assert error is None
    assert results == response_json
    assert captured[0]["url"] == "https://agent.example.com/categorize"
    assert captured[0]["json"]["model"] == "claude-opus-4"  # not the old hardcoded default
    assert captured[0]["headers"]["Authorization"] == "Bearer secret"


async def test_call_ai_anthropic_provider_uses_async_client(monkeypatch):
    captured: list = []

    class _FakeContentBlock:
        def __init__(self, text):
            self.text = text

    class _FakeAnthropicResponse:
        def __init__(self, text):
            self.content = [_FakeContentBlock(text)]

    class _FakeMessages:
        async def create(self, **kwargs):
            captured.append(kwargs)
            return _FakeAnthropicResponse('[{"m":"Migros","c":"Supermarket","s":0.7}]')

    class _FakeAsyncAnthropic:
        def __init__(self, api_key=None, timeout=None):
            assert timeout and timeout > 0  # every outbound client has a timeout
            self.api_key = api_key
            self.messages = _FakeMessages()

    monkeypatch.setattr(ai_categorize.anthropic, "AsyncAnthropic", _FakeAsyncAnthropic)

    config = ai_categorize.AiConfig(
        enabled=True,
        provider="anthropic",
        api_key="sk-ant-test",
        model="claude-haiku-4-5-20251001",
        endpoint="",
        auth_header="",
        base_url="",
    )
    results, error = await ai_categorize._call_ai(config, "prompt text", [{"id": "x"}])

    assert error is None
    assert results == [{"m": "Migros", "c": "Supermarket", "s": 0.7}]
    assert captured[0]["model"] == "claude-haiku-4-5-20251001"


# ── Confidence 0.0 must not be coerced to the 0.5 fallback ──────────────


def test_parse_ai_results_keeps_legitimate_zero_confidence():
    chunk = [{"id": "x", "merchant": "Unknown Shop"}]
    chunk_results = [{"m": "Unknown Shop", "c": "Other", "s": 0.0}]

    mapped = ai_categorize._parse_ai_results(chunk_results, chunk, {"Other": "cat-other"})

    assert mapped[0]["confidence"] == 0.0


# ── Per-request custom rules are injected into the prompt ────────────────


def test_build_prompt_includes_custom_rules_with_priority():
    chunk = [{"id": "x", "merchant": "Migros", "amount": -20.0}]
    prompt = ai_categorize._build_prompt("Groceries (Supermarket)", chunk, "Everything from Migros is Gaming")

    assert "Everything from Migros is Gaming" in prompt
    assert "priority" in prompt
    # Without custom rules the block is absent entirely
    assert "User rules" not in ai_categorize._build_prompt("Groceries (Supermarket)", chunk)


def test_build_prompt_instructs_subcategory_over_parent_unambiguously():
    """A parent-only category name (e.g. "Finance", "Dining") must only be
    valid when that parent has no subcategories at all; models that default
    to the parent name despite subcategories being listed need this spelled
    out explicitly, not just "prefer subcategory"."""
    chunk = [{"id": "x", "merchant": "Migros", "amount": -20.0}]
    prompt = ai_categorize._build_prompt("Groceries (Supermarket)", chunk)

    assert "SUBCATEGORY name whenever the parent has subcategories" in prompt
    assert "a parent name is only valid when it has no subcategories listed" in prompt


# ── _build_prompt: merchant context from web search ──────────────────────


def test_build_prompt_includes_merchant_context_when_provided():
    chunk = [{"id": "x", "merchant": "Some Cafe", "amount": -12.0}]
    context = {"Some Cafe": "Some Cafe official: a cozy coffee shop in Zurich"}

    prompt = ai_categorize._build_prompt("Groceries (Supermarket)", chunk, merchant_context=context)

    assert "Merchant context from web search" in prompt
    assert "- Some Cafe: Some Cafe official: a cozy coffee shop in Zurich" in prompt


def test_build_prompt_omits_merchant_context_section_when_empty():
    chunk = [{"id": "x", "merchant": "Some Cafe", "amount": -12.0}]

    assert "Merchant context" not in ai_categorize._build_prompt("Groceries (Supermarket)", chunk)
    assert "Merchant context" not in ai_categorize._build_prompt(
        "Groceries (Supermarket)", chunk, merchant_context={}
    )


# ── _search_merchant_context: SearXNG enrichment, best-effort only ───────


def _client_with_transport(transport: httpx.MockTransport):
    def _factory(*args, **kwargs):
        kwargs["transport"] = transport
        return _RealAsyncClient(*args, **kwargs)

    return _factory


async def test_search_merchant_context_happy_path(monkeypatch):
    def handler(request):
        merchant = request.url.params.get("q")
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": f"{merchant} Official Site", "content": "Coffee shop chain in Zurich"},
                    {"title": f"{merchant} Reviews", "content": "Great coffee, friendly staff"},
                    {"title": "Unrelated third result", "content": "Should be ignored"},
                ]
            },
        )

    monkeypatch.setattr(
        ai_categorize.httpx, "AsyncClient", _client_with_transport(httpx.MockTransport(handler))
    )

    result = await ai_categorize._search_merchant_context(
        "http://searxng.local:8080", ["Starbucks", "Starbucks"]
    )

    assert list(result.keys()) == ["Starbucks"]  # de-duped
    assert "Starbucks Official Site: Coffee shop chain in Zurich" in result["Starbucks"]
    assert "Starbucks Reviews: Great coffee, friendly staff" in result["Starbucks"]
    assert "Unrelated third result" not in result["Starbucks"]  # only top 2


async def test_search_merchant_context_failure_yields_no_entry(monkeypatch):
    def handler(request):
        return httpx.Response(500)

    monkeypatch.setattr(
        ai_categorize.httpx, "AsyncClient", _client_with_transport(httpx.MockTransport(handler))
    )

    result = await ai_categorize._search_merchant_context("http://searxng.local:8080", ["Unknown Merchant"])

    assert result == {}


async def test_search_merchant_context_empty_results_yields_no_entry(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"results": []})

    monkeypatch.setattr(
        ai_categorize.httpx, "AsyncClient", _client_with_transport(httpx.MockTransport(handler))
    )

    result = await ai_categorize._search_merchant_context("http://searxng.local:8080", ["Nobody Knows This"])

    assert result == {}


async def test_search_merchant_context_no_merchants_returns_empty_without_request(monkeypatch):
    def handler(request):
        raise AssertionError("should not be called")

    monkeypatch.setattr(
        ai_categorize.httpx, "AsyncClient", _client_with_transport(httpx.MockTransport(handler))
    )

    result = await ai_categorize._search_merchant_context("http://searxng.local:8080", [])

    assert result == {}


# ── applying answers: the model is untrusted ────────────────────────────


async def test_apply_results_only_touches_own_rows_and_categories(db, user_id):
    from datetime import date
    from decimal import Decimal

    from app.models.account import Account
    from app.models.categorization import Category
    from app.models.ledger import Transaction
    from tests.fixtures.users import ensure_user

    other = await ensure_user(db, "00000000-0000-4000-8000-000000000002")
    mine_account = Account(user_id=user_id, name="Mine", kind="bank", currency="CHF")
    theirs_account = Account(user_id=other.id, name="Theirs", kind="bank", currency="CHF")
    db.add_all([mine_account, theirs_account])
    await db.flush()

    def row(uid, account):
        return Transaction(
            user_id=uid,
            account_id=account.id,
            date=date(2026, 3, 1),
            merchant="M",
            amount=Decimal("-5"),
            currency="CHF",
        )

    mine, theirs, unlisted = (
        row(user_id, mine_account),
        row(other.id, theirs_account),
        row(user_id, mine_account),
    )
    my_cat = Category(user_id=user_id, name="Mine", type="expense")
    their_cat = Category(user_id=other.id, name="Theirs", type="expense")
    db.add_all([mine, theirs, unlisted, my_cat, their_cat])
    await db.flush()

    answers = [
        {"id": mine.id, "category_id": my_cat.id, "confidence": 0.9},
        {"id": theirs.id, "category_id": my_cat.id, "confidence": 0.9},  # another user's row
        {"id": unlisted.id, "category_id": my_cat.id, "confidence": 0.9},  # not in allowed_ids
        {"id": mine.id, "category_id": their_cat.id, "confidence": 0.9},  # another user's category
    ]
    changed = await ai_categorize.apply_results(db, user_id, answers, allowed_ids=[mine.id, theirs.id])
    assert changed == [mine.id]
    assert mine.category_id == my_cat.id and mine.category_source == "ai"
    assert theirs.category_id is None and unlisted.category_id is None


async def test_apply_results_respects_the_confidence_floor_and_parent_rule(db, user_id):
    from datetime import date
    from decimal import Decimal

    from app.models.account import Account
    from app.models.categorization import Category
    from app.models.ledger import Transaction

    account = Account(user_id=user_id, name="Mine", kind="bank", currency="CHF")
    parent = Category(user_id=user_id, name="Food", type="expense")
    db.add_all([account, parent])
    await db.flush()
    child = Category(user_id=user_id, name="Supermarket", type="expense", parent_id=parent.id)
    db.add(child)
    await db.flush()
    txn = Transaction(
        user_id=user_id,
        account_id=account.id,
        date=date(2026, 3, 1),
        merchant="M",
        amount=Decimal("-5"),
        currency="CHF",
        category_id=child.id,
    )
    db.add(txn)
    await db.flush()
    assert (
        await ai_categorize.apply_results(
            db, user_id, [{"id": txn.id, "category_id": parent.id, "confidence": 0.9}]
        )
        == []
    )
    assert txn.category_id == child.id  # never downgraded to the parent
    assert (
        await ai_categorize.apply_results(
            db, user_id, [{"id": txn.id, "category_id": child.id, "confidence": 0.3}], min_confidence=0.6
        )
        == []
    )


async def test_outbound_ai_urls_go_through_the_url_guard(db, user_id, monkeypatch):
    """No DNS monkeypatch here: a loopback endpoint is refused before any request is made."""
    monkeypatch.setattr(ai_categorize, "assert_public_http_url", _real_guard)

    class _Boom:
        def __init__(self, *a, **k):
            raise AssertionError("no HTTP client may be created for a refused URL")

    monkeypatch.setattr(ai_categorize.httpx, "AsyncClient", _Boom)
    config = ai_categorize.AiConfig(True, "custom", "", "m", "http://127.0.0.1:9/categorize", "", "")
    results, error = await ai_categorize._call_ai(config, "prompt", [{"id": "x"}])
    assert results == [] and error is not None


def test_answers_are_mapped_by_number_and_validated():
    chunk = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    cats = {"Fuel": "cat-fuel", "Rent": "cat-rent"}
    answers = [
        {"n": 3, "c": "Rent", "s": 7},  # confidence clamped
        "not an object",
        {"n": 1, "c": "Fuel", "s": "high"},  # not numeric: unknown confidence
        {"n": 99, "c": "Fuel", "s": 0.9},  # unknown number: ignored
        {"n": 1, "c": "Rent", "s": 0.9},  # a repeated number: the first answer wins
    ]
    by_id = {r["id"]: r for r in ai_categorize._parse_ai_results(answers, chunk, cats)}
    assert by_id["c"]["category_id"] == "cat-rent" and by_id["c"]["confidence"] == 1.0
    assert by_id["a"]["category_id"] == "cat-fuel" and by_id["a"]["confidence"] == 0.5
    assert by_id["b"]["category_id"] is None and by_id["b"]["confidence"] == 0.0


def test_answers_without_numbers_fall_back_to_position():
    chunk = [{"id": "a"}, {"id": "b"}]
    out = ai_categorize._parse_ai_results([{"c": "Fuel", "s": 0.8}], chunk, {"Fuel": "f"})
    assert out[0]["category_id"] == "f" and out[1]["category_id"] is None


async def test_amounts_are_sent_as_strings_to_a_custom_gateway(db, user_id, monkeypatch):
    from decimal import Decimal

    seen = {}

    async def fake_config(db_, uid):
        return ai_categorize.AiConfig(True, "custom", "", "m", "https://ai.example.test", "", "")

    async def fake_call(config, prompt, transactions):
        seen["transactions"] = transactions
        import json

        json.dumps(transactions)  # a Decimal would raise here
        return [], None

    monkeypatch.setattr(ai_categorize, "load_ai_config", fake_config)
    monkeypatch.setattr(ai_categorize, "_call_ai", fake_call)
    await ai_categorize.batch_categorize_with_ai(
        db, user_id, [{"id": "x", "merchant": "M", "amount": Decimal("-5.10")}]
    )
    assert seen["transactions"][0]["amount"] == "-5.10"
