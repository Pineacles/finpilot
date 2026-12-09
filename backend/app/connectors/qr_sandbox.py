"""Find QR codes in an uploaded image or PDF in a child process with hard limits.

The same approach as `pdf_sandbox`: the upload is untrusted, so decoding runs in `qr_worker` with an
address-space limit, a CPU limit and a wall-clock timeout after which the child is killed. Nothing leaves
the machine; the decoder reads pixels only."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from app.core.config import settings

WORKER = Path(__file__).with_name("qr_worker.py")
UNREADABLE = "The file is not a readable image or PDF"
MAX_OUTPUT_BYTES = 64 * 1024


class QrScanError(Exception):
    """The file could not be read, or took too long; the message is safe to show."""


def scan(data: bytes) -> list[str]:
    """The text of every QR code found (up to 8), or `QrScanError`."""
    timeout = settings.PDF_PARSE_TIMEOUT_SECONDS
    cmd = [sys.executable, "-P", str(WORKER), str(settings.PDF_PARSE_MEMORY_MB), str(timeout)]
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            cmd, input=data, capture_output=True, timeout=timeout, check=False, close_fds=True, cwd=None
        )
    except subprocess.TimeoutExpired as exc:
        raise QrScanError("The file took too long to read") from exc
    except OSError as exc:
        raise QrScanError(UNREADABLE) from exc
    if proc.returncode != 0 or len(proc.stdout) > MAX_OUTPUT_BYTES:
        raise QrScanError(UNREADABLE)
    try:
        result = json.loads(proc.stdout)
    except ValueError as exc:
        raise QrScanError(UNREADABLE) from exc
    if not isinstance(result, dict):
        raise QrScanError(UNREADABLE)
    if isinstance(result.get("error"), str):
        raise QrScanError(result["error"])
    texts = result.get("texts")
    if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
        raise QrScanError(UNREADABLE)
    return texts
