"""Photo editor on a phone: every text field and select is at least 16 px,
since iPhone Safari zooms the page into a focused field under 16 px, and the
page still has no sideways scroll."""

import pytest

from .test_photo_live import upload

SMALL_FIELDS = """() => [...document.querySelectorAll('input, select, textarea')]
  .filter((e) => !e.matches('[type=range], [type=color], [type=checkbox], [type=radio], [type=file], [type=button], [type=submit], [type=hidden]'))
  .filter((e) => e.checkVisibility({ visibilityProperty: true }))
  .map((e) => [e, parseFloat(getComputedStyle(e).fontSize)])
  .filter(([, size]) => size < 15.99)
  .map(([e, size]) => `${e.id || e.name || e.className || e.tagName} ${size}px`)"""

COUNT = """() => [...document.querySelectorAll('input, select, textarea')]
  .filter((e) => !e.matches('[type=range], [type=color], [type=checkbox], [type=radio], [type=file], [type=button], [type=submit], [type=hidden]'))
  .filter((e) => e.checkVisibility({ visibilityProperty: true })).length"""


def open_everything(page, tmp_path):
    upload(page, tmp_path)
    for section in ("wallpaperSection", "textSection", "imageOverlaySection",
                    "backgroundSection", "watermarkSection"):
        header = page.locator(f'[data-section="{section}"]')
        if header.get_attribute("aria-expanded") == "false":
            header.click()
    page.click('[data-action="add-text"]')
    page.click('[data-action="add-image-overlay"]')
    page.evaluate("window.scrollTo(0, 0)")


@pytest.mark.parametrize("width", [320, 390, 900])
def test_every_field_is_16px_on_a_phone(page, tmp_path, width):
    page.set_viewport_size({"width": width, "height": 900})
    open_everything(page, tmp_path)
    assert page.evaluate(COUNT) >= 15  # the ticket counted 15 at 14 px
    assert page.evaluate(SMALL_FIELDS) == []


@pytest.mark.parametrize("width", [320, 390])
def test_no_sideways_scroll_with_16px_fields(page, tmp_path, width):
    page.set_viewport_size({"width": width, "height": 900})
    open_everything(page, tmp_path)
    assert page.evaluate(
        "document.documentElement.scrollWidth === document.documentElement.clientWidth")
