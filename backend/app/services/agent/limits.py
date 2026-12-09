"""The limits of the agent API, in one place. `GET /api/agent/docs` publishes them."""

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200  # every list route
MAX_BULK_IDS = 100  # ids per bulk call (categorize, delete): more is refused, never truncated
MAX_BUDGET_LINES = 60  # lines per budget preview or apply call
MAX_BUDGET_AMOUNT = 1_000_000  # per period, in the budget's currency
MAX_NOTES = 1000
MAX_UPLOAD_MB = 20
IDEMPOTENCY_HOURS = 24
IDEMPOTENCY_KEY_MAX = 128

READ_PER_MINUTE = 300  # per key
WRITE_PER_MINUTE = 120  # per key: a card of twenty rules is about sixty writes


def published() -> dict[str, object]:
    """The limits as the docs show them."""
    return {
        "page_size_default": DEFAULT_PAGE_SIZE,
        "page_size_max": MAX_PAGE_SIZE,
        "bulk_ids_max": MAX_BULK_IDS,
        "budget_lines_max": MAX_BUDGET_LINES,
        "budget_amount_max": MAX_BUDGET_AMOUNT,
        "upload_max_mb": MAX_UPLOAD_MB,
        "rate_limit_read_per_minute_per_key": READ_PER_MINUTE,
        "rate_limit_write_per_minute_per_key": WRITE_PER_MINUTE,
        "idempotency_window_hours": IDEMPOTENCY_HOURS,
    }
