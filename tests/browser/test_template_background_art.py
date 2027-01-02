"""Canvas › Background › Image in a browser: crop a photo to the canvas, darken,
blur and tint it behind the layers, keep it, and work on it again."""

import io
import json

import pytest
from PIL import Image

from tests.browser.conftest import file_chooser
from tests.browser.test_template_fleet_stale_contrast import AXE


def picture(width=1600, height=1200, left=(235, 235, 235), right=(20, 30, 40)):
    image = Image.new("RGB", (width, height), left)
    image.paste(right, (width // 2, 0, width, height))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def as_file(name="lobby.png", **kind):
    return {"name": name, "mimeType": "image/png", "buffer": picture(**kind)}


@pytest.fixture()
def designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    return page


def opened(page, **kind):
    """A photo uploaded as the background, its crop and sliders open."""
    page.check('input[name="bgKind"][value="asset"]')
    page.set_input_files("#bgFile", as_file(**kind))
    page.wait_for_selector("#bgArt")
    page.wait_for_function("document.querySelector('#bgCropImage').naturalWidth > 0")
    settled(page)


def settled(page):
    """The picture on screen is the one the sliders say."""
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered')"
                           " && !document.querySelector('#bgArt').dataset.busy")
    page.wait_for_function("document.querySelector('#previewImage').complete")


def slide(page, name, value):
    page.locator(f"#{name}").evaluate(
        "(e, v) => { e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); }", str(value))


def pixel(page, x, y):
    """A pixel of the preview, by fractions of it."""
    return page.evaluate("""([x, y]) => { const i = document.querySelector('#previewImage');
      const c = document.createElement('canvas'); c.width = i.naturalWidth; c.height = i.naturalHeight;
      const g = c.getContext('2d'); g.drawImage(i, 0, 0);
      return [...g.getImageData(Math.floor(x * c.width), Math.floor(y * c.height), 1, 1).data].slice(0, 3); }""", [x, y])


def near(got, want, by=8):
    return all(abs(a - b) <= by for a, b in zip(got, want))


def assets(page):
    return {a["id"]: a for a in page.request.get("/api/template/assets").json()["assets"]}


def background(page):
    draft = page.evaluate("""() => { const id = JSON.parse(localStorage.getItem('ewok-drafts'))[0].id;
      return localStorage.getItem('ewok-draft:' + id); }""")
    return json.loads(draft)["template"]["background"]


def save(page, button="#artSave"):
    page.click(button)
    page.wait_for_selector("#bgArt", state="hidden")


def test_a_photo_is_cropped_darkened_and_blurred_and_the_warnings_follow(designer):
    page = designer
    opened(page)
    slide(page, "artX", 0)  # the light half, behind white text
    page.wait_for_function("/^ *[0-9]+ warning/.test(document.querySelector('#warningCount').textContent)")
    settled(page)
    assert near(pixel(page, 0.05, 0.05), (235, 235, 235))
    slide(page, "artDarken", 70)
    page.wait_for_function("document.querySelector('#warningCount').textContent.includes('No warnings')")
    settled(page)
    assert near(pixel(page, 0.05, 0.05), (70, 70, 70))
    assert page.inner_text("output[for=artDarken]") == "70%"
    slide(page, "artDarken", 30)
    slide(page, "artBlur", 10)
    save(page)
    assert "Saved as lobby-bg" in page.inner_text("#bgStatus")
    assert page.input_value("#bgAsset") == "lobby-bg"
    assert background(page) == {"asset": "lobby-bg"}
    made = assets(page)["lobby-bg"]
    assert (made["width"], made["height"]) == (1290, 2796)
    assert made["made"]["source"] == "lobby"
    assert {k: made["made"]["settings"][k] for k in ("x", "darken", "blur")} == {"x": 0, "darken": 30, "blur": 10}
    assert page.evaluate("document.activeElement.id") == "bgAdjust"


def test_it_opens_again_with_its_settings_after_a_reload_and_saves_over(designer):
    page = designer
    opened(page)
    slide(page, "artDarken", 30)
    save(page)
    page.wait_for_function("document.querySelector('#shelfState').textContent.includes('Saved')")
    page.on("dialog", lambda d: d.accept())
    page.reload()
    page.wait_for_function("document.querySelector('#bgAsset').value === 'lobby-bg'")
    page.click("#bgAdjust")
    assert page.input_value("#artDarken") == "30"
    assert page.inner_text("#bgArtTitle") == "Adjusting lobby"
    slide(page, "artDarken", 60)
    assert page.inner_text("#artSave").strip() == "Save over lobby-bg"
    save(page)
    assert assets(page)["lobby-bg"]["made"]["settings"]["darken"] == 60
    # Undo brings the older picture back, with the settings it had.
    page.click("#bgStatus button")
    page.wait_for_function("document.querySelector('#bgStatus').textContent.includes('is back')")
    assert assets(page)["lobby-bg"]["made"]["settings"]["darken"] == 30
    page.click("#bgAdjust")
    slide(page, "artDarken", 45)
    save(page, "#artSaveNew")
    new = background(page)["asset"]
    assert new not in ("lobby", "lobby-bg")
    assert assets(page)["lobby-bg"]["made"]["settings"]["darken"] == 30
    assert assets(page)[new]["made"]["settings"]["darken"] == 45


def test_the_crop_moves_by_mouse_by_key_and_by_slider(designer):
    page = designer
    opened(page)
    frame = page.locator("#bgCropFrame")
    frame.scroll_into_view_if_needed()
    image, box = page.locator("#bgCropImage").bounding_box(), frame.bounding_box()
    assert box["width"] / box["height"] == pytest.approx(1290 / 2796, rel=0.03)
    assert box["height"] == pytest.approx(image["height"], abs=2)
    assert page.is_disabled("#artY")
    assert page.inner_text("output[for=artY]").startswith("No room")
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 20)
    page.mouse.down()
    page.mouse.move(box["x"] + 900, box["y"] + 20, steps=4)
    page.mouse.up()
    assert page.input_value("#artX") == "100"
    settled(page)
    assert near(pixel(page, 0.05, 0.05), (20, 30, 40))
    frame.focus()
    for _ in range(30):
        page.keyboard.press("Shift+ArrowLeft")
    assert page.input_value("#artX") == "0"
    page.keyboard.press("+")
    assert float(page.input_value("#artZoom")) > 100
    assert frame.bounding_box()["height"] < box["height"]
    page.keyboard.press("ArrowDown")
    assert float(page.input_value("#artY")) > 50


