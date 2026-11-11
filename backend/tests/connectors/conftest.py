"""Fixtures for the pure connector tests (no database)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.connectors.base import ParseOptions

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


@pytest.fixture
def fixture_bytes():
    def read(relative: str) -> bytes:
        return (FIXTURES / relative).read_bytes()

    return read


@pytest.fixture
def options() -> ParseOptions:
    return ParseOptions(currency="CHF")
