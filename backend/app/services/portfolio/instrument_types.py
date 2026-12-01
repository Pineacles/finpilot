"""The broker's instrument type per symbol, kept on `symbol_classifications.instrument_type`.

Display data only. `asset_type` stays what it was: "private" there is the flag that stops the quote
job, so an import never overwrites it with the broker's type.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.portfolio import SymbolClassification
from app.services.market.classification import DEFAULT_ASSET_TYPE

# instrument type word -> asset type for a symbol that has no classification row yet
_NEW_ROW_ASSET_TYPE = {"etf": "etf", "bond": "bond", "stock": "equity"}


def symbol_types(pairs: Iterable[tuple[str, str | None]]) -> dict[str, str]:
    """symbol -> type word from (symbol, type) pairs; CASH and untyped pairs are left out, and the
    alphabetically first type wins when a file gives one symbol two."""
    found: dict[str, str] = {}
    for symbol, word in pairs:
        if word and symbol != "CASH" and (symbol not in found or word < found[symbol]):
            found[symbol] = word
    return found


async def apply_instrument_types(
    db: AsyncSession,
    user_id: str,
    types: Mapping[str, str],
    *,
    manual: Collection[str] = (),
    apply: bool = True,
) -> int:
    """Set `instrument_type` per symbol; returns how many rows were (or, with `apply=False`, would
    be) created or changed. A missing row is created like an import creates it: "private" for the
    symbols in `manual` (priced by hand), else an asset type the price feed can use. An existing row
    gets only its instrument type."""
    if not types:
        return 0
    rows = {
        r.symbol: r
        for r in (
            await db.execute(
                select(SymbolClassification).where(
                    and_(
                        SymbolClassification.user_id == user_id, SymbolClassification.symbol.in_(list(types))
                    )
                )
            )
        )
        .scalars()
        .all()
    }
    changed = 0
    for symbol in sorted(types):
        word = types[symbol]
        row = rows.get(symbol)
        if row is None:
            changed += 1
            if apply:
                db.add(
                    SymbolClassification(
                        user_id=user_id,
                        symbol=symbol,
                        asset_type="private"
                        if symbol in manual
                        else _NEW_ROW_ASSET_TYPE.get(word, DEFAULT_ASSET_TYPE),
                        source="user" if symbol in manual else "auto",
                        instrument_type=word,
                    )
                )
        elif row.instrument_type != word:
            changed += 1
            if apply:
                row.instrument_type = word
    if apply:
        await db.flush()
    return changed


async def instrument_type_map(db: AsyncSession, user_id: str, symbols: set[str]) -> dict[str, str]:
    """symbol -> instrument type for the symbols that have one."""
    if not symbols:
        return {}
    result = await db.execute(
        select(SymbolClassification.symbol, SymbolClassification.instrument_type).where(
            and_(
                SymbolClassification.user_id == user_id,
                SymbolClassification.symbol.in_(symbols),
                SymbolClassification.instrument_type.is_not(None),
            )
        )
    )
    return {symbol: word for symbol, word in result.all() if word}