def test_the_frame_takes_the_shape_of_another_canvas(designer):
    page = designer
    opened(page)
    page.select_option("#canvasPreset", "2732x2732")
    box = page.locator("#bgCropFrame").bounding_box()
    assert box["width"] == pytest.approx(box["height"], abs=2)
    page.wait_for_function("document.querySelector('#previewImage').naturalWidth === 2732")
    save(page)
    assert assets(page)["lobby-bg"]["width"] == 2732


def test_cancel_and_reset_change_nothing(designer):
    page = designer
    opened(page)
    slide(page, "artDarken", 90)
    page.click("#artReset")
    assert page.input_value("#artDarken") == "0"
    slide(page, "artDarken", 90)
    page.click("#artCancel")
    assert page.is_hidden("#bgArt")
    assert list(assets(page)) == ["lobby"]
    page.wait_for_timeout(700)
    settled(page)
    assert max(pixel(page, 0.05, 0.05)) > 15  # not the darkened one
    assert background(page) == {"asset": "lobby"}


def test_a_download_waits_for_save_or_cancel(designer):
    page = designer
    opened(page)
    downloads = []
    page.on("download", lambda d: downloads.append(d))
    slide(page, "artDarken", 40)
    page.click("#downloadPackage")
    assert "Not downloaded" in page.inner_text("#ioStatus")
    assert page.evaluate("document.activeElement.id") == "artSave"
    assert "Background changes not saved" in page.locator("#preflightList").text_content()
    page.click("#moreActions > summary")
    page.click("#downloadJson")
    assert "Not downloaded" in page.inner_text("#ioStatus")
    assert not downloads
    save(page)
    with page.expect_download() as got:
        page.click("#downloadPackage")
    with open(got.value.path(), encoding="utf-8") as package:
        assert list(json.load(package)["assets"]) == ["lobby-bg"]


