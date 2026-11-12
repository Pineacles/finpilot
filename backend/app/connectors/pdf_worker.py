"""Child process that extracts the text of a PDF (see `pdf_sandbox`).

Reads the PDF bytes from stdin, applies an address-space and CPU limit to itself, and writes one
JSON document to stdout: `{"pages": [...]}` or `{"error": "<message>"}`. A PDF built to expand
hugely or to loop forever dies here (MemoryError, a signal, or the parent's wall-clock kill)
instead of taking the API down.

Test hook: with ENVIRONMENT=test, PDF_WORKER_TEST_HOOK=hang sleeps forever and =alloc tries to
allocate far more memory than any limit.
"""

from __future__ import annotations

import io
import json
import os
import resource
import sys
import time

MAX_TOTAL_CHARS = 8_000_000
NOT_READABLE = "The file is not a readable PDF"


def _limit(memory_mb: int, cpu_seconds: int) -> None:
    limit = memory_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))


def _test_hook() -> None:
    if os.environ.get("ENVIRONMENT") != "test":
        return
    hook = os.environ.get("PDF_WORKER_TEST_HOOK", "")
    if hook == "hang":
        while True:
            time.sleep(1)
    if hook == "alloc":
        _ = bytearray(64 * 1024 * 1024 * 1024)


def extract(data: bytes, max_pages: int) -> dict[str, object]:
    import pdfplumber  # imported here so the address-space limit already applies

    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > max_pages:
                return {"error": f"The PDF has too many pages (limit {max_pages})"}
            pages: list[str] = []
            total = 0
            for page in pdf.pages:
                text = page.extract_text() or ""
                total += len(text)
                if total > MAX_TOTAL_CHARS:
                    return {"error": "The PDF holds too much text"}
                pages.append(text)
            return {"pages": pages}
    except MemoryError:
        return {"error": NOT_READABLE}
    except Exception:  # pdfminer raises many unrelated types for damaged files
        return {"error": NOT_READABLE}


def main() -> int:
    memory_mb, cpu_seconds, max_pages = (int(a) for a in sys.argv[1:4])
    data = sys.stdin.buffer.read()
    _limit(memory_mb, cpu_seconds)
    _test_hook()
    sys.stdout.write(json.dumps(extract(data, max_pages)))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
