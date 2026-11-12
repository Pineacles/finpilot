"""User text is matched literally in LIKE patterns: %, _ and the escape character are escaped."""

from datetime import date
from decimal import Decimal

from app.core.sql import escape_like
from app.models.account import Account
from app.models.ledger import Transaction
from app.services.transaction_service import list_transactions


def test_escape_like():
    assert escape_like("100%_a\\b") == "100\\%\\_a\\\\b"
    assert escape_like("plain") == "plain"


async def test_search_with_wildcards_matches_literally(db, user_id):
    account = Account(user_id=user_id, name="A", kind="bank", currency="CHF")
    db.add(account)
    await db.flush()
    for merchant in ("50% Off Shop", "50x Off Shop", "a_b store", "axb store", "back\\slash"):
        db.add(
            Transaction(
                user_id=user_id,
                account_id=account.id,
                date=date(2026, 3, 1),
                merchant=merchant,
                amount=Decimal("-5"),
                currency="CHF",
            )
        )
    await db.flush()

    async def found(term):
        return sorted(t.merchant for t in await list_transactions(db, user_id, search=term))

    assert await found("%") == ["50% Off Shop"]
    assert await found("50%") == ["50% Off Shop"]
    assert await found("a_b") == ["a_b store"]
    assert await found("_") == ["a_b store"]
    assert await found("\\") == ["back\\slash"]
    assert await found("off shop") == ["50% Off Shop", "50x Off Shop"]