def test_undo_of_a_layer_leaves_the_sliders_alone(designer):
    page = designer
    opened(page)
    page.wait_for_timeout(400)
    slide(page, "artDarken", 40)
    page.click('[data-add="panel"]')
    page.wait_for_timeout(400)
    page.click("#undoButton")
    assert page.is_visible("#bgArt")
    assert page.input_value("#artDarken") == "40"
    page.click("#undoButton")  # the photo itself as the background
    assert page.is_hidden("#bgArt")


def test_another_background_or_template_closes_it(designer):
    page = designer
    opened(page)
    page.check('input[name="bgKind"][value="color"]')
    assert page.is_hidden("#bgArt")
    page.check('input[name="bgKind"][value="asset"]')
    page.click("#bgAdjust")
    slide(page, "artDarken", 40)
    page.on("dialog", lambda d: d.accept())
    page.click("#moreActions > summary")
    page.click("#newTemplate")
    assert page.is_hidden("#bgArt")
    assert page.inner_text("#bgStatus") == "The background changes were not saved."


def test_a_set_can_crop_the_same_photo_for_each_canvas(designer):
    page = designer
    opened(page)
    slide(page, "artDarken", 30)
    save(page)
    page.click("#addCanvas > summary")
    page.click("#addCanvasMenu button >> nth=0")
    page.wait_for_selector("#setFoot", state="visible")
    page.check('input[name="bgKind"][value="asset"]')
    page.click("#bgAdjust")
    assert page.input_value("#artDarken") == "30"  # from the same photo, with the same look
    box = page.locator("#bgCropFrame").bounding_box()
    assert box["width"] == pytest.approx(box["height"], abs=2)
    assert page.inner_text("#artSave").strip() == "Save background"  # the iPhone uses lobby-bg too
    save(page)
    assert page.input_value("#bgAsset") == "lobby-bg-2"
    assert background(page) == {"asset": "lobby-bg"}


FRAME = "#frames .tpl-frame[data-canvas='ipad-square'] img"


def frame_is(page, want):
    """Wait until the top left of the iPad's frame beside the stage is this grey."""
    page.wait_for_function("""([selector, want]) => { const i = document.querySelector(selector);
      if (!i || !i.complete || !i.naturalWidth) return false;
      const c = document.createElement('canvas'); c.width = i.naturalWidth; c.height = i.naturalHeight;
      const g = c.getContext('2d'); g.drawImage(i, 0, 0);
      return [...g.getImageData(3, 3, 1, 1).data].slice(0, 3).every((v) => Math.abs(v - want) <= 8); }""",
                           arg=[FRAME, want])


def test_the_other_canvas_of_a_set_shows_the_background_while_it_is_worked_on(designer):
    page = designer
    page.click("#addCanvas > summary")
    page.click("#addCanvasMenu button:has-text('iPad (square)')")
    page.wait_for_selector("#setFoot", state="visible")
    page.click("#canvasPicks [data-canvas='iphone']")
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered 1290')")
    opened(page, left=(200, 200, 200), right=(200, 200, 200))
    frame_is(page, 200)
    slide(page, "artDarken", 20)
    slide(page, "artDarken", 50)
    frame_is(page, 100)
    page.click("#artCancel")
    frame_is(page, 200)
    page.click("#bgAdjust")
    slide(page, "artDarken", 70)
    save(page)
    frame_is(page, 60)


def test_a_canvas_with_its_own_background_is_not_rendered_for_the_first_ones_sliders(designer):
    page = designer
    page.click("#addCanvas > summary")
    page.click("#addCanvasMenu button:has-text('iPad (square)')")
    page.wait_for_selector("#setFoot", state="visible")
    page.check('input[name="bgKind"][value="color"]')
    page.click("#canvasPicks [data-canvas='iphone']")
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered 1290')")
    opened(page)
    page.wait_for_timeout(700)  # the renders of opening it
    asked = []
    page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/set-preview") else None)
    slide(page, "artDarken", 50)
    settled(page)
    page.wait_for_timeout(500)
    assert asked == []


def test_a_deleted_original_is_said_and_asked_about(designer):
    page = designer
    opened(page)
    save(page)
    page.wait_for_selector('[aria-label="Delete asset lobby-bg"]', state="attached")
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.accept()))
    page.evaluate("document.querySelector('#assetsSection').open = true")
    page.click('[aria-label="Delete asset lobby"]')
    page.wait_for_selector('[aria-label="Restore lobby"]', state="attached")
    assert "lobby-bg" in asked[0]
    page.click("#bgAdjust")
    assert "original" in page.inner_text("#bgArtNote")
    assert page.input_value("#artDarken") == "0"


