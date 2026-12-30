"""Synthetic CLI and API coverage for opt-in page separators."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pptx import Presentation
from typer.testing import CliRunner

from backend.api_routes import convert_routes
from backend.api_routes.common import _convert_kwargs as api_convert_kwargs
from backend.schema_models.convert import ConvertOptions
from backend.schema_models.transform import MergeOptions
from src.cli import app
from src.cli_support.utils import _convert_kwargs as cli_convert_kwargs
from src.engine.page_separators import page_marker
from src.tokenizer import count_tokens


@pytest.fixture
def synthetic_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Use only generated presentations and a fake, isolated workspace."""
    paths = []
    for name in ("first", "second"):
        path = tmp_path / f"{name}.pptx"
        presentation = Presentation()
        for number in range(1, 4):
            slide = presentation.slides.add_slide(presentation.slide_layouts[5])
            slide.shapes.title.text = f"{name} slide {number}"
        presentation.save(path)
        paths.append(path)

    output = tmp_path / "api"
    output.mkdir()

    class FakeWorkspace:
        output_dir = output

        def __init__(self, _session_id: str):
            pass

        def enforce_within(self, path: Path) -> Path:
            assert path.parent == output
            return path

        def register_output(self, path: Path, _tokens: int) -> str:
            return path.name

    class CharacterEncoding:
        def encode(self, text: str) -> list[str]:
            return list(text)

    monkeypatch.setattr("src.tokenizer.get_encoding", lambda _name: CharacterEncoding())
    count_tokens.cache_clear()
    monkeypatch.setattr(convert_routes, "Workspace", FakeWorkspace)
    monkeypatch.setattr(convert_routes, "_settings", lambda _request: None)
    monkeypatch.setattr(convert_routes, "_resolve_upload_paths", lambda _ws, ids, _path, _settings: [(str(i), paths[int(i)]) for i in ids])
    api = FastAPI()
    api.include_router(convert_routes.router)
    yield paths, output, TestClient(api)
    count_tokens.cache_clear()


def test_disabled_option_is_not_forwarded() -> None:
    assert "page_separators" not in cli_convert_kwargs(False, False, None, None)
    assert "page_separators" not in api_convert_kwargs(ConvertOptions())
    assert "page_separators" not in api_convert_kwargs(MergeOptions(page_separators=False))
    assert cli_convert_kwargs(False, False, None, None, page_separators=True)["page_separators"] is True
    assert api_convert_kwargs(MergeOptions(page_separators=True))["page_separators"] is True


@pytest.mark.parametrize("enabled", [False, True])
def test_cli_and_api_single_agree(synthetic_context, tmp_path: Path, enabled: bool) -> None:
    paths, api_output, client = synthetic_context
    cli_output = tmp_path / "cli"
    args = ["convert", str(paths[0]), "-o", str(cli_output)]
    if enabled:
        args.append("--page-separators")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    options = {"page_separators": True} if enabled else {}
    response = client.post("/convert", json={"session_id": "synthetic", "file_ids": ["0"], "options": options})
    assert response.status_code == 200
    cli_text = (cli_output / "first.md").read_text(encoding="utf-8")
    api_text = (api_output / "first.md").read_text(encoding="utf-8")
    assert cli_text == api_text
    for number in range(1, 4):
        assert (page_marker(number) in cli_text) is enabled
    assert response.json()["results"][0]["target_tokens"] == count_tokens(api_text)


def test_merge_dedup_budget_and_original_numbers(synthetic_context, tmp_path: Path) -> None:
    paths, api_output, client = synthetic_context
    output = tmp_path / "merged.md"
    result = CliRunner().invoke(app, ["merge", *(str(path) for path in paths), "-o", str(output), "--page-separators", "--dedup", "--budget", "100000"])
    assert result.exit_code == 0, result.output
    response = client.post("/merge", json={"session_id": "synthetic", "file_ids": ["0", "1"], "options": {"page_separators": True, "dedup": True, "budget": 100000}})
    assert response.status_code == 200
    cli_text = output.read_text(encoding="utf-8")
    api_text = (api_output / "merged.md").read_text(encoding="utf-8")
    assert cli_text == api_text
    for number in range(1, 4):
        assert cli_text.count(page_marker(number)) == 2
    data = response.json()
    assert data["warning"] is None
    assert data["prune"]["final_tokens"] == count_tokens(api_text)
    assert data["target_tokens"] == count_tokens(api_text)


def test_convert_merge_forwards_flag(synthetic_context, tmp_path: Path) -> None:
    paths, _api_output, _client = synthetic_context
    output = tmp_path / "combined"
    result = CliRunner().invoke(app, ["convert", *(str(path) for path in paths), "-o", str(output), "--merge", "--page-separators"])
    assert result.exit_code == 0, result.output
    text = (output / "merged.md").read_text(encoding="utf-8")
    assert text.count(page_marker(1)) == 2
    assert text.count(page_marker(3)) == 2


def test_selected_pdf_pages_keep_original_numbers(synthetic_context, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, api_output, client = synthetic_context
    pdf = tmp_path / "selected.pdf"
    document = pymupdf.open()
    for number in range(1, 4):
        page = document.new_page()
        page.insert_text((72, 72), f"Unique content for page {number}")
    document.save(pdf)
    document.close()
    paths.append(pdf)
    monkeypatch.setattr("src.handlers.pymupdf._load_pymupdf4llm", lambda: None)

    output = tmp_path / "pdf-output"
    result = CliRunner().invoke(app, ["convert", str(pdf), "-o", str(output), "--pages", "1,2", "--page-separators"])
    assert result.exit_code == 0, result.output
    response = client.post("/convert", json={"session_id": "synthetic", "file_ids": ["2"], "options": {"pages": [1, 2], "page_separators": True}})
    assert response.status_code == 200
    text = (output / "selected.md").read_text(encoding="utf-8")
    assert text == (api_output / "selected.md").read_text(encoding="utf-8")
    assert page_marker(1) not in text
    assert page_marker(2) in text
    assert page_marker(3) in text
