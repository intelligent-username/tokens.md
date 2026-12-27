"""Offline integration checks for local document conversion boundaries.

These tests exercise synthetic documents only. They do not establish a parser
sandbox or certify documents as safe to open.
"""

from __future__ import annotations

import io
import os
import socket
import subprocess
import tempfile
import webbrowser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from backend.app import create_app
from backend.config import Settings
from src.handlers import pymupdf as pdf_handler
from src.registry import UnsupportedFormatError
from src.support.cli import app as cli_app

REFERENCE = "https://example.invalid/reference"
PRIVATE_MARKER = "synthetic-private-marker"


def _docx_bytes(label: str) -> bytes:
    doc = Document()
    paragraph = doc.add_paragraph(label)
    relationship = doc.part.relate_to(REFERENCE, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relationship)
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "Reference"
    run.append(text)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)
    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()


def _pdf_bytes(label: str) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    try:
        page = doc.new_page()
        page.insert_text((72, 72), label)
        page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 80, 200, 100), "uri": REFERENCE})
        return doc.tobytes()
    finally:
        doc.close()


@pytest.fixture
def offline_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[Mock]:
    """Block common launch and networking entry points, including swallowed calls."""
    mocks = []
    for target, name in ((socket.socket, "connect"), (socket.socket, "connect_ex"), (socket, "create_connection"), (subprocess, "Popen"), (os, "system"), (webbrowser, "open")):
        spy = Mock(side_effect=AssertionError(f"Unexpected {name}"))
        monkeypatch.setattr(target, name, spy)
        mocks.append(spy)

    # Token counts are irrelevant here; avoid tokenizer initialization and any
    # attempt to download its vocabulary on machines without a local cache.
    monkeypatch.setattr("src.cli_support.convert_runner.count_raw_file_tokens", lambda *_: 1)
    monkeypatch.setattr("src.cli_support.convert_runner.count_tokens", lambda *_: 1)
    monkeypatch.setattr("backend.workspace.count_raw_file_tokens", lambda *_: 1)
    monkeypatch.setattr("backend.api_routes.files_routes.count_raw_file_tokens", lambda *_: 1)
    monkeypatch.setattr("backend.api_routes.convert_routes.count_raw_file_tokens", lambda *_: 1)
    monkeypatch.setattr("backend.api_routes.convert_routes.count_tokens", lambda *_: 1)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))

    rejected: list[Path] = []
    original_open = Path.open
    original_write_text = Path.write_text
    original_write_bytes = Path.write_bytes

    def check_write(path: Path) -> None:
        if not path.resolve().is_relative_to(tmp_path.resolve()):
            rejected.append(path)
            raise AssertionError("Write outside isolated scratch directory")

    def guarded_open(path: Path, mode: str = "r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            check_write(path)
        return original_open(path, mode, *args, **kwargs)

    def guarded_write_text(path: Path, *args, **kwargs):
        check_write(path)
        return original_write_text(path, *args, **kwargs)

    def guarded_write_bytes(path: Path, *args, **kwargs):
        check_write(path)
        return original_write_bytes(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    monkeypatch.setattr(Path, "write_text", guarded_write_text)
    monkeypatch.setattr(Path, "write_bytes", guarded_write_bytes)
    yield mocks
    for spy in mocks:
        spy.assert_not_called()
    assert not rejected


@pytest.fixture
def isolated_client(offline_guard: list[Mock]) -> TestClient:
    # Do not enter TestClient as a context manager: that would start the real
    # application lifespan, including its janitor and global cleanup.
    application = create_app(Settings())
    return TestClient(application, raise_server_exceptions=False)


def _upload(client: TestClient, session: str, name: str, content: bytes) -> str:
    response = client.post("/api/uploads", data={"session_id": session, "paths": "[]"}, files=[("files", (name, content, "application/octet-stream"))])
    assert response.status_code == 201, response.text
    return response.json()["files"][0]["file_id"]


@pytest.mark.parametrize(("suffix", "make_document"), [("docx", _docx_bytes), ("pdf", _pdf_bytes)])
def test_cli_local_document_references_are_inert(tmp_path: Path, offline_guard: list[Mock], suffix: str, make_document) -> None:
    source = tmp_path / f"source.{suffix}"
    source.write_bytes(make_document("Benign CLI document"))
    output = tmp_path / "output"

    result = CliRunner().invoke(cli_app, ["convert", str(source), "-o", str(output)])

    assert result.exit_code == 0, result.output
    assert "Benign CLI document" in (output / "source.md").read_text(encoding="utf-8")
    assert {path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*") if path.is_file()} == {source.name, "output/source.md"}


@pytest.mark.parametrize(("suffix", "make_document"), [("docx", _docx_bytes), ("pdf", _pdf_bytes)])
def test_api_sessions_cannot_read_each_others_outputs(isolated_client: TestClient, suffix: str, make_document) -> None:
    outputs = []
    for session, label in (("safety-a", "First benign document"), ("safety-b", "Second benign document")):
        file_id = _upload(isolated_client, session, f"same.{suffix}", make_document(label))
        response = isolated_client.post("/api/convert", json={"session_id": session, "file_ids": [file_id]})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["converted_count"] == 1
        outputs.append(result["results"][0]["output_file_id"])
        own = isolated_client.get(f"/api/files/{session}/{outputs[-1]}/download")
        assert own.status_code == 200
        assert label in own.text

    assert isolated_client.get(f"/api/files/safety-a/{outputs[1]}/download").status_code == 404
    assert isolated_client.get(f"/api/files/safety-b/{outputs[0]}/download").status_code == 404


@pytest.mark.parametrize("suffix", ["docx", "pdf"])
def test_malformed_documents_fail_without_disclosing_contents(tmp_path: Path, isolated_client: TestClient, suffix: str) -> None:
    content = PRIVATE_MARKER.encode("ascii")
    source = tmp_path / f"broken.{suffix}"
    source.write_bytes(content)
    output = tmp_path / "cli-output"

    cli_result = CliRunner().invoke(cli_app, ["convert", str(source), "-o", str(output)])
    assert cli_result.exit_code != 0
    assert PRIVATE_MARKER not in cli_result.output
    assert not (output / "broken.md").exists()

    file_id = _upload(isolated_client, "safety-malformed", source.name, content)
    response = isolated_client.post("/api/convert", json={"session_id": "safety-malformed", "file_ids": [file_id]})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["failed_count"] == 1
    assert result["results"][0]["status"] == "error"
    assert PRIVATE_MARKER not in response.text
    assert not result["results"][0].get("output_file_id")


@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("page_chunks", [False, True])
def test_pdf_parser_failure_is_not_raw_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline_guard: list[Mock], fallback: bool, page_chunks: bool) -> None:
    source = tmp_path / "broken.pdf"
    source.write_text(PRIVATE_MARKER, encoding="utf-8")
    failure = Mock(side_effect=ValueError(PRIVATE_MARKER))
    if fallback:
        monkeypatch.setattr(pdf_handler, "_load_pymupdf4llm", lambda: None)
        monkeypatch.setattr(pdf_handler, "_extract_fallback_pages", failure)
    else:
        monkeypatch.setattr(pdf_handler, "_load_pymupdf4llm", lambda: SimpleNamespace(to_markdown=failure))
    with pytest.raises(UnsupportedFormatError, match="Could not convert PDF broken.pdf") as error:
        pdf_handler.PymupdfConverter().convert(source, tmp_path / "out", page_chunks=page_chunks, page_separators=True)
    assert PRIVATE_MARKER not in str(error.value)
    assert not list((tmp_path / "out").iterdir())
    with pytest.raises(UnsupportedFormatError, match="Could not convert PDF broken.pdf"):
        pdf_handler.pdf_to_markdown(source, page_separators=True)


@pytest.mark.parametrize("fallback", [False, True])
def test_text_fallback_and_explicit_errors_are_preserved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline_guard: list[Mock], fallback: bool) -> None:
    text = tmp_path / "note.txt"
    text.write_text("Plain benign text", encoding="utf-8")
    failure = Mock(side_effect=ValueError("parser failure"))
    if fallback:
        monkeypatch.setattr(pdf_handler, "_load_pymupdf4llm", lambda: None)
        monkeypatch.setattr(pdf_handler, "_extract_fallback_pages", failure)
    else:
        monkeypatch.setattr(pdf_handler, "_load_pymupdf4llm", lambda: SimpleNamespace(to_markdown=failure))
    output = pdf_handler.PymupdfConverter().convert(text, tmp_path / "out", page_separators=True)
    assert "Plain benign text" in output.read_text(encoding="utf-8")
    failure.side_effect = UnsupportedFormatError("explicit unsupported")
    with pytest.raises(UnsupportedFormatError, match="explicit unsupported"):
        pdf_handler.PymupdfConverter().convert(text, tmp_path / "out")


@pytest.mark.parametrize("extra", [[], ["--merge"], ["--clip"]])
def test_cli_rejects_duplicate_destinations_before_conversion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline_guard: list[Mock], extra: list[str]) -> None:
    first = tmp_path / "same.docx"
    second = tmp_path / "SAME.pdf"
    first.write_bytes(_docx_bytes("First"))
    second.write_bytes(_pdf_bytes("Second"))
    convert = Mock(side_effect=AssertionError("conversion should not start"))
    monkeypatch.setattr("src.cli_support.convert_runner.convert_file", convert)
    output = tmp_path / "output"

    result = CliRunner().invoke(cli_app, ["convert", str(first), str(second), "-o", str(output), *extra])

    assert result.exit_code != 0
    assert "duplicate output names" in result.output
    assert not output.exists()
    convert.assert_not_called()


def test_api_rejects_duplicate_destinations_before_conversion(isolated_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    first = _upload(isolated_client, "safety-duplicates", "same.docx", _docx_bytes("First"))
    second = _upload(isolated_client, "safety-duplicates", "SAME.pdf", _pdf_bytes("Second"))
    convert = Mock(side_effect=AssertionError("conversion should not start"))
    monkeypatch.setattr("backend.api_routes.convert_routes.convert_file", convert)

    response = isolated_client.post("/api/convert", json={"session_id": "safety-duplicates", "file_ids": [first, second]})

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "bad_request"
    assert "duplicate output names" in response.json()["message"]
    assert isolated_client.get("/api/files/safety-duplicates").json()["files"] == []
    convert.assert_not_called()
