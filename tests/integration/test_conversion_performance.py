"""Structural tests for lazy web-fetch imports at CLI and API startup."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_isolated(code: str) -> None:
    script = f"import sys\nsys.path.insert(0, {str(REPO_ROOT)!r})\n{textwrap.dedent(code)}"
    proc = subprocess.run([sys.executable, "-B", "-c", script], cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"


def test_cli_startup_does_not_import_fetch_stack() -> None:
    _run_isolated(
        """
        import sys
        import src.cli

        assert src.cli.app is not None
        leaked = sorted(name for name in ("src.fetch", "trafilatura", "html2text") if name in sys.modules)
        assert not leaked, f"CLI startup imported fetch stack: {leaked}"
        """
    )


def test_api_startup_does_not_import_fetch_stack() -> None:
    _run_isolated(
        """
        import sys
        import backend

        # FastAPI can retain included routers rather than flattening app.routes.
        assert "post" in backend.app.openapi()["paths"]["/api/fetch"]
        leaked = sorted(name for name in ("src.fetch", "trafilatura", "html2text") if name in sys.modules)
        assert not leaked, f"API startup imported fetch stack: {leaked}"
        """
    )


def test_lazy_fetch_export_preserves_introspection_and_patch_points() -> None:
    _run_isolated(
        """
        import sys
        import src

        assert "fetch_url" in src.__all__
        assert "fetch_url" in dir(src)
        assert "fetch_url" not in vars(src)
        assert "src.fetch" not in sys.modules

        from src import fetch_url as exported_fetch_url

        assert callable(exported_fetch_url)
        assert src.fetch_url is exported_fetch_url
        assert "src.fetch" in sys.modules

        namespace = {}
        exec("from src import *", namespace)
        assert namespace["fetch_url"] is exported_fetch_url

        import src.fetch as fetch_module

        assert fetch_module.fetch_url is exported_fetch_url
        patch_points = (
            "fetch_url",
            "require",
            "trafilatura",
            "html2text",
            "Spoofer",
            "_Fetcher",
            "_fetch_github_repo",
            "_extract_meta_markdown",
        )
        missing = [name for name in patch_points if not hasattr(fetch_module, name)]
        assert not missing, f"src.fetch lost patch points: {missing}"

        try:
            getattr(src, "missing_export")
        except AttributeError:
            pass
        else:
            raise AssertionError("missing attribute should raise AttributeError")
        """
    )
