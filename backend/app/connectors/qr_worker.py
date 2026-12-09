"""Child process that finds QR codes in an uploaded image or PDF.

Run only by `qr_sandbox`, with hard limits (address space and CPU set here, wall clock by the parent).
Reads the file from stdin, prints one JSON object: `{"texts": [...]}` or `{"error": "..."}`. The decoder
works on pixels only, so nothing the file says can make it open a path or a URL."""

from __future__ import annotations

import io
import json
import os
import resource
import sys
import time

MAX_PIXELS = 40_000_000
MAX_PAGES = 3
PDF_SCALE = 4.0  # 72 dpi times 4: a 46 mm QR code is about 520 pixels wide
MAX_TEXTS = 8
MAX_TEXT_CHARS = 2000
NOT_READABLE = "The file is not a readable image or PDF"


def _limit(memory_mb: int, cpu_seconds: int) -> None:
    limit = memory_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))


def _test_hook() -> None:
    if os.environ.get("ENVIRONMENT") != "test":
        return
    if os.environ.get("QR_WORKER_TEST_HOOK") == "hang":
        while True:
            time.sleep(1)


def _decode(image: object, texts: list[str]) -> None:
    import zxingcpp

    for result in zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode):
        text = result.text
        if text and text not in texts and len(text) <= MAX_TEXT_CHARS:
            texts.append(text)


def _images(data: bytes) -> list[object]:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    if data[:5] == b"%PDF-":
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(data)
        out: list[object] = []
        for index in range(min(len(pdf), MAX_PAGES)):
            page = pdf[index]
            width, height = page.get_size()
            if width * height * PDF_SCALE * PDF_SCALE > MAX_PIXELS:
                continue
            out.append(page.render(scale=PDF_SCALE).to_pil().convert("L"))
        return out
    image = Image.open(io.BytesIO(data))
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("too many pixels")
    return [image.convert("L")]


def extract(data: bytes) -> dict[str, object]:
    try:
        texts: list[str] = []
        for image in _images(data):
            _decode(image, texts)
            if len(texts) >= MAX_TEXTS:
                break
        return {"texts": texts[:MAX_TEXTS]}
    except MemoryError:
        return {"error": NOT_READABLE}
    except Exception:  # PIL, pdfium and zxing raise many unrelated types for damaged files
        return {"error": NOT_READABLE}


def main() -> int:
    memory_mb, cpu_seconds = (int(a) for a in sys.argv[1:3])
    data = sys.stdin.buffer.read()
    _limit(memory_mb, cpu_seconds)
    _test_hook()
    sys.stdout.write(json.dumps(extract(data)))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
