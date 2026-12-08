"""`recategorize.rerun`: the chain again over its own lines, never over a person's choice."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import and_, select

from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services import recategorize
from app.services.seed_merchants import seed_merchants


async def _category(db, user_id, name: str) -> Category:
    return (
        await db.execute(select(Category).where(and_(Category.user_id == user_id, Category.name == name)))
    ).scalar_one()


async def test_rerun_fixes_guesses_keeps_choices_and_restore_puts_them_back(db, user_id):
    await seed_merchants(db, user_id)
    supermarket = await _category(db, user_id, "Supermarket")
    rides = await _category(db, user_id, "Taxi & Rides")
    account = Account(user_id=user_id, name="Karte", kind="bank", currency="CHF")
    db.add(account)
    await db.flush()

    def line(description: str, source: str | None, kind: str = "regular") -> Transaction:
        row = Transaction(
            user_id=user_id,
            account_id=account.id,
            status="booked",
            kind=kind,
            date=date(2026, 6, 1),
            booking_date=date(2026, 6, 1),
            amount=Decimal("-9"),
            currency="CHF",
            description=description,
            merchant_raw="PAYPAL *CITY CABS",
            merchant="PAYPAL *CITY CABS",
            category_id=supermarket.id,
            category_source=source,
            source="manual",
        )
        db.add(row)
        return row

    guessed = line("PAYPAL *CITY CABS, 1 KR (Taxis)", "classifier")
    no_longer_known = line("- PAYPAL *ZORBLAT - 17.06.2026", "history")
    no_longer_known.merchant = no_longer_known.merchant_raw = "PAYPAL *ZORBLAT"
    same_merchant = line("- PAYPAL *CITY CABS - 17.06.2026", "history")  # no card category of its own
    chosen = line("PAYPAL *CITY CABS, 1 KR (Taxis)", "user")
    chosen.merchant = "Cabs by hand"  # another display name, so it is no history for the others
    settled = line("PAYPAL *CITY CABS, 1 KR (Taxis)", "classifier", kind="settlement")
    await db.flush()

    dry = await recategorize.rerun(db, user_id, apply=False)
    assert (dry.looked_at, dry.changed) == (3, 3)
    assert dry.moves[("Supermarket", "Taxi & Rides")] == 2 and dry.moves[("Supermarket", "-")] == 1
    assert guessed.category_id == supermarket.id, "a dry run writes nothing"

    done = await recategorize.rerun(db, user_id, apply=True)
    assert (guessed.category_id, guessed.category_source) == (rides.id, "card")
    assert (no_longer_known.category_id, no_longer_known.category_source) == (None, None)
    # The card's category on one line is evidence for the merchant's other lines (a second pass).
    assert (same_merchant.category_id, same_merchant.category_source) == (rides.id, "history")
    assert (chosen.category_id, chosen.category_source) == (supermarket.id, "user")
    assert settled.category_id == supermarket.id, "only regular lines"
    assert len(done.before) == 3

    again = await recategorize.rerun(db, user_id, apply=False)
    assert again.changed == 0, "a second run finds nothing left to change"

    # Someone categorizes one of them by hand before the undo: that choice survives.
    no_longer_known.category_id, no_longer_known.category_source = rides.id, "user"
    await db.flush()
    assert await recategorize.restore(db, user_id, done.before) == 2
    assert (guessed.category_id, guessed.category_source) == (supermarket.id, "classifier")
    assert (no_longer_known.category_id, no_longer_known.category_source) == (rides.id, "user")
