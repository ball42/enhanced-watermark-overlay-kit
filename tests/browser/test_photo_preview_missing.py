"""Photo editor in a browser: a preview picture that does not load says why, and keeps its frame."""

import os

import pytest

from tests.browser.test_photo_errors import NOT_RUNNING, failure, uploaded

EXPIRED = "This upload expired after an hour without use. Upload it again."
FRAME = "#previewContainer .preview-container.click-to-place"


def empty(folder):
    for name in os.listdir(folder):
        os.remove(os.path.join(folder, name))


def said_in_the_frame(page):
    page.wait_for_selector(f"{FRAME} .preview-missing")
    assert page.is_hidden("#preview-image")  # no broken picture beside the words
    return page.inner_text(f"{FRAME} .preview-missing").strip()


def test_ewok_away_is_said_and_the_next_render_shows_the_preview(page, tmp_path):
    uploaded(page, tmp_path)
    page.route("**/api/preview/*", lambda route: route.abort())
    page.click("#processBtn")
    status, toast = failure(page)
    assert status == toast == "Not shown: " + NOT_RUNNING
    assert said_in_the_frame(page) == "Not shown: " + NOT_RUNNING
    assert "Failed to load" not in page.inner_text("body")

    page.unroute("**/api/preview/*")
    page.click("#processBtn")
    page.wait_for_function("document.querySelector('#preview-image').naturalWidth > 0")
    assert page.is_visible("#preview-image")
    assert page.locator(".preview-missing").count() == 0


def test_an_expired_upload_is_said_and_can_be_uploaded_again(page, app, tmp_path):
    path = uploaded(page, tmp_path)

    def cleaned_up(route):
        empty(app.config["UPLOAD_FOLDER"])
        empty(app.config["TEMP_FOLDER"])
        route.continue_()

    page.route("**/api/preview/*", cleaned_up)
    page.click("#processBtn")
    status, toast = failure(page)
    assert status == toast == "Not shown: " + EXPIRED
    assert said_in_the_frame(page) == "Not shown: " + EXPIRED
    assert page.is_disabled("#processBtn")
    assert page.is_hidden("#downloadSection")  # nothing is left to download

    page.unroute("**/api/preview/*")
    page.set_input_files("#fileInput", str(path))
    page.wait_for_function("document.querySelector('#preview-image').naturalWidth > 0")
    page.click("#processBtn")
    page.wait_for_selector("#preview-image[src^='/api/preview/']", timeout=3000)
    assert page.is_visible("#downloadSection")


def test_a_lost_result_can_be_made_again_from_the_upload(page, app, tmp_path):
    uploaded(page, tmp_path)

    def cleaned_up(route):
        empty(app.config["TEMP_FOLDER"])
        route.continue_()

    page.route("**/api/preview/*", cleaned_up)
    page.click("#processBtn")
    status, _ = failure(page)
    assert status == "Not shown: This preview expired after an hour without use. Click Update preview to make it again."
    assert page.inner_text("#processBtn").strip() == "Update preview"

    page.unroute("**/api/preview/*")
    page.click("#processBtn")
    page.wait_for_function("document.querySelector('#preview-image').naturalWidth > 0")


def test_letting_go_of_compare_brings_the_result_back(page, tmp_path):
    uploaded(page, tmp_path)
    page.click("#processBtn")
    page.wait_for_selector("#preview-image[src^='/api/preview/']")
    page.wait_for_function("document.querySelector('#processBtn').disabled === false")
    page.route("**/api/original/*", lambda route: route.abort())
    # The browser may hold the upload's picture already: ask under a new address.
    page.evaluate("document.querySelector('#preview-image').src = '/api/original/other.png'")
    assert said_in_the_frame(page) == "Not shown: " + NOT_RUNNING
    page.focus("#compareBtn")
    page.keyboard.down(" ")
    page.keyboard.up(" ")
    page.wait_for_function("!document.querySelector('.preview-missing')")
    assert page.is_visible("#preview-image")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_words_fit_a_phone(page, tmp_path, theme):
    page.emulate_media(color_scheme=theme)
    page.set_viewport_size({"width": 390, "height": 844})
    uploaded(page, tmp_path)
    page.route("**/api/preview/*", lambda route: route.abort())
    page.click("#processBtn")
    said_in_the_frame(page)
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
