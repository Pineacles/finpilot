"""`demo-data`: OPTIONAL synthetic dataset for trying the app. Never part of a real install.

Everything here is invented: no real person, employer, account number or figure. The data
is deterministic (fixed RNG seed and a fixed calendar window), so two runs on fresh users
give identical results. Rows are written through the same services a real import uses
(`import_transactions`, which also triggers card settlement); P2-04 switches this to
`ingest_statement_file`.
"""

import argparse
import random
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli.context import CliError, Context
from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.planning import Budget, RecurringExpense, SavingsGoal
from app.models.portfolio import Quote, StockPosition, StockTransaction, SymbolClassification
from app.models.user import User
from app.models.watchlist import WatchlistItem
from app.services.csv_import import import_transactions
from app.services.defaults import seed_defaults

# Fixed fake calendar window: the data is synthetic, so it must not depend on today's date.
DEMO_MONTHS = [(2026, m) for m in range(1, 7)]
DEMO_RNG_SEED = 20260107
DEMO_CURRENCY = "CHF"  # allow-chf-literal: the demo data is Swiss by design
CARD_NAME = "Demo Card"
BANK_NAME = "Demo Bank"
BROKER_NAME = "Demo Broker"
CENT = Decimal("0.01")

GROCERY_STORES = ["Migros", "Coop"]
DINING_SPOTS = ["Starbucks", "McDonald's", "JustEat"]
SHOPPING_SPOTS = ["Zalando", "Galaxus"]

STOCKS: list[dict[str, Any]] = [
    {
        "symbol": "VWRL.SW",
        "name": "All-World ETF (demo)",
        "currency": DEMO_CURRENCY,
        "asset_type": "etf",
        "last_price": "112.40",
        "buys": [(date(2026, 1, 10), 20, "102.50"), (date(2026, 4, 14), 20, "107.80")],
    },
    {
        "symbol": "CHSPI.SW",
        "name": "Swiss Market ETF (demo)",
        "currency": DEMO_CURRENCY,
        "asset_type": "etf",
        "last_price": "126.90",
        "buys": [(date(2026, 2, 5), 15, "118.40"), (date(2026, 5, 6), 10, "123.10")],
    },
    {
        "symbol": "AAPL",
        "name": "Example Tech Inc. (demo)",
        "currency": "USD",
        "asset_type": "equity",
        "last_price": "192.75",
        "buys": [(date(2026, 1, 20), 10, "160.20"), (date(2026, 3, 18), 5, "178.50")],
    },
]
WATCHLIST = ["NVDA", "MSFT", "SMI"]
BUDGETS = [
    ("Groceries", "Groceries", "600"),
    ("Dining", "Dining", "300"),
    ("Entertainment", "Entertainment", "150"),
]
RECURRING = [
    ("Rent", "Rent", "1450", 1),
    ("Health insurance", "Insurance", "389.40", 20),
    ("Travelcard", "Public Transport", "79", 3),
    ("Video streaming", "Subscriptions", "15.90", 5),
    ("Music streaming", "Subscriptions", "12.95", 7),
]


def _money(value: float) -> Decimal:
    return Decimal(str(round(value, 2))).quantize(CENT)


def _card_row(day: date, merchant: str, amount: Decimal, ref: str) -> dict[str, Any]:
    return {
        "date": day,
        "description": f"Card payment {merchant}",
        "merchant": merchant,
        "counterparty": merchant,
        "amount": -amount,
        "currency": DEMO_CURRENCY,
        "payment_type": "CCRD",
        "reference": ref,
    }