def test_a_failed_save_keeps_the_sliders(designer):
    page = designer
    opened(page)
    slide(page, "artDarken", 40)
    page.route("**/api/template/backgrounds", lambda route: route.abort())
    page.click("#artSave")
    page.wait_for_function("document.querySelector('#bgStatus').textContent.startsWith('Not saved')")
    assert page.input_value("#artDarken") == "40"
    assert page.evaluate("document.activeElement.id") == "artSave"


def test_a_refused_upload_is_said_beside_the_button(designer):
    page = designer
    page.check('input[name="bgKind"][value="asset"]')
    page.set_input_files("#bgFile", {"name": "notes.png", "mimeType": "image/png", "buffer": b"words"})
    page.wait_for_function("document.querySelector('#bgStatus').textContent.startsWith('Upload failed')")
    assert page.is_hidden("#bgArt")


def test_dragging_keeps_one_render_in_flight_and_ends_on_the_last_value(designer):
    page = designer
    opened(page)
    page.wait_for_timeout(700)  # the renders of opening it
    page.evaluate("""() => { window.flying = 0; window.most = 0; const real = window.fetch;
      window.fetch = async (...a) => { const mine = String(a[0]).endsWith('/preview');
        if (mine) { window.flying += 1; window.most = Math.max(window.most, window.flying); }
        try { return await real(...a); } finally { if (mine) window.flying -= 1; } }; }""")
    slide(page, "artX", 0)
    for value in range(0, 71, 2):
        slide(page, "artDarken", value)
        page.wait_for_timeout(10)
    settled(page)
    assert page.evaluate("window.most") == 1
    assert near(pixel(page, 0.05, 0.05), (70, 70, 70))


def test_tint_and_the_words_for_it(designer):
    page = designer
    opened(page, left=(200, 200, 200), right=(200, 200, 200))
    page.fill("#artTintColorHex", "#FF0000")
    slide(page, "artTint", 50)
    settled(page)
    assert near(pixel(page, 0.05, 0.05), (228, 100, 100), 10)
    assert page.get_attribute("#artTint", "aria-valuetext") == "50%"


def test_a_small_photo_says_it_is_enlarged(designer):
    page = designer
    opened(page, width=400, height=300)
    assert "enlarged" in page.inner_text("#bgCropSay")


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_no_accessibility_faults_while_it_is_open(designer, dark):
    page = designer
    page.evaluate("(d) => document.documentElement.classList.toggle('dark', d)", dark)
    opened(page)
    page.evaluate(AXE)
    found = page.evaluate("""async () => (await axe.run('#canvasSection')).violations
      .map((v) => v.id + ': ' + v.nodes.map((n) => n.html.slice(0, 90)).join(' | '))""")
    assert found == []


def test_the_upload_button_opens_with_a_key(designer):
    page = designer
    page.check('input[name="bgKind"][value="asset"]')
    page.focus("#bgFile")
    with file_chooser(page) as chooser:
        page.keyboard.press("Enter")
    chooser.value.set_files(as_file())
    page.wait_for_selector("#bgArt")


# --- From the photo editor ---------------------------------------------------

def edited(page):
    page.goto("/")
    page.set_input_files("#fileInput", as_file("Front Desk.png"))
    page.wait_for_selector("#controlsGrid", state="visible")
    page.click("#processBtn")
    page.wait_for_selector("#useAsBackground", state="visible")


