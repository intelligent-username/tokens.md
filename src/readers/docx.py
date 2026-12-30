"""DOCX reader backed by python-docx.

Emits headings, paragraphs, lists, tables, code blocks, and LaTeX-ized OMML
equations.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..deps import require
from ..engine.model import Document
from ..engine.page_separators import page_marker
from ..math_converters.omml import omath_element_to_latex
from .base import Reader

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_W_R = f"{{{_W_NS}}}r"
_W_T = f"{{{_W_NS}}}t"
_W_BR = f"{{{_W_NS}}}br"
_W_PAGE_BREAK_BEFORE = f"{{{_W_NS}}}pageBreakBefore"
_M_OMATH = f"{{{_M_NS}}}oMath"
_M_OMATH_PARA = f"{{{_M_NS}}}oMathPara"


class _PageTracker:
    """Emit opt-in page markers at explicit DOCX page boundaries."""

    def __init__(self, doc: Document) -> None:
        self._doc = doc
        self.page_number = 1

    def start(self) -> None:
        self._doc.add_raw_markdown(page_marker(self.page_number))

    def break_page(self) -> None:
        self.page_number += 1
        self._doc.add_raw_markdown(page_marker(self.page_number))


class DocxReader(Reader):
    """Read .docx files into a :class:`Document`."""

    extensions = frozenset({".docx"})
    name = "docx"

    def read(self, path: Path, **kwargs: Any) -> Document:
        return self._read(path, page_separators=False)

    def read_paginated(self, path: Path) -> Document:
        return self._read(path, page_separators=True)

    def _read(self, path: Path, *, page_separators: bool) -> Document:
        require("docx", "reading DOCX files")
        import docx

        doc = docx.Document(path)
        result = Document()
        tracker = _PageTracker(result) if page_separators else None
        if tracker is not None:
            tracker.start()

        for element in doc.element.body:
            tag = element.tag
            if tag.endswith("}p"):
                self._parse_paragraph(element, result, tracker)
            elif tag.endswith("}tbl"):
                self._parse_table(element, result)

        return result

    def _parse_paragraph(self, p_elem: Any, doc: Document, tracker: _PageTracker | None = None) -> None:
        style_name = ""
        pPr = p_elem.find(f"{{{_W_NS}}}pPr")
        if pPr is not None:
            pStyle = pPr.find(f"{{{_W_NS}}}pStyle")
            if pStyle is not None:
                style_name = (pStyle.get(f"{{{_W_NS}}}val") or "").lower()
            if tracker is not None:
                break_before = pPr.find(_W_PAGE_BREAK_BEFORE)
                if break_before is not None:
                    value = break_before.get(f"{{{_W_NS}}}val")
                    if len(doc.blocks) > 1 and (value is None or value.lower() not in {"0", "false", "off"}):
                        tracker.break_page()

        tokens: list[str | None] = []
        for child in p_elem:
            tag = child.tag
            if tag == _W_R:
                if tracker is None:
                    tokens.append("".join(t.text or "" for t in child.findall(_W_T)))
                else:
                    for run_child in child:
                        rtag = run_child.tag
                        if rtag == _W_T:
                            tokens.append(run_child.text or "")
                        elif rtag == _W_BR and run_child.get(f"{{{_W_NS}}}type") == "page":
                            tokens.append(None)
            elif tag == _M_OMATH_PARA:
                tokens.append(f" $${omath_element_to_latex(child)}$$ ")
            elif tag == _M_OMATH:
                tokens.append(f" ${omath_element_to_latex(child)}$ ")

        if tracker is None:
            full_text = "".join(token for token in tokens if token is not None).strip()
            if full_text:
                self._add_paragraph_text(doc, style_name, full_text)
            return

        segments: list[str] = [""]
        for token in tokens:
            if token is None:
                segments.append("")
            else:
                segments[-1] += token
        for index, segment in enumerate(segments):
            full_text = segment.strip()
            if full_text:
                self._add_paragraph_text(doc, style_name, full_text)
            if index < len(segments) - 1:
                tracker.break_page()

    @staticmethod
    def _add_paragraph_text(doc: Document, style_name: str, full_text: str) -> None:
        if style_name.startswith("heading"):
            try:
                level = int(style_name.replace("heading", "").strip())
            except ValueError:
                level = 1
            doc.add_heading(full_text, level=min(level, 6))
        elif "quote" in style_name:
            doc.add_quote(full_text)
        elif "code" in style_name:
            doc.add_code_block(full_text)
        else:
            doc.add_paragraph(full_text)

    def _parse_table(self, tbl_elem: Any, doc: Document) -> None:
        rows: list[list[str]] = []
        for tr in tbl_elem.findall(f"{{{_W_NS}}}tr"):
            row: list[str] = []
            for tc in tr.findall(f"{{{_W_NS}}}tc"):
                cell_text = "".join(tc.itertext()).strip()
                row.append(cell_text)
            if any(row):
                rows.append(row)

        if not rows:
            return

        header = rows[0]
        body = rows[1:] if len(rows) > 1 else []
        doc.add_table(body, header=header)
