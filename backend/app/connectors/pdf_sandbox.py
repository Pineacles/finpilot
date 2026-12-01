"""Run PDF text extraction in a child process with hard limits.

PDFs come from untrusted uploads and pdfminer will happily inflate a few kilobytes into
gigabytes or spin on a crafted file. The extraction therefore runs in `pdf_worker` with an
address-space limit (`resource.setrlimit` in the child), a CPU limit, and a wall-clock timeout
after which the child is killed. Any failure is a `ParseError`; the parent never holds more than
the bounded JSON the child printed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from app.connectors.base import ParseError, ParseOptions
from app.core.config import settings

WORKER = Path(__file__).with_name("pdf_worker.py")
UNREADABLE = "The file is not a readable PDF"
MAX_OUTPUT_BYTES = 40 * 1024 * 1024


def extract_pages(data: bytes, max_pages: int) -> list[str]:
    """The text of each page, or `ParseError` when the PDF is unreadable, too big or too slow."""
    timeout = settings.PDF_PARSE_TIMEOUT_SECONDS
    cmd = [
        sys.executable,
        "-P",  # do not put the worker's directory on sys.path
        str(WORKER),
        str(settings.PDF_PARSE_MEMORY_MB),
        str(timeout),
        str(max_pages),
    ]
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            cmd,
            input=data,
            capture_output=True,
            timeout=timeout,
            check=False,
            close_fds=True,
            cwd=None,
        )
    except subprocess.TimeoutExpired as exc:  # run() kills the child before raising
        raise ParseError("The PDF took too long to read") from exc
    except OSError as exc:
        raise ParseError(UNREADABLE) from exc
    if proc.returncode != 0 or len(proc.stdout) > MAX_OUTPUT_BYTES:
        raise ParseError(UNREADABLE)
    try:
        result = json.loads(proc.stdout)
    except ValueError as exc:
        raise ParseError(UNREADABLE) from exc
    if not isinstance(result, dict):
        raise ParseError(UNREADABLE)
    error = result.get("error")
    if isinstance(error, str):
        raise ParseError(error)
    pages = result.get("pages")
    if not isinstance(pages, list) or not all(isinstance(p, str) for p in pages):
        raise ParseError(UNREADABLE)
    return pages


def page_texts(data: bytes, options: ParseOptions) -> list[str]:
    """The page texts a PDF connector parses: those the caller extracted already, else extract now."""
    if options.pdf_pages is not None:
        return list(options.pdf_pages)
    return extract_pages(data, options.max_pdf_pages)
