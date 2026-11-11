from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.connectors import registry
from app.connectors.base import ParseError

CASES = [
    ("camt053/statement.xml", "valiant_camt053"),
    ("viseca/export.csv", "viseca_csv"),
    ("valiant/export.csv", "valiant_csv"),
    ("postfinance/export.csv", "postfinance_csv"),
    ("postfinance/statement.pdf", "postfinance_pdf"),
    ("postfinance/card_bill.pdf", "postfinance_pdf"),
]
NONE_DISABLED = SimpleNamespace(CONNECTORS_DISABLED="")


@pytest.mark.parametrize(("path", "code"), CASES)
def test_sniff_picks_connector(fixture_bytes, path, code):
    connector = registry.sniff(path.rsplit("/", 1)[1], fixture_bytes(path), NONE_DISABLED)
    assert connector is not None
    assert connector.code == code


def test_sniff_unknown_file_is_none(fixture_bytes):
    assert registry.sniff("x.csv", fixture_bytes("generic/export.csv"), NONE_DISABLED) is None
    assert registry.sniff("x.txt", b"hello", NONE_DISABLED) is None


def test_disabled_connector_hidden(fixture_bytes):
    settings = SimpleNamespace(CONNECTORS_DISABLED=" viseca_csv , generic_csv ")
    codes = [c.code for c in registry.enabled_statement_connectors(settings)]
    assert "viseca_csv" not in codes and "generic_csv" not in codes
    assert "valiant_camt053" in codes
    assert registry.sniff("export.csv", fixture_bytes("viseca/export.csv"), settings) is None
    with pytest.raises(ParseError):
        registry.get_statement_connector("viseca_csv", settings)
    assert registry.get_statement_connector("valiant_csv", settings).code == "valiant_csv"


def test_codes_unique_and_policies_set():
    codes = [c.code for c in registry.STATEMENT_CONNECTORS]
    assert len(codes) == len(set(codes))
    viseca = registry.get_statement_connector("viseca_csv", NONE_DISABLED)
    assert viseca.MATCH_POLICY.pending_ttl_days == 40
    assert (
        registry.get_statement_connector("valiant_camt053", NONE_DISABLED).MATCH_POLICY.pending_ttl_days == 10
    )


def test_live_connectors_default_empty():
    assert registry.enabled_live_connectors({}) == []
