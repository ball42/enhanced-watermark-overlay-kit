"""Template designer on a phone: the wallpaper stays on screen, in a strip at
the top, while a field far above the full preview is edited, with the keyboard
up too, and the strip never covers the field."""

import pytest

PHONE = {"width": 390, "height": 844}

# Where the strip, the field and the part of the page a person can see are.
# With the keyboard up that part is the visual viewport, not the window.
LAYOUT = """(sel) => {
  const box = (el) => { const r = el.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, height: r.height }; };
  const vv = window.visualViewport;
  const img = document.querySelector('#stripImage');
  return { strip: box(document.querySelector('#liveStrip')), image: box(img), loaded: img.naturalWidth,
    field: box(document.querySelector(sel)), top: vv.offsetTop, bottom: vv.offsetTop + vv.height };
}"""

# A keyboard: the window keeps its size, the part that shows is shorter and
# (as iPhone Safari does) starts further down.
KEYBOARD = """
const vv = new EventTarget();
Object.assign(vv, { height: 844, width: 390, offsetTop: 0, offsetLeft: 0, scale: 1 });
Object.defineProperty(window, 'visualViewport', { value: vv });
window.keyboard = (height, offsetTop) => {
  Object.assign(vv, { height, offsetTop });
  vv.dispatchEvent(new Event('resize'));
  vv.dispatchEvent(new Event('scroll'));
};
"""


@pytest.fixture()
def phone(page):
    page.set_viewport_size(PHONE)
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.evaluate("document.querySelectorAll('details.tpl-section').forEach((d) => { d.open = true; })")
    return page


def settled(page):
    page.wait_for_function("!document.querySelector('.tpl-preview').classList.contains('is-stale')")
    page.wait_for_function("document.querySelector('#stripImage').src === document.querySelector('#previewImage').src")


def assert_seen(page, sel):
    at = page.evaluate(LAYOUT, sel)
    assert at["loaded"] > 0
    assert at["image"]["height"] >= 80, at
    assert at["image"]["top"] >= at["top"] and at["image"]["bottom"] <= at["bottom"], at
    assert at["strip"]["left"] >= 0 and at["strip"]["right"] <= PHONE["width"], at
    assert at["field"]["top"] >= at["strip"]["bottom"], f"the strip covers {sel}: {at}"
    assert at["field"]["bottom"] <= at["bottom"], f"{sel} is off the screen: {at}"


@pytest.mark.parametrize("sel", ["[data-box='x']", "#propText", "#propSize", "#sample-device_name"])
def test_the_wallpaper_is_on_screen_while_a_field_is_edited(phone, sel):
    phone.click(sel)
    phone.wait_for_selector("#liveStrip", state="visible")
    before = phone.get_attribute("#stripImage", "src")
    phone.fill(sel, "0.02" if phone.get_attribute(sel, "type") == "number" else "Front desk")
    phone.wait_for_function("(old) => document.querySelector('#stripImage').src !== old", arg=before)
    settled(phone)
    assert_seen(phone, sel)
    assert phone.evaluate("(sel) => document.activeElement === document.querySelector(sel)", sel)


def test_it_stays_with_the_field_when_the_keyboard_opens(page):
    page.add_init_script(KEYBOARD)
    page.set_viewport_size(PHONE)
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.click("#propText")
    page.evaluate("keyboard(400, 0)")
    page.wait_for_timeout(100)
    assert_seen(page, "#propText")
    page.evaluate("keyboard(400, 180)")  # Safari pans the page under the keyboard
    page.wait_for_timeout(100)
    assert_seen(page, "#propText")
    strip = page.locator("#liveStrip").bounding_box()
    assert strip["height"] <= 400 * 0.4, strip


def test_nothing_covers_the_field_at_200_percent_text(phone):
    phone.evaluate("document.documentElement.style.fontSize = '200%'")
    phone.set_viewport_size({"width": 390, "height": 420})
    phone.click("#propSize")
    phone.wait_for_selector("#liveStrip", state="visible")
    phone.wait_for_timeout(100)
    assert phone.evaluate("""() => {
      const field = document.querySelector('#propSize');
      const r = field.getBoundingClientRect();
      return [r.top + 4, r.bottom - 4].every((y) => document.elementFromPoint(r.left + r.width / 2, y) === field);
    }""")


def test_the_layer_being_edited_is_shown_close_up(phone):
    phone.click("#propText")
    phone.wait_for_selector("#stripZoom", state="visible")
    seen = phone.evaluate("""() => {
      const r = document.querySelector('#stripZoom').getBoundingClientRect();
      const img = document.querySelector('#stripZoomImage').getBoundingClientRect();
      const whole = document.querySelector('#stripImage').getBoundingClientRect();
      const box = Object.fromEntries([...document.querySelectorAll('[data-box]')].map((i) => [i.dataset.box, +i.value]));
      return { left: img.left + box.x * img.width - r.left, right: r.right - img.left - (box.x + box.w) * img.width,
        top: img.top + box.y * img.height - r.top, bottom: r.bottom - img.top - (box.y + box.h) * img.height,
        times: img.width / whole.width };
    }""")
    assert min(seen["left"], seen["right"], seen["top"], seen["bottom"]) >= -0.5, seen
    assert seen["times"] > 1.5, seen
    phone.click("#sample-device_name")  # not a layer's field: the whole wallpaper only
    phone.wait_for_selector("#stripZoom", state="hidden")


def test_it_says_in_words_how_the_render_went(phone):
    phone.click("#sample-device_name")
    phone.wait_for_selector("#liveStrip", state="visible")
    assert phone.inner_text("#stripSay").strip() == "No warnings"
    phone.fill("#sample-device_name", "W" * 48)
    phone.wait_for_function("/Updating/.test(document.querySelector('#stripSay').textContent)")
    phone.wait_for_function("/\\d+ warnings?/.test(document.querySelector('#stripSay').textContent)")
    phone.route("**/api/template/preview", lambda route: route.abort())
    phone.fill("#sample-device_name", "iPad")
    phone.wait_for_function("/Not rendered/.test(document.querySelector('#stripSay').textContent)")


def test_it_goes_when_the_field_is_left_and_the_action_bar_is_back(phone):
    phone.click("#propText")
    phone.wait_for_selector("#liveStrip", state="visible")
    phone.evaluate("document.activeElement.blur()")
    phone.wait_for_selector("#liveStrip", state="hidden")
    assert phone.evaluate("document.querySelector('.tpl-actionbar').getBoundingClientRect().top") >= 0


def test_a_tap_on_it_goes_to_the_full_preview(phone):
    phone.click("#propText")
    phone.click("#liveStrip")
    phone.wait_for_selector("#liveStrip", state="hidden")
    phone.wait_for_function("""() => {
      const r = document.querySelector('#stage').getBoundingClientRect();
      const bar = document.querySelector('.tpl-actionbar').getBoundingClientRect();
      return r.top >= bar.bottom - 1 && r.top < innerHeight / 2;
    }""")


def test_fields_do_not_make_an_iphone_zoom_in(phone):
    """Safari zooms the page into a focused field whose text is under 16 px."""
    small = phone.evaluate("""() => [...document.querySelectorAll('input, select, textarea')]
      .filter((e) => e.getClientRects().length && !['checkbox', 'radio', 'color', 'file'].includes(e.type))
      .filter((e) => parseFloat(getComputedStyle(e).fontSize) < 16).map((e) => e.id || e.className || e.dataset.box)""")
    assert small == []


def test_the_desktop_has_no_strip(page):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.click("#propText")
    page.wait_for_timeout(100)
    assert not page.is_visible("#liveStrip")
