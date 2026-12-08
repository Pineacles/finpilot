"""The categorization rule chain: explicit rules, merchant DB, keywords, history.

Real ORM rows via Account/Transaction/Category, `seed_merchants(db, user_id)` for the category tree
and merchant DB, and no network calls anywhere.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import and_, select

from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services.categorization import Categorizer, categorize_transaction
from app.services.seed_merchants import seed_merchants


async def _category(db, user_id, name: str) -> Category:
    result = await db.execute(
        select(Category).where(and_(Category.user_id == user_id, Category.name == name))
    )
    return result.scalar_one()


async def test_direct_keyword_match_resolves_rent(db, user_id):
    await seed_merchants(db, user_id)

    cat_id, merchant_name, method, confidence = await categorize_transaction(
        db,
        user_id,
        "Miete Wohnung Oktober",
        -1800.0,
    )

    rent = await _category(db, user_id, "Rent")
    assert method == "keyword"
    assert cat_id == rent.id
    assert confidence == pytest.approx(1.0)


async def test_merchant_db_fuzzy_match_resolves_migros(db, user_id):
    await seed_merchants(db, user_id)

    # Misspelled merchant name (typo: "Migeos"), must not match any
    # DIRECT_CATEGORY_MAP keyword, only the fuzzy merchant-DB pass.
    cat_id, merchant_name, method, confidence = await categorize_transaction(
        db,
        user_id,
        "Migeos Zuerich Hauptbahnhof",
        -15.30,
    )

    supermarket = await _category(db, user_id, "Supermarket")
    assert method == "merchant_db"
    assert cat_id == supermarket.id
    assert merchant_name == "Migros"  # canonical seeded merchant name, not the raw text


async def test_positive_amount_defaults_to_income(db, user_id):
    """An ordinary positive amount from a business (not a person, not a
    salary/deposit keyword) still defaults to Income. Four words defeats
    the is_person_name() heuristic (it only accepts up to 3)."""
    await seed_merchants(db, user_id)

    cat_id, merchant_name, method, confidence = await categorize_transaction(
        db,
        user_id,
        "Quarterly Freelance Invoice Payment",
        500.0,
    )

    income = await _category(db, user_id, "Income")
    assert method == "keyword"
    assert cat_id == income.id
    assert merchant_name == "Quarterly Freelance Invoice Payment"


async def test_positive_amount_with_gehalt_resolves_salary(db, user_id):
    await seed_merchants(db, user_id)

    cat_id, merchant_name, method, confidence = await categorize_transaction(
        db,
        user_id,
        "Gehaltszahlung März 2026",
        6500.0,
    )

    salary = await _category(db, user_id, "Salary")
    assert method == "keyword"
    assert cat_id == salary.id


async def test_positive_amount_to_person_name_resolves_transfer(db, user_id):
    """A positive amount from a counterparty that looks like a person (e.g.
    a TWINT reimbursement from a friend that wasn't sent via TWINT itself)
    must land in Transfer, not Income."""
    await seed_merchants(db, user_id)

    cat_id, merchant_name, method, confidence = await categorize_transaction(
        db,
        user_id,
        "Zahlung - Anna Suter",
        50.0,
    )

    transfer = await _category(db, user_id, "Transfer")
    assert method == "keyword"
    assert cat_id == transfer.id
    assert merchant_name == "Anna Suter"


async def test_positive_einzahlung_resolves_transfer(db, user_id):
    """Own cash deposit ("Einzahlung ...") is money moving into the account
    from the same person, not real income."""
    await seed_merchants(db, user_id)

    cat_id, merchant_name, method, confidence = await categorize_transaction(
        db,
        user_id,
        "Einzahlung Postomat 4111",
        200.0,
    )

    transfer = await _category(db, user_id, "Transfer")
    assert method == "keyword"
    assert cat_id == transfer.id


async def test_history_fallback_reuses_prior_categorization(db, user_id):
    await seed_merchants(db, user_id)
    bank = Account(user_id=user_id, name="Valiant Bank", kind="bank", currency="CHF")
    db.add(bank)
    await db.flush()

    side_income = await _category(db, user_id, "Side Income")
    prior = Transaction(
        user_id=user_id,
        account_id=bank.id,
        date=date(2026, 2, 1),
        merchant="Acme Freelance Client",
        amount=Decimal("750.0"),
        currency="CHF",
        category_id=side_income.id,
    )
    db.add(prior)
    await db.flush()
    await db.commit()

    # Negative amount and a description that doesn't hit the keyword map or
    # merchant DB: only the exact merchant-name history match should fire.
    cat_id, merchant_name, method, confidence = await categorize_transaction(
        db,
        user_id,
        "Payment Acme Freelance Client Invoice 2026-04",
        -200.0,
        counterparty="Acme Freelance Client",
    )

    assert method == "history"
    assert cat_id == side_income.id
    assert merchant_name == "Acme Freelance Client"


# ── explicit rules (categorization_rules) ──────────────────────────────


async def _rule_world(db, user_id):
    await seed_merchants(db, user_id)
    bank = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add(bank)
    await db.flush()
    return bank


async def test_explicit_rule_beats_the_merchant_database(db, user_id):
    from app.services import rules

    bank = await _rule_world(db, user_id)
    fuel = await _category(db, user_id, "Fuel")
    rule = await rules.create_rule(
        db,
        user_id,
        match_field="description",
        match_type="contains",
        pattern="migros tankstelle",
        category_id=fuel.id,
    )
    categorizer = await Categorizer.load(db, user_id)
    result = await categorizer.categorize(
        db, description="Zahlung - Migros Tankstelle Bern", amount=Decimal("-60"), account_id=bank.id
    )
    assert result.category_id == fuel.id and result.source == "rule"
    rules.record_hits(categorizer.hits)
    assert rule.hit_count == 1 and rule.last_hit_at is not None


async def test_rule_can_set_the_kind_and_is_limited_by_account_and_amount(db, user_id):
    from app.services import rules

    bank = await _rule_world(db, user_id)
    other = Account(user_id=user_id, name="Other", kind="bank", currency="CHF")
    db.add(other)
    await db.flush()
    await rules.create_rule(
        db,
        user_id,
        match_field="counterparty_iban",
        match_type="equals",
        pattern="CH1111111111111111111",
        set_kind="transfer",
        account_id=bank.id,
        amount_max=Decimal("0"),
    )
    categorizer = await Categorizer.load(db, user_id)
    hit = await categorizer.categorize(
        db,
        description="To savings",
        amount=Decimal("-100"),
        counterparty_iban="CH1111111111111111111",
        account_id=bank.id,
    )
    assert hit.kind == "transfer"
    wrong_account = await categorizer.categorize(
        db,
        description="To savings",
        amount=Decimal("-100"),
        counterparty_iban="CH1111111111111111111",
        account_id=other.id,
    )
    assert wrong_account.kind is None
    incoming = await categorizer.categorize(
        db,
        description="From savings",
        amount=Decimal("100"),
        counterparty_iban="CH1111111111111111111",
        account_id=bank.id,
    )
    assert incoming.kind is None


@pytest.mark.parametrize("match_type", ["contains", "equals", "prefix", "regex"])
async def test_rule_match_types(db, user_id, match_type):
    from app.models.categorization import CategorizationRule
    from app.services import rules

    pattern = {"contains": "coffee", "equals": "coffee shop", "prefix": "coffee", "regex": r"^cof+ee\b"}[
        match_type
    ]
    rule = CategorizationRule(
        user_id=user_id, match_field="description", match_type=match_type, pattern=pattern, created_by="user"
    )
    assert rules.rule_matches(rule, rules.RuleInput(description="Coffee Shop"))
    assert not rules.rule_matches(rule, rules.RuleInput(description="Tea Room"))
    assert not rules.rule_matches(rule, rules.RuleInput(description=""))


@pytest.mark.parametrize("pattern", ["(a+)+b", r"(\w)\1", "(?P<x>a)(?P=x)", "(" * 5, "x" * 300, "   "])
async def test_unsafe_or_invalid_regex_rules_are_refused(db, user_id, pattern):
    from app.core.errors import Invalid
    from app.services import rules

    with pytest.raises(Invalid):
        await rules.create_rule(
            db, user_id, match_field="description", match_type="regex", pattern=pattern, set_kind="transfer"
        )


async def test_rule_ids_are_checked_for_ownership(db, user_id):
    from app.services import rules
    from app.services.ownership import NotOwnedError
    from tests.fixtures.users import ensure_user

    other = await ensure_user(db, "00000000-0000-4000-8000-000000000002")
    foreign = Category(user_id=other.id, name="Foreign", type="expense")
    db.add(foreign)
    await db.flush()
    with pytest.raises(NotOwnedError):
        await rules.create_rule(
            db, user_id, match_field="description", match_type="contains", pattern="x", category_id=foreign.id
        )
    with pytest.raises(NotOwnedError):
        await rules.delete_rule(db, user_id, "00000000-0000-4000-8000-0000000000ff")


# ── catastrophic regular expressions ─────────────────────────────────────

BAD_PATTERNS = ["(a+)+$", "((a+))+$", "(a|aa)+$", "^(a|a)*$"]
SLOW_FOR_THE_ENGINE = {"(a|aa)+$", "^(a|a)*$"}  # the regex module short-cuts the first two


@pytest.mark.parametrize("pattern", BAD_PATTERNS)
async def test_slow_regex_is_cut_off_disabled_and_flagged(db, user_id, pattern):
    import asyncio
    import time

    from app.models.categorization import CategorizationRule
    from app.services import review

    bank = await _rule_world(db, user_id)
    rule = CategorizationRule(
        user_id=user_id,
        match_field="description",
        match_type="regex",
        pattern=pattern,
        set_kind="transfer",
        created_by="user",
    )
    db.add(rule)
    await db.flush()
    categorizer = await Categorizer.load(db, user_id)
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(ticker())
    started = time.monotonic()
    result = await categorizer.categorize(
        db, description="a" * 40 + "!", amount=Decimal("-5"), account_id=bank.id
    )
    elapsed = time.monotonic() - started
    task.cancel()
    assert elapsed < 2 and result.kind is None  # the rule gave up instead of hanging the import
    if pattern not in SLOW_FOR_THE_ENGINE:
        assert rule.enabled  # finished at once, nothing to switch off
        return
    assert ticks >= 2  # evaluation ran off the event loop
    assert rule.enabled  # one timeout is not enough: the rule gets more chances
    for _ in range(2):
        await categorizer.categorize(db, description="a" * 40 + "!", amount=Decimal("-5"), account_id=bank.id)
    assert rule.enabled is False and rule.disabled_reason == "regex_timeout"
    again = await Categorizer.load(db, user_id)
    assert rule not in again._rules  # a disabled rule is not loaded again
    queue = await review.get_queue(db, user_id)
    assert any(i.kind == "rule" and i.id == rule.id and i.reason == "regex_timeout" for i in queue.items)


async def test_long_regex_is_refused(db, user_id):
    from app.core.errors import Invalid
    from app.services import rules

    with pytest.raises(Invalid):
        await rules.create_rule(
            db, user_id, match_field="description", match_type="regex", pattern="a" * 101, set_kind="transfer"
        )


# ---- fuzzy fallback: whole words only, never a different brand ---------------------------------


async def _merchant_of(db, user_id, text: str, amount: float = -25.0):
    cat_id, merchant_name, method, _ = await categorize_transaction(db, user_id, text, amount)
    return cat_id, merchant_name, method


@pytest.mark.parametrize(
    "text",
    [
        "Migeos Zuerich Hauptbahnhof",
        "MIGROS M Zuerich Oerlikon",
        "Migors Bern",
        "COOP-1234 Bern",
        "Swissom Mobile Abo",  # a typo of Swisscom
    ],
)
async def test_fuzzy_still_catches_typos_and_variants(db, user_id, text):
    await seed_merchants(db, user_id)
    _, name, method = await _merchant_of(db, user_id, text)
    assert method == "merchant_db"
    assert name in {"Migros", "Coop", "Swisscom"}


@pytest.mark.parametrize(
    "text",
    [
        "SwissCharge AG Zuerich",  # EV charging, not the telco
        "Salt Lake Saltimbocca Restaurant",
        "Sunshine Garden Center",
        "Sunbeam Imports GmbH",
    ],
)
async def test_fuzzy_does_not_confuse_a_different_brand(db, user_id, text):
    await seed_merchants(db, user_id)
    _, name, method = await _merchant_of(db, user_id, text)
    assert name not in {"Swisscom", "Sunrise", "Salt"}


async def test_swisscharge_is_its_own_merchant_under_car_charging(db, user_id):
    await seed_merchants(db, user_id)
    cat_id, name, method = await _merchant_of(db, user_id, "SwissCharge AG Zuerich")
    charging = await _category(db, user_id, "Charging")
    car = await _category(db, user_id, "Car")
    assert (method, name) == ("merchant_db", "SwissCharge")
    assert cat_id == charging.id and charging.parent_id == car.id


async def test_seed_adds_charging_and_swisscharge_once_for_an_existing_user(db, user_id):
    from app.models.categorization import Merchant

    await seed_merchants(db, user_id)
    charging = await _category(db, user_id, "Charging")
    await db.delete(charging)  # an older account: the sub and the merchant do not exist yet
    await db.execute(Merchant.__table__.delete().where(Merchant.name == "SwissCharge"))
    await db.commit()
    await seed_merchants(db, user_id)
    await seed_merchants(db, user_id)
    cats = (
        (await db.execute(select(Category).where(Category.user_id == user_id, Category.name == "Charging")))
        .scalars()
        .all()
    )
    merchants = (
        (
            await db.execute(
                select(Merchant).where(Merchant.user_id == user_id, Merchant.name == "SwissCharge")
            )
        )
        .scalars()
        .all()
    )
    assert len(cats) == 1 and len(merchants) == 1


async def test_a_purchase_through_paypal_is_not_filed_under_paypal(db, user_id):
    """The merchant list has "PayPal" (Online Shopping). A line that names what was bought through
    it is decided by that: a known sub-merchant by its entry, an unknown one stays open."""
    await seed_merchants(db, user_id)
    categorizer = await Categorizer.load(db, user_id)

    steam = await categorizer.categorize(
        db,
        description="- PAYPAL *STEAM GAMES - 15.05.2026",
        amount=Decimal("-20"),
        merchant_raw="PAYPAL *STEAM GAMES",
    )
    gaming = await _category(db, user_id, "Gaming")
    assert (steam.method, steam.category_id) == ("merchant_db", gaming.id)

    unknown = await categorizer.categorize(
        db,
        description="- PAYPAL *CITY CABS - 17.06.2026",
        amount=Decimal("-9"),
        merchant_raw="PAYPAL *CITY CABS",
    )
    assert unknown.method == "unmatched" and unknown.category_id is None


async def test_the_card_issuers_category_decides_a_taxi_and_only_hints_at_a_game(db, user_id):
    await seed_merchants(db, user_id)
    categorizer = await Categorizer.load(db, user_id)

    taxi = await categorizer.categorize(
        db,
        description="PAYPAL *CITY CABS, 1234 KR (Taxis)",
        amount=Decimal("-9"),
        merchant_raw="PAYPAL *CITY CABS",
    )
    rides = await _category(db, user_id, "Taxi & Rides")
    assert (taxi.method, taxi.source, taxi.category_id) == ("card", "card", rides.id)
    assert taxi.confidence == pytest.approx(0.9)

    game = await categorizer.categorize(
        db,
        description="PAYPAL *PIXELFORGE, 1234 SG (Digitalprodukte, Games)",
        amount=Decimal("-15"),
        merchant_raw="PAYPAL *PIXELFORGE",
    )
    gaming = await _category(db, user_id, "Gaming")
    assert (game.method, game.category_id) == ("card", gaming.id)
    assert game.confidence == pytest.approx(0.7)

    # A merchant entry knows better than a hint, but not better than a decisive category.
    fuel_shop = await categorizer.categorize(
        db, description="Migros Zuerich (Tankstellen)", amount=Decimal("-60"), merchant_raw="Migros Zuerich"
    )
    fuel = await _category(db, user_id, "Fuel")
    assert (fuel_shop.method, fuel_shop.category_id) == ("card", fuel.id)


async def test_a_card_bill_and_a_remittance_are_transfers_not_spending(db, user_id):
    await seed_merchants(db, user_id)
    categorizer = await Categorizer.load(db, user_id)
    transfer = await _category(db, user_id, "Transfer")

    for description, raw in (
        ("Cembra Money Bank AG", "Cembra Money Bank AG"),
        ("Zahlung Money Send - Wise - 08.07.2026 17:19", "Zahlung Money Send - Wise"),
        ("Wise, London GB (Geldüberweisung)", "Wise"),
    ):
        result = await categorizer.categorize(
            db, description=description, amount=Decimal("-50"), merchant_raw=raw
        )
        assert result.category_id == transfer.id, description


async def test_history_copies_only_what_a_person_or_a_rule_decided(db, user_id):
    """An automatic category is not evidence: a wrong guess must not repeat itself."""
    await seed_merchants(db, user_id)
    supermarket = await _category(db, user_id, "Supermarket")
    account = Account(user_id=user_id, name="Konto", kind="bank", currency="CHF")
    db.add(account)
    await db.flush()

    def line(source: str) -> Transaction:
        return Transaction(
            user_id=user_id,
            account_id=account.id,
            status="booked",
            date=date(2026, 5, 1),
            booking_date=date(2026, 5, 1),
            amount=Decimal("-12"),
            currency="CHF",
            description="Zorblat Quux",
            merchant="Zorblat Quux",
            category_id=supermarket.id,
            category_source=source,
            source="manual",
        )

    db.add(line("classifier"))
    await db.flush()
    categorizer = await Categorizer.load(db, user_id)
    guessed = await categorizer.categorize(db, description="Zorblat Quux", amount=Decimal("-12"))
    assert guessed.method != "history"

    db.add(line("user"))
    await db.flush()
    chosen = await categorizer.categorize(db, description="Zorblat Quux", amount=Decimal("-12"))
    assert (chosen.method, chosen.category_id) == ("history", supermarket.id)


async def test_a_guess_never_files_money_going_out_as_income(db, user_id):
    await seed_merchants(db, user_id)
    categorizer = await Categorizer.load(db, user_id)
    income = await _category(db, user_id, "Income")
    fuel = await _category(db, user_id, "Fuel")
    assert not categorizer._fits_direction(income.id, Decimal("-10"))
    assert categorizer._fits_direction(income.id, Decimal("10"))
    assert not categorizer._fits_direction(fuel.id, Decimal("10"))
    assert categorizer._fits_direction(fuel.id, Decimal("-10"))
