"""Format optional page markers for paginated conversions."""

from __future__ import annotations


def page_marker(page_number: int) -> str:
    """Return the standalone marker for a one-based original page number."""
    if page_number < 1:
        raise ValueError("page_number must be one-based")
    return f"=========== Page {page_number} ================"
