"""Primary converter backed by pymupdf4llm, with a vanilla-pymupdf fallback.

Handles PDF, e-books, images, and plain text that PyMuPDF can open natively.
On platforms where pymupdf4llm cannot be installed (currently Windows ARM64,
because its pinned ``pymupdf-layout`` C-extension ships no ``win_arm64``
wheel), conversion falls back to a bare-bones vanilla-pymupdf extractor.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Sequence
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType
from typing import Any, cast

from ..deps import MissingDependencyError, require
from ..engine.boilerplate import PAGE_DELIMITER, join_pages, strip_boilerplate
from ..registry import Converter, UnsupportedFormatError

#: Formats pymupdf4llm / pymupdf can open natively without extra config.
PYMUPDF_EXTENSIONS = frozenset({".pdf", ".epub", ".mobi", ".xps", ".oxps", ".fb2", ".cbz", ".txt"})


def _load_pymupdf4llm() -> ModuleType | None:
    """Return the ``pymupdf4llm`` module, or ``None`` if it is not installed.

    pymupdf4llm is unavailable on platforms where its pinned C-extension
    ``pymupdf-layout`` has no wheel (currently Windows ARM64). Callers fall
    back to :func:`_pdf_to_markdown_fallback` in that case.
    """
    try:
        return cast(ModuleType, require("pymupdf4llm", "conversion"))
    except MissingDependencyError:
        return None


def build_markdown_kwargs(*, strip_headers_footers: bool = False, page_chunks: bool = False, write_images: bool = False, image_path: str | Path | None = None, pages: list[int] | None = None, output_dir: Path | None = None, stem: str = "", **kwargs: Any) -> dict[str, Any]:
    """Build the keyword arguments forwarded to ``pymupdf4llm.to_markdown``."""
    kwargs.pop("page_separators", None)
    # Avoid PyMuPDF's shell-based Tesseract discovery when no OCR engine is installed.
    if not any(key in kwargs for key in ("use_ocr", "force_ocr", "ocr_function")) and not (os.environ.get("TESSDATA_PREFIX") or shutil.which("tesseract") or find_spec("rapidocr") or find_spec("rapidocr_onnxruntime")):
        kwargs["use_ocr"] = False
    markdown_kwargs: dict[str, Any] = {"header": not strip_headers_footers, "footer": not strip_headers_footers, "page_chunks": page_chunks, "write_images": write_images, **kwargs}

    if pages is not None:
        markdown_kwargs["pages"] = pages

    if write_images:
        if image_path is None:
            if output_dir is None or not stem:
                raise ValueError("image_path required when output_dir/stem unavailable")
            image_path = output_dir / f"{stem}_images"
        else:
            image_path = Path(image_path)
        image_path.mkdir(parents=True, exist_ok=True)
        markdown_kwargs["image_path"] = str(image_path)

    return markdown_kwargs


def _is_paginated_path(path: Path) -> bool:
    """Return False for plain-text inputs that have no real page structure."""
    return path.suffix.lower() != ".txt"


def _selection_numbers(pages: Sequence[int] | None, count: int) -> list[int]:
    """Map chunk positions to original one-based page numbers."""
    if pages is None:
        return list(range(1, count + 1))
    numbers = [index + 1 for index in pages[:count]]
    if len(numbers) < count:
        numbers.extend(range(len(numbers) + 1, count + 1))
    return numbers


def _metadata_page_number(metadata: Any) -> int | None:
    if not isinstance(metadata, dict):
        return None
    for key in ("page_number", "page"):
        value = metadata.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            return value
    return None


def _entries_from_chunks(raw: Sequence[Any], pages: Sequence[int] | None) -> list[tuple[int, str]]:
    """Pair each chunk with its original one-based page number."""
    selected = _selection_numbers(pages, len(raw))
    entries: list[tuple[int, str]] = []
    for index, chunk in enumerate(raw):
        if isinstance(chunk, dict):
            text = chunk.get("text", "")
            page_number = _metadata_page_number(chunk.get("metadata"))
        else:
            text = str(chunk)
            page_number = None
        if page_number is None:
            page_number = selected[index]
        entries.append((page_number, text if isinstance(text, str) else str(text)))
    return entries


def _entries_from_text(raw: str, pages: Sequence[int] | None) -> list[tuple[int, str]]:
    texts = raw.split(PAGE_DELIMITER) if PAGE_DELIMITER in raw else [raw]
    numbers = _selection_numbers(pages, len(texts))
    return list(zip(numbers, texts))


def _finalize_pages(entries: Sequence[tuple[int, str]], *, keep_boilerplate: bool, full_boilerplate_strip: bool, page_separators: bool) -> str:
    """Strip boilerplate against unmarked page bodies, then add markers."""
    if not entries:
        return ""
    texts = [text for _, text in entries]
    numbers = [number for number, _ in entries]
    if not keep_boilerplate:
        joined = PAGE_DELIMITER.join(texts)
        if page_separators:
            return strip_boilerplate(joined, full=full_boilerplate_strip, page_numbers=numbers)
        return strip_boilerplate(joined, full=full_boilerplate_strip)
    if page_separators:
        return join_pages(texts, page_numbers=numbers)
    return PAGE_DELIMITER.join(texts)


def pdf_to_markdown(
    pdf_path: str | Path, *, strip_headers_footers: bool = False, keep_boilerplate: bool = False, full_boilerplate_strip: bool = False, write_images: bool = False, image_path: str | Path | None = None, pages: list[int] | None = None, page_separators: bool = False, **kwargs: Any
) -> str:
    """Convert a single file to Markdown and return it as a string.

    This is the string-returning entry point used by ``clip`` and ``watch``.
    Uses pymupdf4llm when available; falls back to vanilla pymupdf otherwise.
    Unless ``keep_boilerplate`` is set, repeated page numbers are always
    removed and, when ``full_boilerplate_strip`` is set, repeated running
    headers/footers/watermarks are removed as well. Opt-in ``page_separators``
    inserts standalone original-page markers after boilerplate stripping.
    """
    pdf_path = Path(pdf_path)
    kwargs.pop("page_separators", None)
    effective_page_separators = page_separators and _is_paginated_path(pdf_path)
    pymupdf4llm = _load_pymupdf4llm()
    if pymupdf4llm is None:
        try:
            entries = _extract_fallback_pages(pdf_path, pages)
        except UnsupportedFormatError:
            raise
        except Exception:
            if pdf_path.suffix.lower() == ".pdf":
                raise UnsupportedFormatError(f"Could not convert PDF {pdf_path.name}") from None
            raise
        return _finalize_pages(entries, keep_boilerplate=keep_boilerplate, full_boilerplate_strip=full_boilerplate_strip, page_separators=effective_page_separators)

    if write_images and image_path is None:
        import tempfile

        image_path = Path(tempfile.mkdtemp(prefix="tmd_images_"))
    markdown_kwargs = build_markdown_kwargs(strip_headers_footers=strip_headers_footers, write_images=write_images, image_path=image_path, pages=pages, page_chunks=True, **kwargs)
    try:
        raw = pymupdf4llm.to_markdown(str(pdf_path), **markdown_kwargs)
    except UnsupportedFormatError:
        raise
    except Exception:
        if pdf_path.suffix.lower() == ".pdf":
            raise UnsupportedFormatError(f"Could not convert PDF {pdf_path.name}") from None
        raise
    if isinstance(raw, list):
        entries = _entries_from_chunks(raw, pages)
        return _finalize_pages(entries, keep_boilerplate=keep_boilerplate, full_boilerplate_strip=full_boilerplate_strip, page_separators=effective_page_separators)
    if isinstance(raw, str):
        if effective_page_separators:
            entries = _entries_from_text(raw, pages)
            return _finalize_pages(entries, keep_boilerplate=keep_boilerplate, full_boilerplate_strip=full_boilerplate_strip, page_separators=True)
        result = raw
        if not keep_boilerplate:
            result = strip_boilerplate(result, full=full_boilerplate_strip)
        return result
    raise UnsupportedFormatError(f"pymupdf4llm returned non-string output for {pdf_path.name}")


class PymupdfConverter(Converter):
    """Converts PDF / e-book / image / text files via pymupdf4llm."""

    extensions = PYMUPDF_EXTENSIONS
    name = "pymupdf"

    def convert(self, input_path: Path, output_dir: Path, **kwargs: Any) -> Path:
        output_dir.mkdir(parents=True, exist_ok=True)
        page_chunks = bool(kwargs.pop("page_chunks", False))
        keep_boilerplate = bool(kwargs.pop("keep_boilerplate", False))
        full_boilerplate_strip = bool(kwargs.pop("full_boilerplate_strip", False))
        page_separators = bool(kwargs.pop("page_separators", False))
        effective_page_separators = page_separators and _is_paginated_path(input_path)
        pages = kwargs.get("pages")

        pymupdf4llm = _load_pymupdf4llm()
        if pymupdf4llm is None:
            try:
                entries = _extract_fallback_pages(input_path, pages)
            except UnsupportedFormatError:
                raise
            except Exception:
                if input_path.suffix.lower() == ".pdf":
                    raise UnsupportedFormatError(f"Could not convert PDF {input_path.name}") from None
                result = input_path.read_text(encoding="utf-8", errors="replace")
                if not keep_boilerplate:
                    result = strip_boilerplate(result, full=full_boilerplate_strip)
            else:
                result = _finalize_pages(entries, keep_boilerplate=keep_boilerplate, full_boilerplate_strip=full_boilerplate_strip, page_separators=effective_page_separators)
            output_path = output_dir / f"{input_path.stem}.md"
            output_path.write_text(result, encoding="utf-8")
            return output_path

        if page_chunks:
            markdown_kwargs = build_markdown_kwargs(output_dir=output_dir, stem=input_path.stem, page_chunks=True, **kwargs)
            try:
                chunk_result = pymupdf4llm.to_markdown(str(input_path), **markdown_kwargs)
            except UnsupportedFormatError:
                raise
            except Exception:
                if input_path.suffix.lower() == ".pdf":
                    raise UnsupportedFormatError(f"Could not convert PDF {input_path.name}") from None
                chunk_result = [input_path.read_text(encoding="utf-8", errors="replace")]
            output_path = output_dir / f"{input_path.stem}_chunks.json"
            output_path.write_text(json.dumps(chunk_result, indent=2, ensure_ascii=False), encoding="utf-8")
            return output_path

        markdown_kwargs = build_markdown_kwargs(output_dir=output_dir, stem=input_path.stem, page_chunks=True, **kwargs)
        try:
            raw = pymupdf4llm.to_markdown(str(input_path), **markdown_kwargs)
        except UnsupportedFormatError:
            raise
        except Exception:
            if input_path.suffix.lower() == ".pdf":
                raise UnsupportedFormatError(f"Could not convert PDF {input_path.name}") from None
            result = input_path.read_text(encoding="utf-8", errors="replace")
            if not keep_boilerplate:
                result = strip_boilerplate(result, full=full_boilerplate_strip)
        else:
            if isinstance(raw, list):
                entries = _entries_from_chunks(raw, pages)
                result = _finalize_pages(entries, keep_boilerplate=keep_boilerplate, full_boilerplate_strip=full_boilerplate_strip, page_separators=effective_page_separators)
            elif effective_page_separators:
                entries = _entries_from_text(str(raw), pages)
                result = _finalize_pages(entries, keep_boilerplate=keep_boilerplate, full_boilerplate_strip=full_boilerplate_strip, page_separators=True)
            else:
                result = str(raw)
                if not keep_boilerplate:
                    result = strip_boilerplate(result, full=full_boilerplate_strip)

        output_path = output_dir / f"{input_path.stem}.md"
        output_path.write_text(result, encoding="utf-8")
        return output_path


def _extract_fallback_pages(pdf_path: str | Path, pages: Sequence[int] | None = None) -> list[tuple[int, str]]:
    """Extract raw page Markdown and original one-based page numbers via PyMuPDF."""
    pymupdf = require("pymupdf", "conversion")
    entries: list[tuple[int, str]] = []
    with pymupdf.open(str(pdf_path)) as doc:
        selected = list(range(doc.page_count)) if pages is None else list(pages)
        for pno in selected:
            page = doc[pno]
            original_index = pno if pno >= 0 else doc.page_count + pno
            lines: list[str] = []
            blocks = page.get_text("dict")["blocks"]
            sizes = [span["size"] for block in blocks for line in block.get("lines", []) for span in line["spans"]]
            body_size = max(set(sizes), key=sizes.count) if sizes else 10.0
            for block in blocks:
                for line in block.get("lines", []):
                    text = "".join(span["text"] for span in line["spans"]).strip()
                    if not text:
                        continue
                    size = line["spans"][0]["size"]
                    if size > body_size * 1.4:
                        lines.append(f"# {text}")
                    elif size > body_size * 1.15:
                        lines.append(f"## {text}")
                    else:
                        lines.append(text)
            entries.append((original_index + 1, "\n".join(lines)))
    return entries


def _pdf_to_markdown_fallback(pdf_path: str | Path, *, pages: Sequence[int] | None = None, page_separators: bool = False) -> str:
    """Bare-bones vanilla-pymupdf converter for platforms without pymupdf4llm.

    Used when pymupdf4llm cannot be installed (currently Windows ARM64, until
    ``pymupdf-layout`` ships a ``win_arm64`` wheel). Headings via font-size
    heuristic; no layout analysis, no table detection, no OCR.
    """
    entries = _extract_fallback_pages(pdf_path, pages)
    texts = [text for _, text in entries]
    if page_separators and _is_paginated_path(Path(pdf_path)):
        return join_pages(texts, page_numbers=[number for number, _ in entries])
    return PAGE_DELIMITER.join(texts)
