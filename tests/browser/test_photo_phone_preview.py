"""Photo editor on a phone: the preview stays on screen, in a strip at most a
third of the screen tall, while the sliders below it are moved, and the strip
never covers the control being used."""

import pytest

from tests.conftest import make_test_image

from .test_photo_live import drag
from .test_photo_reset import open_section

PHONE = {"width": 390, "height": 844}

IN_VIEW = """(sel) => {
  const r = document.querySelector(sel).getBoundingClientRect();
  return r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;
}"""

# The control's centre is the control itself, not the preview strip over it.
UNCOVERED = """(sel) => {
  const el = document.querySelector(sel);
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return hit === el || el.contains(hit);
}"""


def upload(page, tmp_path, size):
    path = tmp_path / "photo.png"
    path.write_bytes(make_test_image(*size, (40, 120, 200)).getvalue())
    page.goto("/")
    page.set_input_files("#fileInput", str(path))
    page.wait_for_selector("#preview-image[src^='/api/original/']")
    page.wait_for_function("document.querySelector('#preview-image').complete")


@pytest.mark.parametrize("size", [(1200, 800), (600, 1300)], ids=["landscape", "portrait"])
def test_the_preview_is_on_screen_while_brightness_moves(page, tmp_path, size):
    page.set_viewport_size(PHONE)
    upload(page, tmp_path, size)
    with page.expect_request(lambda r: r.url.endswith("/api/process"), timeout=3000):
        drag(page, "#brightness", 0.8)
    page.wait_for_selector("#preview-image[src^='/api/preview/']", timeout=3000)
    assert page.evaluate(IN_VIEW, "#brightness")
    assert page.evaluate(UNCOVERED, "#brightness")
    assert page.evaluate(IN_VIEW, "#preview-image")


def test_the_preview_follows_to_the_last_slider(page, tmp_path):
    page.set_viewport_size(PHONE)
    upload(page, tmp_path, (1200, 800))
    open_section(page, "watermarkSection")
    page.fill("#watermarkText", "DRAFT")
    drag(page, "#watermarkOpacity", 0.9)
    assert page.evaluate("scrollY") > 844, "the opacity slider should be far down the page"
    assert page.evaluate(IN_VIEW, "#watermarkOpacity")
    assert page.evaluate(UNCOVERED, "#watermarkOpacity")
    assert page.evaluate(IN_VIEW, "#preview-image")


@pytest.mark.parametrize("size", [(1200, 800), (600, 1300)], ids=["landscape", "portrait"])
def test_the_strip_is_at_most_a_third_of_the_screen(page, tmp_path, size):
    page.set_viewport_size(PHONE)
    upload(page, tmp_path, size)
    page.evaluate("window.scrollTo(0, 1500)")
    box = page.locator(".preview-panel").bounding_box()
    assert box["height"] <= PHONE["height"] / 3, box
    assert page.evaluate("document.documentElement.scrollWidth") == PHONE["width"]


def test_a_focused_control_is_not_hidden_under_the_strip(page, tmp_path):
    page.set_viewport_size(PHONE)
    upload(page, tmp_path, (1200, 800))
    open_section(page, "watermarkSection")
    page.focus("#watermarkPosition")
    assert page.evaluate(UNCOVERED, "#watermarkPosition")


def test_the_desktop_layout_keeps_the_preview_beside_the_controls(page, tmp_path):
    page.set_viewport_size({"width": 1280, "height": 800})
    upload(page, tmp_path, (1200, 800))
    controls = page.locator(".controls-panel").bounding_box()
    preview = page.locator(".preview-panel").bounding_box()
    assert preview["x"] > controls["x"] + controls["width"] - 1
