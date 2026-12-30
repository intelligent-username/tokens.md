"""Focused tests for opt-in page separators in PDF and Office conversions."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.engine.model import Document
from src.engine.page_separators import page_marker
from src.handlers import pymupdf as pymupdf_handler
from src.handlers.pymupdf import PymupdfConverter, _pdf_to_markdown_fallback, build_markdown_kwargs, pdf_to_markdown
from src.readers.adapter import ReaderConverter
from src.readers.base import Reader
from src.readers.docx import DocxReader
from src.readers.markdown import MarkdownReader
from src.readers.pptx import PptxReader


def _markers(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("=========== Page ")]


@pytest.mark.parametrize("tessdata_kind", ["directory", "file", "missing"])
def test_pdf_ocr_detection_uses_versioned_tessdata_without_processes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tessdata_kind: str) -> None:
    root = tmp_path / "tesseract-ocr"
    tessdata = root / "5" / "tessdata"
    if tessdata_kind != "missing":
        tessdata.parent.mkdir(parents=True)
        if tessdata_kind == "directory":
            tessdata.mkdir()
        else:
            tessdata.touch()
    monkeypatch.setattr(pymupdf_handler, "_TESSDATA_ROOT", root)
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    monkeypatch.setattr(pymupdf_handler.shutil, "which", lambda _: None)
    monkeypatch.setattr(pymupdf_handler, "find_spec", lambda _: None)
    process = Mock(side_effect=AssertionError("Unexpected subprocess"))
    monkeypatch.setattr(subprocess, "Popen", process)

    kwargs = build_markdown_kwargs()
    assert kwargs.get("use_ocr") is (None if tessdata_kind == "directory" else False)
    assert build_markdown_kwargs(use_ocr=True)["use_ocr"] is True
    process.assert_not_called()


def _write_pdf(path: Path, pages: list[str]) -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_text((50, 50), text)
    doc.save(str(path))
    doc.close()
    return path


def _write_furniture_pdf(path: Path, count: int = 5) -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for index in range(1, count + 1):
        page = doc.new_page()
        page.insert_text((50, 40), "Running Header")
        page.insert_text((50, 100), f"Unique body {index}")
        page.insert_text((50, 780), str(index))
        page.insert_text((50, 800), "Confidential Footer")
    doc.save(str(path))
    doc.close()
    return path


def _write_pptx(path: Path) -> Path:
    pptx = pytest.importorskip("pptx")
    from pptx.util import Inches

    prs = pptx.Presentation()
    slide_one = prs.slides.add_slide(prs.slide_layouts[1])
    slide_one.shapes.title.text = "Opening"
    slide_one.placeholders[1].text = "First bullet"
    table = slide_one.shapes.add_table(2, 2, Inches(1), Inches(4), Inches(4), Inches(1)).table
    table.cell(0, 0).text = "Col A"
    table.cell(0, 1).text = "Col B"
    table.cell(1, 0).text = "Val 1"
    table.cell(1, 1).text = "Val 2"
    slide_one.notes_slide.notes_text_frame.text = "Remember the note"
    prs.slides.add_slide(prs.slide_layouts[6])
    prs.save(str(path))
    return path


def _write_docx(path: Path) -> Path:
    docx = pytest.importorskip("docx")
    from docx.enum.text import WD_BREAK
    from docx.oxml import OxmlElement

    doc = docx.Document()
    doc.add_heading("Opening", level=1)
    paragraph = doc.add_paragraph()
    run = paragraph.add_run("Before break")
    run.add_break(WD_BREAK.PAGE)
    run.add_text("After break")
    doc.add_paragraph("Bullet item", style="List Bullet")
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "Name"
    table.rows[0].cells[1].text = "Value"
    table.rows[1].cells[0].text = "alpha"
    table.rows[1].cells[1].text = "one"
    doc.add_page_break()
    doc.add_heading("Closing", level=2)
    final_paragraph = doc.add_paragraph()
    final_run = final_paragraph.add_run("Final page")
    final_run._r.append(OxmlElement("w:lastRenderedPageBreak"))
    doc.save(str(path))
    return path


def _write_docx_leading_break(path: Path) -> Path:
    docx = pytest.importorskip("docx")

    doc = docx.Document()
    doc.add_page_break()
    doc.add_paragraph("Body after blank page")
    doc.save(str(path))
    return path


def test_pdf_native_markers_cover_every_page_including_blanks(tmp_path: Path) -> None:
    pytest.importorskip("pymupdf4llm")
    pdf = _write_pdf(tmp_path / "sample.pdf", ["Alpha page", "", "Gamma page"])
    result = pdf_to_markdown(pdf, page_separators=True)
    assert _markers(result) == [page_marker(1), page_marker(2), page_marker(3)]
    assert result.index(page_marker(1)) < result.index("Alpha page") < result.index(page_marker(2)) < result.index(page_marker(3)) < result.index("Gamma page")
    assert "--- end of page" not in result

    out = PymupdfConverter().convert(pdf, tmp_path / "out", page_separators=True)
    assert _markers(out.read_text(encoding="utf-8")) == [page_marker(1), page_marker(2), page_marker(3)]


@pytest.mark.parametrize(("pages", "expected_numbers"), [([2], [3]), ([0, 2], [1, 3]), ([1], [2])])
def test_pdf_native_selected_pages_keep_original_numbers(tmp_path: Path, pages: list[int], expected_numbers: list[int]) -> None:
    pytest.importorskip("pymupdf4llm")
    pdf = _write_pdf(tmp_path / "sample.pdf", ["Alpha page", "", "Gamma page"])
    result = pdf_to_markdown(pdf, page_separators=True, pages=pages)
    assert _markers(result) == [page_marker(number) for number in expected_numbers]


def test_pdf_disabled_is_unchanged_and_flag_is_not_forwarded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pymupdf4llm = pytest.importorskip("pymupdf4llm")
    pdf = _write_pdf(tmp_path / "sample.pdf", ["Alpha page", "", "Gamma page"])
    baseline = pdf_to_markdown(pdf)
    assert pdf_to_markdown(pdf, page_separators=False) == baseline
    assert "=========== Page" not in baseline

    first = PymupdfConverter().convert(pdf, tmp_path / "first")
    second = PymupdfConverter().convert(pdf, tmp_path / "second", page_separators=False)
    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")

    assert "page_separators" not in build_markdown_kwargs(page_separators=True)
    captured: list[dict[str, object]] = []
    original = pymupdf4llm.to_markdown

    def spy(*args: object, **kwargs: object) -> object:
        captured.append(dict(kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(pymupdf4llm, "to_markdown", spy)
    pdf_to_markdown(pdf, page_separators=True)
    assert captured
    assert all("page_separators" not in call for call in captured)


def test_pdf_page_chunks_contract_is_unchanged(tmp_path: Path) -> None:
    pytest.importorskip("pymupdf4llm")
    pdf = _write_pdf(tmp_path / "sample.pdf", ["Alpha page", "Gamma page"])
    baseline = PymupdfConverter().convert(pdf, tmp_path / "baseline", page_chunks=True).read_text(encoding="utf-8")
    with_flag = PymupdfConverter().convert(pdf, tmp_path / "flagged", page_chunks=True, page_separators=True).read_text(encoding="utf-8")
    assert with_flag == baseline
    assert not any("=========== Page" in str(chunk) for chunk in json.loads(with_flag))


def test_pdf_fallback_markers_and_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf = _write_pdf(tmp_path / "sample.pdf", ["Alpha page", "", "Gamma page"])
    monkeypatch.setattr(pymupdf_handler, "_load_pymupdf4llm", lambda: None)
    result = pdf_to_markdown(pdf, page_separators=True)
    assert _markers(result) == [page_marker(1), page_marker(2), page_marker(3)]
    assert result.index(page_marker(1)) < result.index("Alpha page") < result.index(page_marker(2)) < result.index(page_marker(3)) < result.index("Gamma page")

    selected = pdf_to_markdown(pdf, page_separators=True, pages=[2])
    assert _markers(selected) == [page_marker(3)]
    direct = _pdf_to_markdown_fallback(pdf, page_separators=True)
    assert _markers(direct) == [page_marker(1), page_marker(2), page_marker(3)]
    converted = PymupdfConverter().convert(pdf, tmp_path / "out", page_separators=True)
    assert _markers(converted.read_text(encoding="utf-8")) == [page_marker(1), page_marker(2), page_marker(3)]


@pytest.mark.parametrize("separators", [False, True])
@pytest.mark.parametrize("entries", [
    [(1, "Alpha\n***\nBeta")],
    [(2, "Alpha\n-----\nBeta\n1"), (5, "Gamma body\n2")],
])
def test_pdf_finalization_preserves_rules_in_page_bodies(entries: list[tuple[int, str]], separators: bool) -> None:
    result = pymupdf_handler._finalize_pages(entries, keep_boilerplate=False, full_boilerplate_strip=False, page_separators=separators)
    assert entries[0][1].split("\n1")[0] in result
    assert _markers(result) == ([page_marker(number) for number, _ in entries] if separators else [])
    if len(entries) > 1:
        assert "Gamma body" in result
        assert "\n1" not in result and "\n2" not in result


@pytest.mark.parametrize("fallback", [False, True])
def test_pdf_stripping_modes_keep_markers_and_disabled_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fallback: bool) -> None:
    if fallback:
        monkeypatch.setattr(pymupdf_handler, "_load_pymupdf4llm", lambda: None)
    else:
        pytest.importorskip("pymupdf4llm")
    pdf = _write_furniture_pdf(tmp_path / "furniture.pdf")
    expected = [page_marker(number) for number in range(1, 6)]

    default = pdf_to_markdown(pdf, page_separators=True)
    assert _markers(default) == expected
    assert "Running Header" in default
    assert "Confidential Footer" in default

    full = pdf_to_markdown(pdf, page_separators=True, full_boilerplate_strip=True)
    assert _markers(full) == expected
    assert "Running Header" not in full
    assert "Confidential Footer" not in full
    assert "Unique body 3" in full

    kept = pdf_to_markdown(pdf, page_separators=True, keep_boilerplate=True)
    assert _markers(kept) == expected
    assert "Running Header" in kept
    assert "Confidential Footer" in kept

    disabled = pdf_to_markdown(pdf, full_boilerplate_strip=True)
    assert disabled == pdf_to_markdown(pdf, full_boilerplate_strip=True, page_separators=False)
    assert "=========== Page" not in disabled


def test_pptx_markers_at_slide_starts_preserve_notes_and_tables(tmp_path: Path) -> None:
    deck = _write_pptx(tmp_path / "deck.pptx")
    converter = ReaderConverter(PptxReader())
    rendered = converter.convert(deck, tmp_path / "on", page_separators=True).read_text(encoding="utf-8")
    assert _markers(rendered) == [page_marker(1), page_marker(2)]
    order = [page_marker(1), "## Slide 1", "Opening", "First bullet", "| Col A | Col B |", "| Val 1 | Val 2 |", "Notes: Remember the note", page_marker(2), "## Slide 2"]
    positions = [rendered.index(value) for value in order]
    assert positions == sorted(positions)

    baseline = converter.convert(deck, tmp_path / "off").read_text(encoding="utf-8")
    explicit_off = converter.convert(deck, tmp_path / "off_explicit", page_separators=False).read_text(encoding="utf-8")
    assert baseline == explicit_off
    assert "=========== Page" not in baseline


def test_docx_mid_paragraph_break_preserves_structure_without_stale_double_count(tmp_path: Path) -> None:
    docx_path = _write_docx(tmp_path / "letter.docx")
    converter = ReaderConverter(DocxReader())
    rendered = converter.convert(docx_path, tmp_path / "on", page_separators=True).read_text(encoding="utf-8")
    assert _markers(rendered) == [page_marker(1), page_marker(2), page_marker(3)]
    order = [page_marker(1), "# Opening", "Before break", page_marker(2), "After break", "Bullet item", "| Name", "| alpha", page_marker(3), "## Closing", "Final page"]
    positions = [rendered.index(value) for value in order]
    assert positions == sorted(positions)

    baseline = converter.convert(docx_path, tmp_path / "off").read_text(encoding="utf-8")
    explicit_off = converter.convert(docx_path, tmp_path / "off_explicit", page_separators=False).read_text(encoding="utf-8")
    assert baseline == explicit_off
    assert "=========== Page" not in baseline


def test_docx_leading_break_marks_blank_first_page(tmp_path: Path) -> None:
    docx_path = _write_docx_leading_break(tmp_path / "leading.docx")
    rendered = ReaderConverter(DocxReader()).convert(docx_path, tmp_path / "out", page_separators=True).read_text(encoding="utf-8")
    assert _markers(rendered) == [page_marker(1), page_marker(2)]
    assert rendered.index(page_marker(1)) < rendered.index(page_marker(2)) < rendered.index("Body after blank page")


def test_unpaged_text_is_unchanged(tmp_path: Path) -> None:
    markdown_path = tmp_path / "note.md"
    markdown_path.write_text("# Heading\n\nText\n", encoding="utf-8")
    markdown_converter = ReaderConverter(MarkdownReader())
    assert markdown_converter.convert(markdown_path, tmp_path / "md_on", page_separators=True).read_text(encoding="utf-8") == "# Heading\n\nText\n"
    assert markdown_converter.convert(markdown_path, tmp_path / "md_off").read_text(encoding="utf-8") == "# Heading\n\nText\n"

    text_path = tmp_path / "plain.txt"
    text_path.write_text("Plain text line\nSecond line\n", encoding="utf-8")
    assert pdf_to_markdown(text_path, page_separators=True) == pdf_to_markdown(text_path)
    assert "=========== Page" not in pdf_to_markdown(text_path, page_separators=True)
    baseline = PymupdfConverter().convert(text_path, tmp_path / "txt_off").read_text(encoding="utf-8")
    with_flag = PymupdfConverter().convert(text_path, tmp_path / "txt_on", page_separators=True).read_text(encoding="utf-8")
    assert with_flag == baseline


def test_reader_adapter_dispatches_read_paginated_only_when_enabled(tmp_path: Path) -> None:
    class FakeReader(Reader):
        extensions = frozenset({".fake"})
        name = "fake"

        def __init__(self) -> None:
            self.calls: list[str] = []

        def read(self, input_path: Path) -> Document:
            self.calls.append("read")
            document = Document()
            document.add_paragraph("plain content")
            return document

        def read_paginated(self, input_path: Path) -> Document:
            self.calls.append("read_paginated")
            document = Document()
            document.add_raw_markdown(page_marker(1))
            document.add_paragraph("paginated content")
            return document

    fake_path = tmp_path / "sample.fake"
    fake_path.write_text("ignored", encoding="utf-8")
    reader = FakeReader()
    converter = ReaderConverter(reader)
    plain = converter.convert(fake_path, tmp_path / "plain").read_text(encoding="utf-8")
    assert reader.calls == ["read"]
    assert "=========== Page" not in plain
    paginated = converter.convert(fake_path, tmp_path / "paginated", page_separators=True).read_text(encoding="utf-8")
    assert reader.calls == ["read", "read_paginated"]
    assert page_marker(1) in paginated
