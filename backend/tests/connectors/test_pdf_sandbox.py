"""PDF parsing runs in a limited child: a decompression bomb or a hang cannot hurt the API."""

from __future__ import annotations

import asyncio
import resource
import time
import zlib

import pytest

from app.connectors.base import ParseError, ParseOptions
from app.connectors.pdf_sandbox import extract_pages
from app.connectors.postfinance_pdf import PostfinancePdf
from app.core.config import settings
from tests.connectors.pdf_builder import BANK_LINES, FIXTURES


def bomb_pdf(expanded_mb: int) -> bytes:
    """A small file whose page content stream inflates to `expanded_mb` megabytes."""
    packer = zlib.compressobj(9)
    chunk = b" " * (1024 * 1024)
    stream = b"".join(packer.compress(chunk) for _ in range(expanded_mb)) + packer.flush()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    return bytes(out)


def test_a_normal_statement_still_parses_through_the_child():
    data = (FIXTURES / "statement.pdf").read_bytes()
    pages = extract_pages(data, 60)
    assert any("Kontoauszug" in p for p in pages)
    assert BANK_LINES[0] in "\n".join(pages)
    assert PostfinancePdf().parse(data, ParseOptions())


def test_garbage_is_a_parse_error():
    with pytest.raises(ParseError):
        extract_pages(b"%PDF-1.4 not really", 60)


def test_page_limit_message_survives():
    data = (FIXTURES / "statement.pdf").read_bytes()
    with pytest.raises(ParseError, match="too many pages"):
        extract_pages(data, 0)


def test_decompression_bomb_is_refused_and_the_parent_stays_small(monkeypatch):
    monkeypatch.setattr(settings, "PDF_PARSE_MEMORY_MB", 300)
    pdf = bomb_pdf(900)  # 900 MB inflated, a few hundred KB on disk
    assert len(pdf) < 5 * 1024 * 1024
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # KB
    with pytest.raises(ParseError):
        PostfinancePdf().parse(pdf, ParseOptions())
    grown_mb = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) / 1024
    assert grown_mb < 200  # the parent never inflated the stream itself


@pytest.mark.parametrize("hook", ["hang", "alloc"])
async def test_hanging_or_exploding_child_is_killed_and_the_loop_stays_responsive(monkeypatch, hook):
    monkeypatch.setenv("PDF_WORKER_TEST_HOOK", hook)
    monkeypatch.setattr(settings, "PDF_PARSE_TIMEOUT_SECONDS", 2)
    data = (FIXTURES / "statement.pdf").read_bytes()
    ticks = 0

    async def heartbeat():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.05)
            ticks += 1

    beat = asyncio.create_task(heartbeat())
    started = time.monotonic()
    with pytest.raises(ParseError):
        await asyncio.to_thread(PostfinancePdf().parse, data, ParseOptions())
    elapsed = time.monotonic() - started
    beat.cancel()
    assert elapsed < 6  # killed at the timeout, not left running
    if hook == "hang":
        assert ticks >= 20  # the event loop kept running while the child hung
