"""Template designer in a browser: when EWOK stops, the preview says so,
says how to start it, and offers Try again, which renders once it is back."""

import pytest

PREVIEW = "**/api/template/preview"
STATUS = "document.querySelector('#previewStatus').textContent"


def rendered(page):
    page.wait_for_function(f"{STATUS}.startsWith('Rendered')")


def not_rendered(page):
    page.wait_for_function(f"{STATUS}.startsWith('Not rendered')")


def test_ewok_stopped_says_not_rendered_how_to_start_it_and_try_again_renders(page):
    page.goto("/template")
    rendered(page)
    assert "No warnings" in page.inner_text("#warningCount")

    page.route(PREVIEW, lambda r: r.abort("connectionrefused"))
    page.select_option("#samplePreset", "1")
    not_rendered(page)

    badge = page.locator("#warningCount")
    assert "Not rendered" in badge.inner_text()
    assert "No warnings" not in badge.inner_text()
    assert badge.locator("i.fa-circle-xmark").count() == 1
    assert "rb-badge--ok" not in badge.get_attribute("class")

    status = page.inner_text("#previewStatus")
    assert "EWOK is not running" in status
    assert "uv run ewok" in status
    assert "EWOK is not running" in page.text_content("#previewAnnounce")
    # The last picture stays, marked out of date.
    assert "is-stale" in page.get_attribute(".tpl-preview", "class")
    assert page.locator("#previewImage").is_visible()

    retry = page.locator("#previewRetry")
    assert retry.is_visible()

    # Still down: Try again says so again and stays.
    retry.click()
    not_rendered(page)
    assert retry.is_visible()
    assert "EWOK is not running" in page.inner_text("#previewStatus")

    # Back up: Try again renders without another edit.
    page.unroute(PREVIEW)
    retry.click()
    rendered(page)
    assert "No warnings" in badge.inner_text()
    assert "rb-badge--danger" not in badge.get_attribute("class")
    assert not retry.is_visible()
    assert "is-stale" not in page.get_attribute(".tpl-preview", "class")
    # Focus is not dropped on the page body when the button goes.
    assert page.evaluate("document.activeElement.id") == "previewStatus"


def test_a_server_error_says_so_in_words_without_a_code_and_offers_try_again(page):
    page.goto("/template")
    rendered(page)
    page.route(PREVIEW, lambda r: r.fulfill(status=500, content_type="text/html",
                                             body="<html><body>Internal Server Error</body></html>"))
    page.select_option("#samplePreset", "1")
    not_rendered(page)
    status = page.inner_text("#previewStatus")
    assert "500" not in status and "500" not in page.inner_text("#warningList")
    assert "could not be used" not in status  # not blamed on the template
    assert "EWOK had a problem" in status
    assert "Not rendered" in page.inner_text("#warningCount")
    assert page.locator("#previewRetry").is_visible()
    page.unroute(PREVIEW)
    page.click("#previewRetry")
    rendered(page)


@pytest.mark.parametrize("zoom", [1, 2])
def test_try_again_is_a_44px_target_on_a_phone(browser, live_url, zoom):
    context = browser.new_context(base_url=live_url, viewport={"width": 390, "height": 844})
    tab = context.new_page()
    try:
        tab.goto("/template")
        rendered(tab)
        if zoom == 2:
            tab.evaluate("document.documentElement.style.fontSize = '200%'")
        tab.route(PREVIEW, lambda r: r.abort("connectionrefused"))
        tab.select_option("#samplePreset", "1")
        not_rendered(tab)
        box = tab.locator("#previewRetry").bounding_box()
        assert box["height"] >= 44 and box["width"] >= 44
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
    finally:
        context.close()
