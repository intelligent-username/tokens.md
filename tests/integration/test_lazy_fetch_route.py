"""Isolated HTTP regression tests for the lazily imported fetch route."""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import app as production_app
from backend.api_routes import convert_routes
from backend.api_routes.common import ApiError


@pytest.fixture
def fetch_dependencies(monkeypatch: pytest.MonkeyPatch) -> tuple[Mock, Mock, Mock]:
    workspace = Mock()
    workspace.sid = "synthetic-session"
    workspace.output_dir = Path("synthetic-output")
    workspace.register_output.return_value = "output-id"
    workspace_factory = Mock(return_value=workspace)
    token_counter = Mock(return_value=17)
    fetch_url = Mock(return_value=workspace.output_dir / "article.md")
    fetch_module = ModuleType("src.fetch")
    fetch_module.fetch_url = fetch_url
    monkeypatch.setitem(sys.modules, "src.fetch", fetch_module)
    monkeypatch.setattr(convert_routes, "Workspace", workspace_factory)
    monkeypatch.setattr(convert_routes, "count_tokens_in_file", token_counter)
    return workspace_factory, fetch_url, token_counter


@pytest.fixture
def fetch_client() -> TestClient:
    app = FastAPI()
    app.include_router(convert_routes.router, prefix="/api")
    app.add_exception_handler(ApiError, production_app.exception_handlers[ApiError])
    # No context manager: neither the production nor this app's lifespan is entered.
    return TestClient(app)


@pytest.mark.parametrize(
    ("session_id", "user_agent", "expected_agent"),
    [(None, None, "header-agent"), ("existing-session", "explicit-agent", "explicit-agent")],
)
def test_fetch_success(
    fetch_client: TestClient,
    fetch_dependencies: tuple[Mock, Mock, Mock],
    session_id: str | None,
    user_agent: str | None,
    expected_agent: str,
) -> None:
    workspace_factory, fetch_url, token_counter = fetch_dependencies
    url = "https://example.invalid/article"
    response = fetch_client.post(
        "/api/fetch",
        json={"url": url, "session_id": session_id, "user_agent": user_agent},
        headers={"user-agent": "header-agent"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "session_id": "synthetic-session",
        "output_file_id": "output-id",
        "output_name": "article.md",
        "target_tokens": 17,
        "source_tokens": 0,
        "percent": 0.0,
        "url": url,
    }
    if session_id is None:
        workspace_factory.assert_called_once_with()
    else:
        workspace_factory.assert_called_once_with(session_id)
    workspace = workspace_factory.return_value
    output = workspace.output_dir / "article.md"
    fetch_url.assert_called_once_with(url, workspace.output_dir, user_agent=expected_agent)
    token_counter.assert_called_once_with(output)
    workspace.register_output.assert_called_once_with(output, 17)


def test_fetch_failure_returns_api_error_without_registering_output(fetch_client: TestClient, fetch_dependencies: tuple[Mock, Mock, Mock]) -> None:
    workspace_factory, fetch_url, token_counter = fetch_dependencies
    fetch_url.side_effect = RuntimeError("synthetic failure")
    url = "https://example.invalid/unreachable"

    response = fetch_client.post("/api/fetch", json={"url": url}, headers={"user-agent": "header-agent"})

    assert response.status_code == 422
    assert response.json() == {"code": "unsupported_format", "message": f"Unreachable or invalid link '{url}': synthetic failure"}
    workspace_factory.assert_called_once_with()
    fetch_url.assert_called_once_with(url, workspace_factory.return_value.output_dir, user_agent="header-agent")
    token_counter.assert_not_called()
    workspace_factory.return_value.register_output.assert_not_called()
