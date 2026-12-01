"""The broker's instrument type: stored on the classification at import, shown on the positions,
and filled in for earlier imports by the backfill. `asset_type` is never overwritten."""

from __future__ import annotations

import datetime as dt
from unittest.mock import patch

from sqlalchemy import select

from app.connectors.broker_export import parse_export
from app.core import clock
from app.core.crypto import encrypt_bytes
from app.models.account import Account
from app.models.enums import ActorKind
from app.models.ledger import ImportBatch
from app.models.portfolio import Quote, StockPosition, SymbolClassification
from app.schemas.portfolio import PortfolioResponse
from app.services import instrument_type_backfill
from app.services.actor import Actor
from app.services.market.symbols import SymbolOverride
from app.services.portfolio import import_events, valuation
from tests.fixtures.broker import SAXO_TYPES, saxo_workbook

ACME_ISIN = "FR0000000001"


async def _account(db, user_id):
    acct = Account(user_id=user_id, name="Saxo", kind="broker", currency="CHF")
    db.add(acct)
    await db.flush()
    return acct, Actor(kind=ActorKind.USER, user_id=user_id)


async def _import(db, user_id, acct, actor, data, overrides=None):
    parsed = parse_export(data, "Transactions.xlsx", account_currency="CHF")
    return await import_events.commit(
        db, actor, acct.id, parsed, overrides or {}, filename="Transactions.xlsx", data=data
    )


async def _classes(db, user_id):
    rows = (
        (await db.execute(select(SymbolClassification).where(SymbolClassification.user_id == user_id)))
        .scalars()
        .all()
    )
    return {r.symbol: r for r in rows}


async def test_import_stores_the_type_and_keeps_a_hand_priced_symbol_private(db, user_id):
    acct, actor = await _account(db, user_id)
    manual = {ACME_ISIN: SymbolOverride(ticker="ACMEFUND", manual=True)}
    await _import(db, user_id, acct, actor, saxo_workbook(SAXO_TYPES), manual)
    classes = await _classes(db, user_id)
    assert (classes["ACMEFUND"].asset_type, classes["ACMEFUND"].instrument_type) == ("private", "etf")
    # an instrument that is priced by the feed gets a usable asset type, never "private"
    assert classes["GAMA"].asset_type == "equity" and classes["GAMA"].instrument_type == "cfd"
    assert classes["GAMA"].source == "auto"


async def test_an_existing_classification_only_gets_its_type(db, user_id):
    acct, actor = await _account(db, user_id)
    db.add(SymbolClassification(user_id=user_id, symbol="GAMA", asset_type="commodity", source="user"))
    await db.flush()
    await _import(db, user_id, acct, actor, saxo_workbook(SAXO_TYPES))
    row = (await _classes(db, user_id))["GAMA"]
    assert (row.asset_type, row.source, row.instrument_type) == ("commodity", "user", "cfd")


async def test_a_file_without_the_column_creates_no_classification(db, user_id):
    acct, actor = await _account(db, user_id)
    await _import(db, user_id, acct, actor, saxo_workbook())
    assert await _classes(db, user_id) == {}


async def _seed_position(db, user_id, symbol="ACME"):
    acct = Account(user_id=user_id, name="Portfolio", kind="broker", currency="USD")
    db.add(acct)
    await db.flush()
    db.add(
        StockPosition(
            user_id=user_id, account_id=acct.id, symbol=symbol, name=symbol, quantity=2,
            avg_cost_price=90, currency="USD",
        )
    )  # fmt: skip
    now = dt.datetime.now(dt.UTC)
    db.add(Quote(symbol=symbol, price=100, currency="USD", as_of=now, fetched_at=now))
    await db.commit()


async def test_positions_carry_the_instrument_type_through_the_response_schema(db, user_id):
    await _seed_position(db, user_id)
    db.add(
        SymbolClassification(
            user_id=user_id, symbol="ACME", asset_type="equity", source="auto", instrument_type="etf"
        )
    )
    await db.commit()
    with (
        patch("app.services.portfolio.valuation.get_quotes_batch", return_value={}),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=1.0),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
    ):
        result = await valuation.get_portfolio(db, user_id)
    assert result["positions"][0]["instrument_type"] == "etf"
    out = PortfolioResponse.model_validate(result)
    assert out.model_dump(mode="json")["positions"][0]["instrument_type"] == "etf"


