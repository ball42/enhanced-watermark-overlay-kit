"""Template designer in a browser: a server error is said in words, never as a status code.

Flask answers an unhandled error with its HTML 500 page. Each action under
/api/template/ that fails that way says EWOK had a problem and what to do next.
"""

import io
import json
import re

import pytest
from PIL import Image

PAGE_500 = "<!doctype html><title>500 Internal Server Error</title><h1>Internal Server Error</h1>"
SAID = "EWOK had a problem with that. Try again; if it keeps happening, restart EWOK."


def png():
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (200, 30, 30)).save(buf, "PNG")
    return buf.getvalue()


def fail(route):
    route.fulfill(status=500, content_type="text/html; charset=utf-8", body=PAGE_500)


def no_code(text):
    assert not re.search(r"\b[45]\d\d\b", text), text
    assert "answered" not in text, text


def open_designer(page):
    resp = page.request.post("/api/template/assets", multipart={
        "id": "spare", "file": {"name": "spare.png", "mimeType": "image/png", "buffer": png()}})
    assert resp.ok
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.click("#assetsSection > summary")  # the Assets section starts collapsed
    page.wait_for_selector('[aria-label="Delete asset spare"]')


def status_after(page, selector, start):
    page.wait_for_function(
        "([s, w]) => document.querySelector(s).textContent.startsWith(w)", arg=[selector, start])
    return page.text_content(selector)


def test_deleting_an_asset_says_ewok_had_a_problem(page):
    open_designer(page)
    page.route("**/api/template/assets/spare", fail)
    page.click('[aria-label="Delete asset spare"]')
    text = status_after(page, "#assetStatus", "Not deleted")
    assert text == f"Not deleted: {SAID}"
    no_code(text)


def test_undo_after_delete_says_ewok_had_a_problem(page):
    open_designer(page)
    page.click('[aria-label="Delete asset spare"]')
    page.wait_for_selector('[aria-label="Undo deleting spare"]')
    page.route("**/api/template/assets/spare/restore*", fail)
    page.click('[aria-label="Undo deleting spare"]')
    text = status_after(page, "#assetStatus", "Not restored")
    assert text == f"Not restored: {SAID}"
    no_code(text)


def test_uploading_an_asset_says_ewok_had_a_problem(page):
    open_designer(page)
    page.route("**/api/template/assets", lambda r: fail(r) if r.request.method == "POST" else r.continue_())
    page.set_input_files("#assetFile", files=[{"name": "fresh.png", "mimeType": "image/png", "buffer": png()}])
    text = status_after(page, "#assetStatus", "Upload failed")
    assert text == f"Upload failed: {SAID}"
    no_code(text)


@pytest.mark.parametrize("button, route", [
    ("#downloadPackage", "**/api/template/package"),
    ("#downloadBundle", "**/api/template/export"),
])
def test_export_says_ewok_had_a_problem(page, button, route):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.route(route, fail)
    if button == "#downloadBundle":
        page.click("#moreActions > summary")
    page.click(button)
    text = status_after(page, "#ioStatus", "Not exported")
    assert text == f"Not exported: {SAID}"
    no_code(text)


def test_a_json_error_from_ewok_keeps_its_own_words(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.route("**/api/template/package", lambda r: r.fulfill(
        status=500, content_type="application/json", body=json.dumps({"error": "The library folder is read-only."})))
    page.click("#downloadPackage")
    assert status_after(page, "#ioStatus", "Not exported") == "Not exported: The library folder is read-only."
