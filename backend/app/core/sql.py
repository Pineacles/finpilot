"""Helpers for building SQL pattern text from user input."""

LIKE_ESCAPE = "\\"


def escape_like(text: str) -> str:
    """Escape `\\`, `%` and `_` so user text matches literally inside a LIKE or ILIKE pattern.

    Use together with `escape=LIKE_ESCAPE`: `col.ilike(f"%{escape_like(term)}%", escape=LIKE_ESCAPE)`."""
    return (
        text.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", LIKE_ESCAPE + "%")
        .replace("_", LIKE_ESCAPE + "_")
    )
