"""The classifier trains only on live rows, and deleting a user evicts the cached model."""

from datetime import date
from decimal import Decimal

from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services import classifier


async def _seed(db, user_id):
    account = Account(user_id=user_id, name="A", kind="bank", currency="CHF")
    cats = {n: Category(user_id=user_id, name=n, type="expense") for n in ("Food", "Fuel", "Ghost", "Gone")}
    db.add(account)
    db.add_all(cats.values())
    await db.flush()

    def row(merchant, cat, **kw):
        return Transaction(
            user_id=user_id,
            account_id=account.id,
            date=date(2026, 3, 1),
            merchant=merchant,
            amount=Decimal("-5"),
            currency="CHF",
            category_id=cats[cat].id,
            **kw,
        )

    rows = [row(f"Grocer {i}", "Food") for i in range(30)] + [row(f"Pump {i}", "Fuel") for i in range(30)]
    rows += [row(f"Phantom {i}", "Ghost", status="void") for i in range(10)]  # expired or contradicted
    rows += [row(f"Deleted {i}", "Gone", status="void", void_reason="deleted_by_user") for i in range(10)]
    db.add_all(rows)
    await db.flush()


async def test_void_and_soft_deleted_rows_are_not_training_data(db, user_id):
    await _seed(db, user_id)
    stats = await classifier.train_classifier(db, user_id)
    assert stats["status"] == "trained"
    assert stats["samples"] == 60
    assert set(stats["category_counts"]) == {"Food", "Fuel"}
    model, _ = classifier._load_model(user_id)
    assert set(model.classes_) == {"Food", "Fuel"}
    classifier.remove_model(user_id)


def test_remove_model_evicts_the_cache(user_id):
    classifier._model_cache[user_id] = (object(), {})  # type: ignore[assignment]
    classifier.remove_model(user_id)
    assert user_id not in classifier._model_cache
