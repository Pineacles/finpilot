"""Pages of the agent API: the limits live in `limits`, the envelope in `schemas.agent.Page`."""

from collections.abc import Sequence

from app.schemas.agent import Page


def slice_page[T](items: Sequence[T], limit: int, offset: int) -> Page[T]:
    """One page of an already ordered list (small per-user collections: budgets, goals, categories)."""
    return Page.of(list(items[offset : offset + limit]), len(items), limit, offset)
