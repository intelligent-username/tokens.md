"""Test reporting without running child suites or deleting coverage artifacts."""

from __future__ import annotations

import importlib.util
import io
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pytest
from rich.console import Console


@pytest.fixture
def runner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("test_runner", Path(__file__).resolve().parents[2] / "scripts" / "test.py")
    assert spec is not None and spec.loader is not None
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


@pytest.mark.parametrize("cores", [1, 2])
@pytest.mark.parametrize(("backend_code", "frontend_code"), [(0, 0), (0, 1), (1, 0)])
def test_verbose_runner_prints_literal_logs_once_and_preserves_exit_code(monkeypatch: pytest.MonkeyPatch, runner: ModuleType, cores: int, backend_code: int, frontend_code: int) -> None:
    output = io.StringIO()
    monkeypatch.setattr(runner, "console", Console(file=output, width=240, color_system=None))
    monkeypatch.setattr(runner.os, "cpu_count", lambda: cores)
    cleanup = MagicMock()
    monkeypatch.setattr(runner, "_cleanup_coverage_files", cleanup)

    backend_log = "test_redirect[//127.0.0.1/admin-fetch_via_curl_cffi] PASSED"
    backend_err = "backend stderr [bold]literal[/bold]"
    frontend_log = "frontend stdout [red]literal[/red]"
    frontend_err = "frontend stderr [/unmatched] :warning:"
    backend = MagicMock(return_value=(backend_code, backend_log, backend_err))
    frontend = MagicMock(return_value=(frontend_code, frontend_log, frontend_err))
    monkeypatch.setattr(runner, "_run_backend_tests", backend)
    monkeypatch.setattr(runner, "_run_frontend_tests", frontend)

    assert runner.run_tests(verbose=True) == max(backend_code, frontend_code)

    text = output.getvalue()
    for log in (backend_log, backend_err, frontend_log, frontend_err):
        assert text.count(log) == 1
    assert text.count("=== Backend test output ===") == 1
    assert text.count("=== Frontend test output ===") == 1
    assert "Test Summary" in text
    backend.assert_called_once()
    frontend.assert_called_once()
    cleanup.assert_called_once()


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("", {"passed": 0, "failed": 0}),
        ("Test Files 4 passed (4)\nTests 5 passed (5)", {"passed": 5, "failed": 0}),
        ("Test Files 2 failed | 20 passed (22)\nTests 3 failed | 256 passed (259)", {"passed": 256, "failed": 3}),
        ("Tests 256 passed | 3 failed (259)", {"passed": 256, "failed": 3}),
        ("Tests 2 failed (2)", {"passed": 0, "failed": 2}),
        ("Tests 5 passed | 2 skipped | 1 todo (8)", {"passed": 5, "failed": 0}),
        ("Tests 1 pending (1)", {"passed": 0, "failed": 0}),
        ("Tests 3 failed | 256 passed (259)\nTest Files 4 passed (4)\nTests 5 passed (5)", {"passed": 261, "failed": 3}),
        ("\x1b[31mTests\x1b[0m 3 failed |\n 256 passed (259)", {"passed": 256, "failed": 3}),
        ("Error: Tests 9 passed (9)", {"passed": 0, "failed": 0}),
    ],
)
def test_vitest_summary_counts_tests_not_files(runner: ModuleType, output: str, expected: dict[str, int]) -> None:
    assert runner._count_vitest_results(output) == expected