def card_month(rng: random.Random, year: int, month: int) -> list[dict[str, Any]]:
    base = f"demo-card-{year}{month:02d}"
    rows = []
    for j in range(rng.randint(6, 9)):
        store = rng.choice(GROCERY_STORES)
        rows.append(
            _card_row(
                date(year, month, rng.randint(1, 28)), store, _money(rng.uniform(12, 95)), f"{base}-groc-{j}"
            )
        )
    for j in range(rng.randint(2, 3)):
        spot = rng.choice(DINING_SPOTS)
        rows.append(
            _card_row(
                date(year, month, rng.randint(1, 28)), spot, _money(rng.uniform(8, 45)), f"{base}-dine-{j}"
            )
        )
    rows.append(_card_row(date(year, month, 5), "Netflix", Decimal("15.90"), f"{base}-video"))
    rows.append(_card_row(date(year, month, 7), "Spotify", Decimal("12.95"), f"{base}-music"))
    if rng.random() < 0.35:
        shop = rng.choice(SHOPPING_SPOTS)
        rows.append(
            _card_row(
                date(year, month, rng.randint(1, 28)), shop, _money(rng.uniform(40, 220)), f"{base}-shop"
            )
        )
    return rows


def bank_month(rng: random.Random, year: int, month: int, card_total: Decimal) -> list[dict[str, Any]]:
    base = f"demo-bank-{year}{month:02d}"

    def row(day: int, desc: str, who: str, amount: Decimal, kind: str, ref: str) -> dict[str, Any]:
        return {
            "date": date(year, month, day),
            "description": desc,
            "merchant": who,
            "counterparty": who,
            "amount": amount,
            "currency": DEMO_CURRENCY,
            "payment_type": kind,
            "reference": f"{base}-{ref}",
        }

    return [
        row(
            25, "Salary payment", "Example Employer AG", _money(8200 + rng.uniform(-50, 50)), "RCDT", "salary"
        ),
        row(1, "Rent apartment", "Example Property Management", Decimal("-1450.00"), "ICDT", "rent"),
        row(
            20, "Health insurance premium", "Example Health Insurer", Decimal("-389.40"), "ICDT", "insurance"
        ),
        row(3, "Standing order travelcard", "Example Rail", Decimal("-79.00"), "ICDT", "rail"),
        row(15, "Mobile payment to a friend", "Friend A", -_money(rng.uniform(10, 60)), "", "friend"),
        # The merchant matches the default settlement patterns, so importing this row zeroes the card.
        row(28, "Credit card statement", "Cembra Money Bank AG", -card_total, "ICDT", "card"),
    ]


async def _account(
    db: AsyncSession, user_id: str, name: str, kind: str, currency: str = DEMO_CURRENCY
) -> Account:
    found = (
        await db.execute(select(Account).where(Account.user_id == user_id, Account.name == name))
    ).scalar_one_or_none()
    if found:
        return found
    account = Account(user_id=user_id, name=name, kind=kind, currency=currency)
    db.add(account)
    await db.flush()
    return account


async def _has(db: AsyncSession, model: Any, user_id: str, **match: Any) -> bool:
    stmt = select(func.count()).select_from(model).where(model.user_id == user_id)
    for column, value in match.items():
        stmt = stmt.where(getattr(model, column) == value)
    return bool((await db.execute(stmt)).scalar_one())


async def _portfolio(db: AsyncSession, user_id: str, broker: Account) -> None:
    now = datetime.now(UTC)
    for spec in STOCKS:
        if await _has(db, StockPosition, user_id, symbol=spec["symbol"]):
            continue
        total = sum(b[1] for b in spec["buys"])
        avg = sum(b[1] * Decimal(b[2]) for b in spec["buys"]) / total
        for day, qty, price in spec["buys"]:
            db.add(
                StockTransaction(
                    user_id=user_id,
                    account_id=broker.id,
                    symbol=spec["symbol"],
                    type="buy",
                    quantity=qty,
                    price=Decimal(price),
                    fees=Decimal("5.00"),
                    currency=spec["currency"],
                    executed_at=datetime.combine(day, time.min, tzinfo=UTC),
                )
            )
        db.add(
            StockPosition(
                user_id=user_id,
                account_id=broker.id,
                symbol=spec["symbol"],
                name=spec["name"],
                quantity=total,
                avg_cost_price=avg.quantize(CENT),
                currency=spec["currency"],
            )
        )
        if await db.get(Quote, spec["symbol"]) is None:
            db.add(
                Quote(
                    symbol=spec["symbol"],
                    price=Decimal(spec["last_price"]),
                    currency=spec["currency"],
                    as_of=now,
                    fetched_at=now,
                )
            )
        db.add(
            SymbolClassification(
                user_id=user_id, symbol=spec["symbol"], asset_type=spec["asset_type"], source="user"
            )
        )
    for symbol in WATCHLIST:
        if not await _has(db, WatchlistItem, user_id, symbol=symbol):
            db.add(WatchlistItem(user_id=user_id, symbol=symbol))


