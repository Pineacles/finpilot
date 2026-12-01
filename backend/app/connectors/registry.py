"""Connector registry: lookup by code, content sniffing, and which connectors are enabled.

Connectors are optional. `CONNECTORS_DISABLED` (comma-separated codes) hides statement
connectors; live connectors are enabled by the user's own settings (filled in the UI).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from app.connectors.base import LiveConnector, ParseError, ParseOptions, StatementConnector
from app.connectors.generic_csv import GenericCsv
from app.connectors.pdf_sandbox import extract_pages
from app.connectors.postfinance_csv import PostfinanceCsv
from app.connectors.postfinance_pdf import PostfinancePdf
from app.connectors.valiant_camt053 import ValiantCamt053
from app.connectors.valiant_csv import ValiantCsv
from app.connectors.valiant_mail import ValiantMail
from app.connectors.viseca_csv import VisecaCsv
from app.connectors.viseca_notification import VisecaNotification
from app.connectors.viseca_pdf import VisecaPdf

SNIFF_BYTES = 8192
MIN_SNIFF_SCORE = 0.5


class _HasDisabled(Protocol):
    CONNECTORS_DISABLED: str


# Order breaks ties between equal sniff scores (most specific formats first).
STATEMENT_CONNECTORS: tuple[StatementConnector, ...] = (
    ValiantCamt053(),
    VisecaCsv(),
    PostfinanceCsv(),
    ValiantCsv(),
    VisecaPdf(),
    PostfinancePdf(),
    GenericCsv(),
)

# Each entry is enabled by its own user settings (`enabled_live_connectors`); an event source
# (`LiveEvent.source`, also the `ingest_source` of a phone key) belongs to exactly one of them.
LIVE_CONNECTORS: tuple[LiveConnector, ...] = (ValiantMail(), VisecaNotification())


def disabled_codes(settings: _HasDisabled) -> frozenset[str]:
    return frozenset(c.strip() for c in settings.CONNECTORS_DISABLED.split(",") if c.strip())


def enabled_statement_connectors(settings: _HasDisabled) -> list[StatementConnector]:
    hidden = disabled_codes(settings)
    return [c for c in STATEMENT_CONNECTORS if c.code not in hidden]


def get_statement_connector(code: str, settings: _HasDisabled) -> StatementConnector:
    """The enabled connector with this code; `ParseError` when unknown or disabled."""
    for connector in enabled_statement_connectors(settings):
        if connector.code == code:
            return connector
    raise ParseError("Unknown or disabled import format")


def sniff(filename: str, head: bytes, settings: _HasDisabled) -> StatementConnector | None:
    """The enabled connector that claims the file most confidently, or None below the threshold."""
    best: StatementConnector | None = None
    best_score = 0.0
    for connector in enabled_statement_connectors(settings):
        score = connector.sniff(filename, head[:SNIFF_BYTES])
        if score > best_score:
            best, best_score = connector, score
    return best if best_score >= MIN_SNIFF_SCORE else None


def sniff_file(filename: str, data: bytes, settings: _HasDisabled) -> StatementConnector | None:
    """`sniff` for a whole file. The head of a PDF says nothing about its layout, so a PDF is read
    (in the sandboxed extractor) and the connectors that can score text
    (`sniff_text`) judge it; the others keep their head score. A Viseca bill therefore never falls
    to the PostFinance parser, which claims every PDF by its head."""
    head = data[:SNIFF_BYTES]
    if not head.startswith(b"%PDF"):
        return sniff(filename, head, settings)
    connectors = enabled_statement_connectors(settings)
    if not any(hasattr(c, "sniff_text") for c in connectors):
        return sniff(filename, head, settings)
    try:
        text = "\n".join(extract_pages(data, ParseOptions().max_pdf_pages))
    except ParseError:
        return sniff(filename, head, settings)
    best: StatementConnector | None = None
    best_score = 0.0
    for connector in connectors:
        scorer = getattr(connector, "sniff_text", None)
        score = scorer(text) if scorer is not None else connector.sniff(filename, head)
        if score > best_score:
            best, best_score = connector, score
    return best if best_score >= MIN_SNIFF_SCORE else None


def live_connector_for_source(source: str) -> LiveConnector | None:
    """The live connector that produces events of this source, or None for an unknown source."""
    for connector in LIVE_CONNECTORS:
        if source in connector.sources:
            return connector
    return None


def live_sources() -> frozenset[str]:
    return frozenset(source for connector in LIVE_CONNECTORS for source in connector.sources)


def enabled_live_connectors(
    user_settings: Mapping[str, str], disabled: frozenset[str] = frozenset()
) -> list[LiveConnector]:
    """Live connectors whose settings the user has filled in.

    A live connector is configured when `<code>.sender` or `<code>.enabled` is set; the settings
    keys are owned by the live-ingest package, which fills `LIVE_CONNECTORS`.
    """
    return [
        c
        for c in LIVE_CONNECTORS
        if c.code not in disabled
        and (user_settings.get(f"{c.code}.enabled") or user_settings.get(f"{c.code}.sender"))
    ]
