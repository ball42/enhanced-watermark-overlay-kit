"""Template designer in a browser: "Try a name" under the name-length strip
shows whether a name no device has yet fits, before it is in Jamf (EWOK-85)."""

import json

import pytest

CSV = ("device_name,asset_tag\r\n"
       "Front Desk iPhone,HR-1\r\n"
       + "W" * 30 + ",HR-2\r\n"
       + "W" * 32 + ",HR-3\r\n"
       "Lab iPad,HR-4\r\n")
LONG = "MSHS-LIBRARY-CART-12-IPAD-SPARE-WITH-A-VERY-LONG-TAIL"
MARK = "#fleetStrip .tpl-fleet-try-mark"


def load(page, csv=CSV, count=4):
    page.set_input_files("#fleetFile", {"name": "fleet.csv", "mimeType": "text/csv", "buffer": csv.encode()})
    page.wait_for_function(f"document.querySelectorAll('#fleetSheet .tpl-fleet-pick').length === {count}"
                           " && document.querySelector('#fleetRecheck').disabled === false")


@pytest.fixture()
def checked(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    load(page)
    return page


@pytest.fixture()
def fresh(page):
    """The designer as first opened: no device list."""
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    return page


def says(page, text):
    page.wait_for_function("(text) => document.querySelector('#fleetTrySay').textContent.includes(text)", arg=text)
    return page.text_content("#fleetTrySay")


def shows(page, text):
    page.wait_for_function("(text) => document.querySelector('#previewStatus').textContent.startsWith('Rendered')"
                           " && document.querySelector('#previewStatus').textContent.includes(text)", arg=text)


def test_a_long_name_warns_in_words_and_is_previewed(checked):
    page = checked
    sent = []
    page.on("request", lambda r: sent.append(r.post_data_json["values"]["device_name"])
            if r.url.endswith("/api/template/preview") else None)
    page.get_by_label("Try a name").fill(LONG)
    said = says(page, "⚠ past the break point")
    assert f"{len(LONG)} characters" in said
    shows(page, LONG)
    assert sent[-1] == LONG
    assert page.get_attribute(MARK, "data-shape") == "triangle"  # the shape says it too


def test_a_name_that_fits_says_so_with_a_hollow_circle(checked):
    checked.fill("#fleetTry", "Library iPad 12")
    assert "15 characters" in says(checked, "✓ fits")
    assert checked.get_attribute(MARK, "data-shape") == "circle"


def test_the_marker_sits_at_the_names_length_and_the_axis_grows_for_it(checked):
    page = checked
    middle = """(s) => { const r = document.querySelector(s).getBoundingClientRect(); return r.left + r.width / 2; }"""
    page.fill("#fleetTry", "x" * len("Front Desk iPhone"))
    same = page.evaluate("""() => { const r = [...document.querySelectorAll('.tpl-fleet-mark')]
      .find((m) => m.title.startsWith('Front Desk iPhone')).getBoundingClientRect(); return r.left + r.width / 2; }""")
    assert abs(page.evaluate(middle, MARK) - same) < 1
    page.fill("#fleetTry", LONG)
    strip = page.locator("#fleetStrip").bounding_box()
    assert strip["x"] < page.evaluate(middle, MARK) < strip["x"] + strip["width"]
    assert page.locator(".tpl-fleet-mark").count() == 4


def test_the_render_decides_not_the_count(checked):
    """Narrow letters print at full size past the list's break point (17)."""
    checked.fill("#fleetTry", "i" * 25)
    assert "Longer than your list's break point" in says(checked, "✓ fits")


def test_it_says_the_size_the_name_prints_at(checked):
    """wallrender lets text shrink to half its size before it warns, so a name
    that fits may still print smaller than a shorter one."""
    page = checked
    sizes = []
    for name in ("Lab iPad 2", "MSHS-LIBRARY-CART-12-IPAD-SPARE-02"):
        page.fill("#fleetTry", name)
        said = says(page, f"✓ fits · {len(name)} characters. Prints at ")
        sizes.append(int(said.split("Prints at ")[1].split(" px")[0]))
    assert sizes[1] < sizes[0]


def test_clearing_goes_back_to_the_sample_device_which_never_changed(checked):
    page = checked
    before = page.input_value("#sampleValues")
    name = page.input_value("#sample-device_name")
    page.fill("#fleetTry", LONG)
    shows(page, LONG)
    assert page.input_value("#sampleValues") == before
    page.click("#fleetTryClear")
    shows(page, name)
    assert page.locator(MARK).count() == 0
    assert page.text_content("#fleetTrySay") == ""
    assert page.evaluate("document.activeElement.id") == "fleetTry"


def test_picking_a_device_ends_the_try(checked):
    page = checked
    page.fill("#fleetTry", LONG)
    says(page, "⚠ past the break point")
    page.click("#fleetSheet .tpl-fleet-pick:has-text('Lab iPad')")
    assert page.input_value("#fleetTry") == ""
    assert page.locator(MARK).count() == 0


def test_a_mark_picked_on_a_grown_axis_stays_current_and_keeps_focus(checked):
    """Ending the try shrinks the axis, which draws the marks anew."""
    page = checked
    page.fill("#fleetTry", LONG)
    says(page, "⚠ past the break point")
    page.locator(".tpl-fleet-mark[tabindex='0']").focus()
    page.keyboard.press("ArrowRight")
    page.keyboard.press("Enter")
    assert page.input_value("#fleetTry") == ""
    assert "Front Desk iPhone" in page.get_attribute(".tpl-fleet-mark[aria-current]", "title")
    assert "Front Desk iPhone" in page.evaluate("document.activeElement.title")
    page.keyboard.press("ArrowLeft")
    assert "Lab iPad" in page.evaluate("document.activeElement.title")


def test_an_edit_to_the_template_checks_the_name_again(checked):
    page = checked
    page.fill("#fleetTry", "W" * 30)
    says(page, "⚠ past the break point")
    page.fill("#propSize", "0.02")
    says(page, "✓ fits")


def test_the_answer_survives_a_new_check_of_the_list(checked):
    page = checked
    page.fill("#fleetTry", LONG)
    says(page, "⚠ past the break point")
    page.click("#fleetRecheck")
    page.wait_for_function("document.querySelector('#fleetRecheck').disabled === false")
    assert page.locator(MARK).count() == 1
    assert "⚠ past the break point" in page.text_content("#fleetTrySay")


def test_the_words_follow_a_newly_loaded_list(checked):
    page = checked
    page.fill("#fleetTry", "i" * 25)
    says(page, "Longer than your list's break point")
    load(page, "device_name\r\nLab iPad\r\nFront Desk iPhone\r\n", 2)
    said = page.text_content("#fleetTrySay")
    assert "✓ fits" in said and "break point" not in said


def test_no_answer_is_never_called_a_fit(checked):
    page = checked
    page.context.route("**/api/template/preview-batch", lambda route: route.abort())
    page.fill("#fleetTry", "Lab iPad 2")
    assert "fits" not in says(page, "✕ Not checked")


def test_a_screen_reader_hears_the_outcome_only_when_it_changes(checked):
    page = checked
    page.evaluate("""() => { window.heard = [];
      new MutationObserver(() => heard.push(document.querySelector('#fleetTryAnnounce').textContent))
        .observe(document.querySelector('#fleetTryAnnounce'), { childList: true, characterData: true, subtree: true }); }""")
    for name in ("Lab iPad 2", "Lab iPad 20", LONG):
        page.fill("#fleetTry", name)
        says(page, f"{len(name)} characters")
        page.wait_for_function("!document.querySelector('#fleetTrySay').textContent.includes('Checking')")
    assert [h for h in page.evaluate("heard") if h] == ["Fits.", "Past the break point."]


def test_the_picture_downloaded_is_named_after_the_tried_name(checked):
    page = checked
    page.fill("#fleetTry", "Library iPad 12")
    shows(page, "Library iPad 12")
    with page.expect_download() as got:
        page.click("#downloadPreview")
    assert got.value.suggested_filename.endswith("-library-ipad-12.png")


def test_a_set_names_the_canvas_the_name_is_too_long_for(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    seen = []

    def answer(route):
        body = route.request.post_data_json
        seen.append(body)
        many = [{"label": "x", "thumb": "", "thumb_canvas": 1, "smallest_text": None, "canvases": [
            {"warnings": [], "kinds": []},
            {"warnings": ["layer 0: text shrank"], "kinds": ["shrank"]}]} for _ in body["devices"]]
        route.fulfill(content_type="application/json", body=json.dumps({"results": many, "readable_px": 20, "canvases": [
            {"id": "a", "label": "iPhone", "readable_px": 20}, {"id": "b", "label": "iPad", "readable_px": 20}]}))

    page.context.route("**/api/template/preview-batch", answer)
    load(page)
    page.fill("#fleetTry", "Lab iPad 2")
    assert "on iPad" in says(page, "⚠ past the break point")
    assert seen[-1]["devices"][0]["device_name"] == "Lab iPad 2"


def test_a_name_can_be_tried_with_no_device_list(fresh):
    """A school with no list yet gets the same answer in words (EWOK-215)."""
    page = fresh
    assert page.is_hidden("#fleetSummary")
    page.get_by_label("Try a name").fill("Library iPad 12")
    assert "15 characters" in says(page, "✓ fits")
    shows(page, "Library iPad 12")
    page.get_by_label("Try a name").fill(LONG)
    assert f"{len(LONG)} characters" in says(page, "⚠ past the break point")
    shows(page, LONG)
    assert page.locator(MARK).count() == 0  # no strip to mark
    page.click("#fleetTryClear")
    assert page.text_content("#fleetTrySay") == ""
    assert page.evaluate("document.activeElement.id") == "fleetTry"


def test_a_list_loaded_during_a_try_keeps_the_name_the_answer_and_the_focus(fresh):
    page = fresh
    page.fill("#fleetTry", LONG)
    says(page, "⚠ past the break point")
    page.evaluate("document.querySelector('#fleetTry').setSelectionRange(2, 5)")
    load(page)
    assert page.locator("#fleetNames #fleetTry").count() == 1  # under the strip now
    assert page.input_value("#fleetTry") == LONG
    assert page.evaluate("[document.activeElement.id, document.activeElement.selectionStart,"
                         " document.activeElement.selectionEnd]") == ["fleetTry", 2, 5]
    assert "⚠ past the break point" in page.text_content("#fleetTrySay")
    assert page.get_attribute(MARK, "data-shape") == "triangle"


def test_a_list_with_no_names_leaves_the_field_in_reach(checked):
    page = checked
    load(page, "asset_tag\r\nHR-1\r\nHR-2\r\n", 2)
    assert page.is_hidden("#fleetNames")
    page.get_by_label("Try a name").fill(LONG)
    assert "list" not in says(page, "⚠ past the break point")
    page.fill("#fleetTry", "Lab iPad 2")
    says(page, "✓ fits")


def test_with_no_layer_that_prints_the_name_it_says_not_checked(fresh):
    page = fresh
    page.fill("#propText", "Front desk")
    page.fill("#fleetTry", "Lab iPad 2")
    assert "No text layer prints the device name" in says(page, "✕ Not checked")
