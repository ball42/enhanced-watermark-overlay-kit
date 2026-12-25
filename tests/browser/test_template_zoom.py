"""Template designer in a browser: Fit, 50% and 100% show the render at its real
pixels, pan by mouse, touch and keyboard, and keep the layer boxes in place."""

import json

import pytest

DESIGN = {
    "schema_version": 1, "name": "Zoom", "canvas": {"width": 1290, "height": 2796},
    "background": {"color": "#0B2545"},
    "layers": [
        {"type": "text", "text": "{{device_name}}", "box": {"x": 0.1, "y": 0.6, "w": 0.8, "h": 0.05},
         "size": 0.028, "color": "#FFFFFF", "align": "center"},
        {"type": "qr", "data": "jamf-device:{{jss_id}}", "box": {"x": 0.35, "y": 0.66, "w": 0.3, "h": 0.14}},
    ],
}
SEED = "if (!localStorage.getItem('ewok-drafts')) localStorage.setItem('ewok-template-draft', %s);" % json.dumps(json.dumps(DESIGN))

# How far each layer box is from where its fractions put it on the image, in px.
OFF = """() => {
  const img = document.querySelector('#previewImage').getBoundingClientRect();
  return Math.max(...[...document.querySelectorAll('#overlay .tpl-boxframe')].flatMap((f) => {
    const r = f.getBoundingClientRect();
    const at = (k) => parseFloat(f.style[k]) / 100;
    return [r.left - img.left - at('left') * img.width, r.top - img.top - at('top') * img.height,
      r.width - at('width') * img.width, r.height - at('height') * img.height].map(Math.abs);
  }));
}"""
SCROLL = "() => { const v = document.querySelector('#stageView'); return [v.scrollLeft, v.scrollTop]; }"


def open_designer(page, width=1280, height=900):
    page.add_init_script(SEED)
    page.set_viewport_size({"width": width, "height": height})
    page.goto("/template")
    page.wait_for_function("document.querySelector('#previewImage').naturalWidth === 1290")


def zoom(page, to):
    page.click(f'[data-zoom="{to}"]')


def shown(page):
    return page.evaluate("""() => { const r = document.querySelector('#previewImage').getBoundingClientRect();
        return [r.width, r.height]; }""")


@pytest.mark.parametrize("size", [(1280, 900), (390, 844)])
@pytest.mark.parametrize("to,width", [("50", 645), ("100", 1290)])
def test_each_zoom_shows_real_pixels_with_the_boxes_in_place(page, size, to, width):
    open_designer(page, *size)
    fit = shown(page)
    assert page.get_attribute('[data-zoom="fit"]', "aria-pressed") == "true"
    assert page.evaluate(OFF) < 1
    zoom(page, to)
    assert shown(page) == pytest.approx([width, width * 2796 / 1290], abs=0.6)
    assert page.get_attribute(f'[data-zoom="{to}"]', "aria-pressed") == "true"
    assert page.get_attribute('[data-zoom="fit"]', "aria-pressed") == "false"
    assert page.evaluate(OFF) < 1
    # The page itself does not grow sideways: the panning happens inside the view.
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    view = page.locator("#stageView").bounding_box()
    assert view["height"] <= size[1]
    zoom(page, "fit")
    assert shown(page) == pytest.approx(fit, abs=0.6)


def test_zooming_in_starts_at_the_selected_layer_and_keeps_the_middle(page):
    open_designer(page)
    page.click("#layerList > li:nth-child(2) .layer-select")
    zoom(page, "100")
    middle = """() => { const v = document.querySelector('#stageView').getBoundingClientRect();
        const s = document.querySelector('#stage').getBoundingClientRect();
        return [(v.left + v.width / 2 - s.left) / s.width, (v.top + v.height / 2 - s.top) / s.height]; }"""
    assert page.evaluate(middle) == pytest.approx([0.5, 0.73], abs=0.01)  # the QR's middle
    zoom(page, "50")
    assert page.evaluate(middle) == pytest.approx([0.5, 0.73], abs=0.02)


def test_a_mouse_drag_on_the_wallpaper_pans_and_edits_nothing(page):
    open_designer(page)
    zoom(page, "100")
    page.evaluate("document.querySelector('#stageView').scrollTo(200, 300)")
    before = page.evaluate("localStorage.getItem('ewok-drafts')")
    b = page.locator("#stageView").bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 60, y - 90, steps=3)
    page.mouse.up()
    assert page.evaluate(SCROLL) == [260, 390]
    assert page.evaluate("localStorage.getItem('ewok-drafts')") == before


def test_a_box_dragged_at_100_percent_moves_by_the_same_distance(page):
    open_designer(page)
    page.click("#layerList > li:nth-child(2) .layer-select")
    zoom(page, "100")
    frame = page.locator('#overlay .tpl-boxframe[data-index="1"]')
    b = frame.bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    page.keyboard.down("Alt")  # no snapping
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 40, y + 30, steps=3)
    page.mouse.up()
    page.keyboard.up("Alt")
    now = frame.bounding_box()
    assert [now["x"] - b["x"], now["y"] - b["y"]] == pytest.approx([-40, 30], abs=1)
    assert float(page.input_value('[data-box="x"]')) == pytest.approx(0.35 - 40 / 1290, abs=0.001)