async def test_a_position_without_a_type_has_none(db, user_id):
    await _seed_position(db, user_id)
    with (
        patch("app.services.portfolio.valuation.get_quotes_batch", return_value={}),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=1.0),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
    ):
        result = await valuation.get_portfolio(db, user_id)
    assert PortfolioResponse.model_validate(result).positions[0].instrument_type is None


async def _stored_batch(db, user_id, acct, data, *, keep=True, name="old.xlsx"):
    batch = ImportBatch(
        user_id=user_id, account_id=acct.id, connector="saxo_transactions", filename=name,
        file_sha256=name.ljust(64, "0"), part_index=0, size_bytes=len(data), status="committed",
        committed_at=clock.utcnow(), raw_enc=encrypt_bytes(data) if keep else None,
    )  # fmt: skip
    db.add(batch)
    await db.flush()


async def test_backfill_reads_stored_files_is_idempotent_and_counts_purged_ones(db, user_id):
    acct, _actor = await _account(db, user_id)
    await _stored_batch(db, user_id, acct, saxo_workbook(SAXO_TYPES))
    await _stored_batch(db, user_id, acct, b"", keep=False, name="gone.xlsx")
    db.add(SymbolClassification(user_id=user_id, symbol="GAMA", asset_type="commodity", source="user"))
    await db.flush()

    dry = await instrument_type_backfill.backfill_user(db, user_id, apply=False)
    assert (dry.batches, dry.purged, dry.unreadable, dry.symbols, dry.changed) == (2, 1, 0, 3, 3)
    assert (await _classes(db, user_id))["GAMA"].instrument_type is None  # a dry run writes nothing

    done = await instrument_type_backfill.backfill_user(db, user_id, apply=True)
    assert done.changed == 3
    classes = await _classes(db, user_id)
    assert {s: c.instrument_type for s, c in classes.items()} == {
        "ACME.PA": "etf",
        "BETA.L": "stock",
        "GAMA": "cfd",
    }
    assert classes["GAMA"].asset_type == "commodity"  # an existing asset_type is never touched

    again = await instrument_type_backfill.backfill_user(db, user_id, apply=True)
    assert again.changed == 0


async def test_backfill_marks_a_hand_priced_symbol_private_when_it_creates_the_row(db, user_id):
    acct, _actor = await _account(db, user_id)
    await _stored_batch(db, user_id, acct, saxo_workbook(SAXO_TYPES))
    from app.services.portfolio import symbol_map

    await symbol_map.save_overrides(
        db, user_id, {ACME_ISIN: SymbolOverride(ticker="ACMEFUND", manual=True)}, replace=True
    )
    await instrument_type_backfill.backfill_user(db, user_id, apply=True)
    row = (await _classes(db, user_id))["ACMEFUND"]
    assert (row.asset_type, row.instrument_type) == ("private", "etf")


async def test_backfill_reads_an_extra_file(db, user_id):
    result = await instrument_type_backfill.backfill_user(
        db, user_id, apply=True, extra_files=[("export.xlsx", saxo_workbook(SAXO_TYPES))]
    )
    assert (result.batches, result.symbols, result.changed) == (0, 3, 3)


async def test_a_committed_import_keeps_one_encrypted_copy_and_the_backfill_reads_it(db, user_id):
    acct, actor = await _account(db, user_id)
    data = saxo_workbook(SAXO_TYPES)
    await _import(db, user_id, acct, actor, data)
    batch = (await db.execute(select(ImportBatch).where(ImportBatch.user_id == user_id))).scalar_one()
    assert batch.raw_enc is not None and batch.raw_enc != data
    # the same file again adds nothing and stores nothing more
    await _import(db, user_id, acct, actor, data)
    assert (
        len((await db.execute(select(ImportBatch).where(ImportBatch.user_id == user_id))).scalars().all())
        == 1
    )
    for row in (await _classes(db, user_id)).values():
        row.instrument_type = None
    await db.flush()
    result = await instrument_type_backfill.backfill_user(db, user_id, apply=True)
    assert (result.batches, result.purged, result.changed) == (1, 0, 3)
