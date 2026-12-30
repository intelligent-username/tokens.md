"""Regression tests for DOCX paragraph page-break properties."""

from pathlib import Path

import pytest

from src.engine.page_separators import page_marker
from src.readers.adapter import ReaderConverter
from src.readers.docx import DocxReader


@pytest.mark.parametrize("preceding", ["none", "empty", "text", "table", "break"])
def test_page_break_before_respects_preceding_content(tmp_path: Path, preceding: str) -> None:
    docx = pytest.importorskip("docx")
    doc = docx.Document()
    if preceding == "empty":
        doc.add_paragraph()
    elif preceding == "text":
        doc.add_paragraph("Earlier text")
    elif preceding == "table":
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "Earlier table"
    elif preceding == "break":
        doc.add_page_break()
    paragraph = doc.add_paragraph("Target")
    paragraph.paragraph_format.page_break_before = True
    path = tmp_path / "sample.docx"
    doc.save(str(path))

    rendered = ReaderConverter(DocxReader()).convert(
        path, tmp_path / "out", page_separators=True
    ).read_text(encoding="utf-8")
    markers = [line for line in rendered.splitlines() if line.startswith("=========== Page ")]
    count = {"none": 1, "empty": 1, "text": 2, "table": 2, "break": 3}[preceding]
    assert markers == [page_marker(number) for number in range(1, count + 1)]
    assert rendered.index(markers[-1]) < rendered.index("Target")