def test_the_keyboard_zooms_and_pans(page):
    open_designer(page)
    page.focus('[data-zoom="fit"]')
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")  # 100%
    assert shown(page)[0] == pytest.approx(1290, abs=0.6)
    page.focus("#stageView")
    page.evaluate("document.querySelector('#stageView').scrollTo(0, 0)")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowDown")
    page.wait_for_function("(() => { const v = document.querySelector('#stageView'); return v.scrollLeft > 20 && v.scrollTop > 20; })()")
    page.keyboard.press("-")
    assert shown(page)[0] == pytest.approx(645, abs=0.6)
    page.keyboard.press("0")
    assert page.get_attribute('[data-zoom="fit"]', "aria-pressed") == "true"
    # At Fit there is nothing to pan, so it is no longer a stop; focus is not dropped.
    assert page.get_attribute("#stageView", "tabindex") is None
    assert page.evaluate("document.activeElement.dataset.zoom") == "fit"


def test_a_box_focused_with_the_keyboard_comes_into_view(page):
    open_designer(page)
    zoom(page, "100")
    page.evaluate("document.querySelector('#stageView').scrollTo(0, 0)")
    page.click("#layerList > li:nth-child(2) .layer-select")
    inside = """() => { const v = document.querySelector('#stageView').getBoundingClientRect();
        const r = document.querySelector('#overlay .tpl-boxframe[data-index="1"]').getBoundingClientRect();
        return r.top < v.bottom && r.bottom > v.top && r.left < v.right && r.right > v.left; }"""
    assert page.evaluate(inside)
    page.focus('#overlay .tpl-boxframe[data-index="1"]')
    page.keyboard.press("+")  # already the largest: stays
    assert shown(page)[0] == pytest.approx(1290, abs=0.6)
    y = page.input_value('[data-box="y"]')
    page.keyboard.press("ArrowDown")  # on a box the arrows still move the box
    assert page.input_value('[data-box="y"]') != y


def test_the_note_says_how_large_the_preview_is(page):
    open_designer(page)
    percent = round(100 * shown(page)[0] / 1290)
    assert f"{percent}%" in page.inner_text("#zoomNote")
    zoom(page, "100")
    assert "real pixels" in page.inner_text("#zoomNote")


def test_an_edit_while_zoomed_keeps_the_place(page):
    open_designer(page)
    zoom(page, "100")
    at = page.evaluate(SCROLL)
    src = page.get_attribute("#previewImage", "src")
    page.fill("#propText", "Hello there")
    page.wait_for_function("(old) => document.querySelector('#previewImage').getAttribute('src') !== old", arg=src)
    page.wait_for_timeout(100)
    assert page.evaluate(SCROLL) == at
    assert shown(page)[0] == pytest.approx(1290, abs=0.6)
    page.select_option("#canvasPreset", "2732x2732")
    page.wait_for_function("document.querySelector('#previewImage').naturalWidth === 2732")
    page.wait_for_function("Math.abs(document.querySelector('#previewImage').getBoundingClientRect().width - 2732) < 1")
    assert page.evaluate(OFF) < 1


def test_a_finger_pans_over_a_box_and_moves_nothing(browser, live_url):
    context = browser.new_context(base_url=live_url, viewport={"width": 390, "height": 844},
                                  has_touch=True, is_mobile=True)
    page = context.new_page()
    try:
        page.add_init_script(SEED)
        page.goto("/template")
        page.wait_for_function("document.querySelector('#previewImage').naturalWidth === 1290")
        page.locator("#stageView").scroll_into_view_if_needed()
        page.tap('[data-zoom="100"]')
        page.evaluate("document.querySelector('#stageView').scrollIntoView({block: 'center'})")
        start = page.evaluate(SCROLL)
        box = page.input_value('[data-box="x"]'), page.input_value('[data-box="y"]')
        b = page.locator("#stageView").bounding_box()
        # The middle of the view is on the selected text box, which is wider than the phone.
        x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        assert page.evaluate("([x, y]) => Boolean(document.elementFromPoint(x, y).closest('.tpl-boxframe'))", [x, y])
        cdp = context.new_cdp_session(page)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        for step in range(1, 9):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x - 15 * step, "y": y}]})
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_function("(at) => document.querySelector('#stageView').scrollLeft > at + 50", arg=start[0])
        assert (page.input_value('[data-box="x"]'), page.input_value('[data-box="y"]')) == box
    finally:
        context.close()


def test_a_set_zooms_the_canvas_being_edited(page):
    open_designer(page)
    page.click("#addCanvas > summary") if page.locator("#addCanvas > summary").count() else page.click(".tpl-add-canvas > summary")
    page.locator(".tpl-add-canvas .tpl-more-menu button").first.click()
    page.wait_for_selector("#frames.is-set")
    page.wait_for_function("document.querySelectorAll('#frames .tpl-frame').length === 2")
    page.wait_for_function("document.querySelector('.tpl-preview:not(.is-stale)')")
    zoom(page, "50")
    natural = page.evaluate("document.querySelector('#previewImage').naturalWidth")
    assert shown(page)[0] == pytest.approx(natural / 2, abs=0.6)
    assert page.evaluate(OFF) < 1
    assert not page.is_visible("#frames .tpl-frame:not(#stageFrame)")
    zoom(page, "fit")
    assert page.is_visible("#frames .tpl-frame:not(#stageFrame)")
