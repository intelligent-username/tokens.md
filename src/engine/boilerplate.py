"""Cross-page boilerplate detection for paginated Markdown (pymupdf4llm output).

Two removal tiers, both frequency-based over normalized lines:

- Tier 1 (unconditional): bare page numbers, on any document with >= 2 pages,
  corroborated on >= 2 distinct pages.
- Tier 2 (budget-gated via ``full=True``): running headers, footers, and
  watermarks repeated on >= 60% of pages of documents with >= 4 pages.

Single-page documents are never modified.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence

from .page_separators import page_marker

#: pymupdf4llm joins per-page Markdown with this delimiter.
PAGE_DELIMITER = "\n-----\n"

_DIGITS_RE = re.compile(r"\d+")
_WS_RE = re.compile(r"\s+")
_EDGE_NOISE_RE = re.compile(r"^[\s>\-*•·|]+|[\s|*.:]+$")


def _is_page_number_candidate(text: str) -> bool:
    """Return True if line looks like a page number indicator."""
    cleaned = re.sub(r"^(page|pg|p)\b[.:\s]*", "", text, flags=re.IGNORECASE).strip()
    return bool(cleaned and re.fullmatch(r"[\d\s\-/|#.]+", cleaned))


def normalize_line(line: str) -> str:
    """Return the canonical fingerprint key for a line.

    Lowercases, strips markdown edge noise (bullets, quotes, emphasis,
    trailing punctuation), collapses whitespace, and replaces digits
    with ``#`` for page number lines so "Page 12" and "page  13" collide.
    """
    text = _EDGE_NOISE_RE.sub("", line.strip().lower())
    if _is_page_number_candidate(text):
        text = _DIGITS_RE.sub(lambda m: "#" * len(m.group(0)), text)
    return _WS_RE.sub(" ", text)


def _is_page_number(normalized: str) -> bool:
    """Return True for lines that are purely a digit/page placeholder.

    Matches "#", "##", "page #", "- #", and similar; requires at least one "#".
    """
    cleaned = re.sub(r"^(page|pg|p)\b[.:\s]*", "", normalized, flags=re.IGNORECASE).strip()
    return "#" in cleaned and set(cleaned) <= {"#", "-", " ", "/", "|", "."}


def find_boilerplate_keys(pages: list[str], *, full: bool, min_full_pages: int = 4, threshold: float = 0.6, max_len: int = 120) -> set[str]:
    """Return the set of normalized-line keys to remove across all pages.

    Tier 1 (page numbers) needs corroboration from >= 2 pages. Tier 2 (full
    furniture) additionally requires ``full=True``, at least ``min_full_pages``
    pages, presence on >= ``threshold`` fraction of pages, and a normalized
    length of at most ``max_len`` characters.
    """
    line_pages: dict[str, set[int]] = defaultdict(set)
    for i, page in enumerate(pages):
        for raw in page.splitlines():
            if raw.strip() and not raw.lstrip().startswith("#"):
                line_pages[normalize_line(raw)].add(i)

    total = len(pages)
    banned = {n for n, pgs in line_pages.items() if _is_page_number(n) and len(pgs) >= 2}

    if full and total >= min_full_pages:
        banned |= {n for n, pgs in line_pages.items() if len(pgs) >= threshold * total and 0 < len(n) <= max_len}
    return banned


_PAGE_SPLIT_RE = re.compile(r"\n+[-*_]{3,}\n+|\x0c")


def join_pages(pages: Sequence[str], *, page_numbers: Sequence[int] | None = None) -> str:
    """Join page bodies with the internal delimiter, optionally prefixed by markers."""
    if page_numbers is None:
        return PAGE_DELIMITER.join(pages)
    if len(page_numbers) != len(pages):
        raise ValueError("page_numbers must match the number of pages")
    marked: list[str] = []
    for number, page in zip(page_numbers, pages):
        marker = page_marker(number)
        marked.append(f"{marker}\n\n{page}" if page else marker)
    return PAGE_DELIMITER.join(marked)


def strip_boilerplate(text: str, *, full: bool = False, page_numbers: Sequence[int] | None = None) -> str:
    """Remove fingerprinted boilerplate lines from paginated Markdown.

    Splits ``text`` on the pymupdf4llm page delimiter, fingerprints lines
    across pages, removes banned lines (never inside code fences, never
    headings), and rejoins with the same delimiter. Returns ``text``
    unchanged for single-page input or when detection is unreliable
    (>50% of the document would be removed).

    When ``page_numbers`` is supplied, the page bodies keep their original
    one-based page identities through screening and markers are added only
    after stripping, so repeated page markers never count as boilerplate.
    """
    if page_numbers is not None and len(page_numbers) == 0:
        if text:
            raise ValueError("page_numbers must match the number of pages")
        return ""
    if PAGE_DELIMITER in text:
        pages = text.split(PAGE_DELIMITER)
    else:
        pages = _PAGE_SPLIT_RE.split(text)
    if page_numbers is not None and len(page_numbers) != len(pages):
        raise ValueError("page_numbers must match the number of pages")
    stripped = _strip_boilerplate_pages(pages, full=full, original_length=len(text))
    if page_numbers is None and stripped == pages:
        return text
    return join_pages(stripped, page_numbers=page_numbers)


def strip_boilerplate_pages(pages: list[str], *, full: bool = False) -> list[str]:
    """Remove repeated boilerplate while preserving explicit page boundaries."""
    return _strip_boilerplate_pages(pages, full=full, original_length=len(PAGE_DELIMITER.join(pages)))


def _strip_boilerplate_pages(pages: list[str], *, full: bool, original_length: int) -> list[str]:
    if len(pages) < 2:
        return pages
    banned = find_boilerplate_keys(pages, full=full)
    if not banned:
        return pages
    out_pages = [_strip_page(page, banned) for page in pages]
    if len(PAGE_DELIMITER.join(out_pages)) < original_length // 3:
        return pages
    return out_pages


def _strip_page(page: str, banned: set[str]) -> str:
    kept: list[str] = []
    in_fence = False
    for line in page.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            kept.append(line)
            continue
        if in_fence or normalize_line(line) not in banned:
            kept.append(line)
    return "\n".join(kept)
