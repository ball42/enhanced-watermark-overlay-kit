"""REQUIRE_BROWSER=1 (CI's browser job) turns "no browser, skipped" into a failure.

A stand-in playwright package goes first on the path, so these run the same
with or without the real one installed.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

NO_PACKAGE = "raise ModuleNotFoundError(\"No module named 'playwright'\", name='playwright')\n"
NO_CHROMIUM = """
import contextlib


class _Chromium:
    def launch(self, **kwargs):
        raise RuntimeError("Executable doesn't exist")


class _Playwright:
    chromium = _Chromium()


@contextlib.contextmanager
def sync_playwright():
    yield _Playwright()
"""


def run_a_browser_test(tmp_path, sync_api, require):
    package = tmp_path / "playwright"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "sync_api.py").write_text(sync_api)
    env = {k: v for k, v in os.environ.items() if k != "REQUIRE_BROWSER"}
    env["PYTHONPATH"] = str(tmp_path)
    if require:
        env["REQUIRE_BROWSER"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", "tests", "-k", "test_buttons"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("sync_api", [NO_PACKAGE, NO_CHROMIUM], ids=["no-playwright", "no-chromium"])
def test_a_missing_browser_skips_on_a_desk_and_fails_when_required(tmp_path, sync_api):
    (tmp_path / "desk").mkdir()
    (tmp_path / "ci").mkdir()
    desk = run_a_browser_test(tmp_path / "desk", sync_api, require=False)
    assert "skipped" in desk.stdout and "failed" not in desk.stdout and "error" not in desk.stdout, desk.stdout
    ci = run_a_browser_test(tmp_path / "ci", sync_api, require=True)
    assert ci.returncode not in (0, 5), ci.stdout
    assert "skipped" not in ci.stdout, ci.stdout
