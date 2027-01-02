"""Photo editor: the selects and number or text boxes in the Watermark
section and in each text and image overlay row (.setting-group, and the text
overlay's own text) look and focus like
the other fields (.control-group), in light and dark, at phone and desktop
width, rather than as browser-default controls."""

import pytest

from .test_photo_live import upload

REFERENCE = "#backgroundType"
FIELDS = ["#watermarkPosition", "#watermarkSize", ".overlay-font", ".text-effect",
          ".overlay-size", ".overlay-x", ".overlay-y", ".overlay-text",
          ".image-overlay-x", ".image-overlay-y", ".image-overlay-width", ".image-overlay-height"]
# Every typed field and select of both rows, so a new one can't be left out.
ROW_FIELDS = ":is(.text-overlay-item, .image-overlay-item) :is(select, input[type=text], input[type=number])"
SAME = ["border-top-width", "border-top-style", "border-top-color", "padding-top", "padding-bottom",
        "padding-left", "padding-right", "background-color", "color", "font-size"]
# The size box joins its px/% button, so only its outer corners are round.
RADIUS = ["border-top-left-radius", "border-bottom-left-radius"]

STYLE = """([sel, props]) => {
  const cs = getComputedStyle(document.querySelector(sel));
  return Object.fromEntries(props.map((p) => [p, cs.getPropertyValue(p)]));
}"""


def ready(page, tmp_path, width, dark):
    page.set_viewport_size({"width": width, "height": 900})
    page.emulate_media(color_scheme="dark" if dark else "light")
    upload(page, tmp_path)
    for section in ("backgroundSection", "watermarkSection", "textSection", "imageOverlaySection"):
        page.click(f'[data-section="{section}"]')
    page.click('[data-action="add-text"]')
    page.click('[data-action="add-image-overlay"]')
    page.evaluate("document.querySelector('#backgroundOptions').style.display = 'block'")
    page.wait_for_function("document.getAnimations().every(a => a.playState !== 'running')")


def style(page, sel, props):
    return page.evaluate(STYLE, [sel, props])


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("dark", [False, True])
def test_setting_fields_match_the_control_fields(page, tmp_path, width, dark):
    ready(page, tmp_path, width, dark)
    want = style(page, REFERENCE, SAME + RADIUS)
    assert want["border-top-left-radius"] != "0px"
    for sel in FIELDS:
        got = style(page, sel, SAME + RADIUS)
        assert got == want, sel
    rows = page.locator(ROW_FIELDS).evaluate_all(
        "els => els.filter(e => !e.matches('.color-hex')).map(e => '.' + e.className)")
    assert sorted(rows) == sorted(sel for sel in FIELDS if "overlay" in sel or sel == ".text-effect")
    assert page.evaluate("document.documentElement.scrollWidth") == width


def test_a_setting_select_has_the_control_radius_and_padding(page, tmp_path):
    ready(page, tmp_path, 1280, False)
    props = ["border-radius", "padding"]
    assert style(page, "#watermarkPosition", props) == style(page, REFERENCE, props)


@pytest.mark.parametrize("dark", [False, True])
def test_a_setting_field_takes_the_same_focus_ring(page, tmp_path, dark):
    ready(page, tmp_path, 1280, dark)
    ring = ["box-shadow", "border-top-color", "outline-style"]
    page.focus(REFERENCE)
    page.wait_for_timeout(250)  # the border and shadow transition
    want = style(page, REFERENCE, ring)
    assert want["box-shadow"] != "none"
    for sel in ("#watermarkPosition", "#watermarkSize", ".overlay-font", ".overlay-x", ".overlay-text", ".image-overlay-width"):
        page.focus(sel)
        page.wait_for_timeout(250)
        assert style(page, sel, ring) == want, sel


@pytest.mark.parametrize("width", [390, 1280])
def test_a_position_box_still_shows_its_whole_value(page, tmp_path, width):
    ready(page, tmp_path, width, False)
    for sel in (".overlay-x", ".overlay-y"):
        assert page.evaluate(f"(e => e.scrollWidth <= e.clientWidth)(document.querySelector('{sel}'))"), sel
