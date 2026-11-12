"""Per-key rate limits of the agent API: a `read` and a `write` bucket (sliding window of a minute).

In memory, like the rest of the rate limiting: the API runs with one worker. A key that is over its
limit gets 429 with `Retry-After`; other keys are not affected.
"""

import time
from collections import deque

from app.services.agent import limits

WINDOW_SECONDS = 60.0

_hits: dict[tuple[str, str], deque[float]] = {}


class RateLimited(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many requests")
        self.retry_after = retry_after


def limit_for(bucket: str) -> int:
    return limits.WRITE_PER_MINUTE if bucket == "write" else limits.READ_PER_MINUTE


def check(key_id: str, bucket: str, now: float | None = None) -> None:
    """Count one request of `key_id` in `bucket` (`read` or `write`); `RateLimited` when over."""
    moment = time.monotonic() if now is None else now
    window = _hits.setdefault((key_id, bucket), deque())
    while window and moment - window[0] >= WINDOW_SECONDS:
        window.popleft()
    if len(window) >= limit_for(bucket):
        raise RateLimited(max(1, int(WINDOW_SECONDS - (moment - window[0])) + 1))
    window.append(moment)


def reset() -> None:
    _hits.clear()
