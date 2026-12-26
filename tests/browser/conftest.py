"""Browser tests: the real pages in headless Chromium against a local server.

They need the "browser" dependency group and Playwright's Chromium:

    uv sync --group browser
    uv run playwright install chromium
    uv run pytest tests/browser

Without Playwright or Chromium they are skipped. With REQUIRE_BROWSER=1, as
in CI, they fail instead, so a run can't pass without having run them.
"""

import contextlib
import os
import threading

import pytest

REQUIRE_BROWSER = os.environ.get("REQUIRE_BROWSER") == "1"

if not REQUIRE_BROWSER:
    pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

# Port 0 lets the OS pick a free port, so parallel runs (two worktrees)
# do not collide. EWOK_TEST_PORT still pins one when set.
PORT = int(os.environ.get("EWOK_TEST_PORT", "0"))


@contextlib.contextmanager
def serve(app):
    """Serve app on 127.0.0.1 in a thread and yield its base URL."""
    server = make_server("127.0.0.1", PORT, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@contextlib.contextmanager
def file_chooser(page):
    """page.expect_file_chooser() for a chooser that opens on a key press.

    Playwright tells the page to report choosers without waiting for the
    answer. A key press takes another route, so on a busy page it could get
    there first: the chooser opened with nobody listening, and the wait ran
    out (EWOK-197). The evaluate() goes down the same road as the request, so
    once it answers, the page is listening.
    """
    with page.expect_file_chooser() as chooser:
        page.evaluate("1")
        yield chooser


@pytest.fixture()
def live_url(app):
    with serve(app) as url:
        yield url


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        try:
            chromium = p.chromium.launch()
        except Exception as exc:  # no browser installed
            if REQUIRE_BROWSER:
                raise
            pytest.skip(f"Chromium is not available: {exc}")
        yield chromium
        chromium.close()


@pytest.fixture()
def page(browser, live_url):
    context = browser.new_context(base_url=live_url)
    # Stay local: EWOK requests nothing outside 127.0.0.1 (test_offline_icons.py checks it).
    context.route("**/*", lambda route: route.continue_()
                  if route.request.url.startswith(live_url) else route.abort())
    tab = context.new_page()
    yield tab
    context.close()