def test_an_edited_photo_becomes_the_background_of_this_tabs_design(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.fill("#tplName", "Kiosk")
    page.wait_for_function("document.querySelector('#shelfState').textContent.includes('Saved')")
    page.on("dialog", lambda d: d.accept())
    edited(page)
    page.click("#useAsBackground")
    page.wait_for_url("**/template")
    page.wait_for_function("document.querySelector('#ioStatus').textContent.includes('front-desk-bg')")
    assert page.input_value("#tplName") == "Kiosk"
    assert page.input_value("#bgAsset") == "front-desk-bg"
    page.wait_for_timeout(500)
    assert background(page) == {"asset": "front-desk-bg"}
    page.click("#ioStatus button")
    page.wait_for_timeout(500)
    assert background(page) == {"color": "#0B2545"}
    page.reload()  # once only
    page.wait_for_selector("#previewImage:not([hidden])")
    page.wait_for_timeout(500)
    assert background(page) == {"color": "#0B2545"}


def test_an_edited_photo_starts_a_new_template_when_there_is_none(page):
    edited(page)
    page.click("#useAsBackground")
    page.wait_for_url("**/template")
    page.wait_for_function("document.querySelector('#bgAsset').value === 'front-desk-bg'")
    assert page.is_hidden("#shelfDialog")
    assert "front-desk-bg is now the background" in page.inner_text("#ioStatus")


def test_a_photo_the_library_refuses_stays_on_the_photo_page(page):
    edited(page)
    page.route("**/api/template/backgrounds/photo", lambda route: route.fulfill(
        status=400, content_type="application/json", body='{"error": "Assets are limited to 8192px per side."}'))
    page.click("#useAsBackground")
    page.wait_for_function("document.querySelector('#statusMessage').textContent.includes('8192px')")
    assert page.url.endswith("/")


# ── A device check meanwhile ───────────────────────────

def load_devices(page):
    page.evaluate("document.querySelector('#valuesSection').open = true")
    page.set_input_files("#fleetFile", {"name": "devices.csv", "mimeType": "text/csv", "buffer": (
        b"device_name,asset_tag,jss_id,location.building\nFront Desk iPad,IT-1,1,North\nLab iPad,IT-2,2,South")})
    checked(page)


def check_again(page):
    page.evaluate("document.querySelector('#fleetStatus').textContent = ''")
    page.click("#fleetStaleRecheck")
    checked(page)


def checked(page):
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.includes('Pick a device')")


def thumb_corner(page):
    return page.evaluate("""async () => { const i = document.querySelector('#fleetSheet img'); await i.decode();
      const c = document.createElement('canvas'); c.width = i.naturalWidth; c.height = i.naturalHeight;
      const g = c.getContext('2d'); g.drawImage(i, 0, 0);
      return [...g.getImageData(3, 3, 1, 1).data].slice(0, 3); }""")


def test_a_device_check_sees_the_background_on_screen(designer):
    page = designer
    opened(page, left=(235, 235, 235), right=(235, 235, 235))
    load_devices(page)
    assert near(thumb_corner(page), (235, 235, 235))
    assert page.is_hidden("#fleetReady")  # white text on a light photo
    slide(page, "artDarken", 80)
    assert page.is_visible("#fleetStale")  # at once, not after the next edit
    check_again(page)
    assert near(thumb_corner(page), (47, 47, 47))
    assert page.is_hidden("#fleetStale")
    assert page.is_visible("#fleetReady")
    assert "Background changes not saved yet" in page.inner_text("#fleetReadyBut")
    page.click("#fleetProof")
    assert "Checked with background changes that were not saved yet." in page.inner_text("#proofSheet")
    page.click("#proofBack")
    # Given up, the results are of a background that is nowhere.
    page.click("#artCancel")
    assert page.is_hidden("#fleetReady")
    page.wait_for_selector("#fleetStale", state="visible")
    check_again(page)
    assert near(thumb_corner(page), (235, 235, 235))


def test_opening_the_sliders_changes_no_result(designer):
    page = designer
    opened(page, left=(40, 40, 40), right=(40, 40, 40))
    page.click("#artCancel")
    load_devices(page)
    assert page.is_visible("#fleetReady")
    page.click("#bgAdjust")
    settled(page)
    assert page.is_visible("#fleetReady") and page.is_hidden("#fleetStale")


def test_a_check_of_a_set_sees_it_on_the_canvas_being_edited(designer):
    page = designer
    page.click("#addCanvas > summary")
    page.click("#addCanvasMenu button:has-text('iPad (square)')")
    page.wait_for_selector("#setFoot", state="visible")
    opened(page, left=(235, 235, 235), right=(235, 235, 235))  # on the iPad, which is being edited
    slide(page, "artDarken", 10)
    with page.expect_request("**/api/template/preview-batch") as asked:
        load_devices(page)
    sent = asked.value.post_data_json
    assert sent["adjust_canvas"] == 1 and sent["adjust"]["settings"]["darken"] == 10
    warned = page.evaluate("document.querySelector('#fleetSheet').textContent")
    assert "iPad" in warned and "low contrast" in warned.lower()
