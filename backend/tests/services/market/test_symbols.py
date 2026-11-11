"""Broker symbol resolution: exchange suffix table, overrides, no guessing."""

from __future__ import annotations

import pytest

from app.services.market.symbols import (
    EXCHANGE_SUFFIX,
    SymbolOverride,
    override_key,
    resolve_symbol,
    split_broker_symbol,
)
from app.services.market.yahoo import is_valid_ticker
from app.services.portfolio import symbol_map


@pytest.mark.parametrize(
    ("raw", "ticker"),
    [
        ("AAPL:xnas", "AAPL"),
        ("AAPL:XNAS", "AAPL"),
        ("SHEL:xlon", "SHEL.L"),
        ("NESN:xswx", "NESN.SW"),
        ("NESN:xvtx", "NESN.SW"),
        ("SAP:xetr", "SAP.DE"),
        ("ASML:xams", "ASML.AS"),
        ("BRK.B:xnys", "BRK-B"),
        ("BT.A:xlon", "BT-A.L"),
        ("7203:xtks", "7203.T"),
        ("MSFT", "MSFT"),
        ("msft", "MSFT"),
    ],
)
def test_exchange_suffix_rule(raw, ticker):
    res = resolve_symbol(raw, None)
    assert (res.status, res.ticker) == ("resolved", ticker)
    assert is_valid_ticker(ticker)


def test_unknown_exchange_is_not_guessed():
    res = resolve_symbol("FOO:xzzz", None)
    assert res.status == "unresolved" and res.ticker is None and "xzzz" in res.reason
    assert res.key == "FOO:XZZZ"


def test_isin_alone_needs_an_override():
    res = resolve_symbol(None, "US0378331005")
    assert res.status == "unresolved" and res.key == "US0378331005"


@pytest.mark.parametrize("raw", ["Apple Inc. Common", "A/B", "A?B", "../x", "X" * 40])
def test_text_that_is_not_a_ticker_is_unresolved(raw):
    assert resolve_symbol(raw, None).status == "unresolved"


def test_overrides_win_by_symbol_then_isin_and_can_mark_manual():
    over = {
        "AAPL:XNAS": SymbolOverride(ticker="AAPL.MX"),
        "US0378331005": SymbolOverride(ticker="APC.DE"),
        "PRIV": SymbolOverride(ticker="priv1", manual=True),
    }
    assert resolve_symbol("AAPL:xnas", "US0378331005", over).ticker == "AAPL.MX"
    assert resolve_symbol("ZZZ:xzzz", "US0378331005", over).ticker == "APC.DE"
    manual = resolve_symbol("priv", None, over)
    assert (manual.status, manual.ticker, manual.via) == ("manual", "PRIV1", "override")


def test_split_and_key_helpers():
    assert split_broker_symbol("A:B:xlon") == ("A:B", "xlon")
    assert split_broker_symbol(" plain ") == ("plain", None)
    assert override_key(" aapl:xnas ", None) == "AAPL:XNAS"


def test_suffix_table_is_data_with_valid_suffixes():
    assert all(s == "" or s.startswith(".") for s in EXCHANGE_SUFFIX.values())
    assert all(k == k.lower() for k in EXCHANGE_SUFFIX)


def test_parse_overrides_validates():
    ok = symbol_map.parse_overrides('{"aapl:xnas": "aapl", "X": {"ticker": "x1", "manual": true}}')
    assert ok["AAPL:XNAS"].ticker == "AAPL" and ok["X"].manual is True
    for bad in ('["a"]', '{"A": 5}', '{"A": "a/b"}', '{"A": {"manual": true}}', "not json", '{"": "A"}'):
        with pytest.raises(ValueError):
            symbol_map.parse_overrides(bad)


async def test_overrides_persist_in_user_settings_and_merge(db, user_id):
    await symbol_map.save_overrides(db, user_id, symbol_map.parse_overrides({"A": "A1"}))
    await symbol_map.save_overrides(db, user_id, symbol_map.parse_overrides({"B": "B1"}))
    assert set(await symbol_map.load_overrides(db, user_id)) == {"A", "B"}
    await symbol_map.save_overrides(db, user_id, symbol_map.parse_overrides({"C": "C1"}), replace=True)
    assert set(await symbol_map.load_overrides(db, user_id)) == {"C"}