async def _planning(db: AsyncSession, user_id: str) -> None:
    cats = {
        c.name: c.id
        for c in (await db.execute(select(Category).where(Category.user_id == user_id))).scalars()
    }
    for name, category, amount in BUDGETS:
        if not await _has(db, Budget, user_id, name=name):
            db.add(
                Budget(
                    user_id=user_id,
                    name=name,
                    category_id=cats.get(category),
                    amount=Decimal(amount),
                    period="monthly",
                    start_date=date(2026, 1, 1),
                )
            )
    if not await _has(db, SavingsGoal, user_id, name="Emergency fund"):
        db.add(
            SavingsGoal(
                user_id=user_id,
                name="Emergency fund",
                target_amount=Decimal("15000"),
                current_amount=Decimal("6400"),
                target_date=date(2026, 12, 31),
                currency=DEMO_CURRENCY,
            )
        )
    for name, category, amount, day in RECURRING:
        if not await _has(db, RecurringExpense, user_id, name=name):
            db.add(
                RecurringExpense(
                    user_id=user_id,
                    name=name,
                    amount=Decimal(amount),
                    currency=DEMO_CURRENCY,
                    frequency="monthly",
                    next_due_date=date(2026, 7, day),
                    category_id=cats.get(category),
                )
            )


async def build_demo_data(db: AsyncSession, user: User) -> None:
    """Six fake months of card and bank activity, a settlement cycle, a small portfolio, budgets,
    a savings goal, recurring expenses and a watchlist."""
    rng = random.Random(DEMO_RNG_SEED)
    await seed_defaults(db, user.id)
    bank = await _account(db, user.id, BANK_NAME, "bank")
    card = await _account(db, user.id, CARD_NAME, "card")
    broker = await _account(db, user.id, BROKER_NAME, "broker")
    for year, month in DEMO_MONTHS:
        card_rows = card_month(rng, year, month)
        await import_transactions(
            db, user.id, card.id, "", use_ai=False, pre_parsed=card_rows, source_format="demo"
        )
        total = sum((-r["amount"] for r in card_rows), Decimal(0))
        bank_rows = bank_month(rng, year, month, total)
        await import_transactions(
            db, user.id, bank.id, "", use_ai=False, pre_parsed=bank_rows, source_format="demo"
        )
    await _portfolio(db, user.id, broker)
    await _planning(db, user.id)
    await db.flush()


async def demo_data(ctx: Context, args: argparse.Namespace) -> int:
    user = await ctx.find_user(args.email)
    existing = (
        await ctx.db.execute(
            select(func.count()).select_from(Transaction).where(Transaction.user_id == user.id)
        )
    ).scalar_one()
    if existing and not args.force:
        raise CliError(
            f"{user.email} already has {existing} transactions; demo data needs an empty user (or --force)"
        )
    await build_demo_data(ctx.db, user)
    await ctx.audit("demo.generate", user, after={"force": args.force, "months": len(DEMO_MONTHS)})
    ctx.say(
        f"DEMO DATA added to {user.email}: {len(DEMO_MONTHS)} months of synthetic activity. Do not use on a real account."
    )
    return 0


def register(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("demo-data", help="DEMO ONLY: add a synthetic dataset to a user")
    p.add_argument("--email", required=True)
    p.add_argument("--force", action="store_true", help="run even when the user already has transactions")
    p.set_defaults(handler=demo_data)
