"""Template designer in a browser: one design on iPhone and iPad (a set).

Twin frames: both canvases side by side in Preview, the one being edited
outlined. A box dragged on the iPad canvas gets an iPad position of its own;
Relink puts it back on the iPhone layout."""

import json
import zipfile

import pytest

from wallrender import sets as wsets

WIDTHS = [1280, 390]

# How long a wait on a render may take. Each edit here renders two large
# canvases (iPad 2732×2732 on the stage, iPhone 1290×2796 beside it), CPU
# bound on the server. Alone that is about a second; with two full suites
# and other work on the machine it passed Playwright's 30 s default. Each
# wait still ends as soon as the page shows the render, so this only sets
# how long a real failure takes to report.
RENDER_WAIT_MS = 120_000


@pytest.fixture(params=WIDTHS, ids=lambda w: f"{w}px")
def designer(page, request):
    page.set_viewport_size({"width": request.param, "height": 900})
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    return page


def draft(page):
    return page.evaluate("JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id) || 'null')")


def add_ipad(page):
    page.click("#addCanvas summary")
    page.click("#addCanvasMenu button:has-text('iPad (square)')")
    page.wait_for_selector("#frames .tpl-frame[data-canvas='iphone'] img:not(.is-waiting)", timeout=RENDER_WAIT_MS)
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered 2732×2732')",
                           timeout=RENDER_WAIT_MS)


def drag(page, index, dy):
    frame = page.locator(f'#overlay .tpl-boxframe[data-index="{index}"]')
    frame.scroll_into_view_if_needed()
    box = frame.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    for step in range(1, 6):
        page.mouse.move(x + 2 * step, y + dy * step / 5)
    page.mouse.up()


def test_adding_an_ipad_shows_both_canvases_side_by_side(designer):
    page = designer
    add_ipad(page)
    assert page.inner_text("#stageCaption") == "✎ Editing · iPad (square)"
    assert page.get_attribute("#canvasPicks [data-canvas='ipad-square']", "aria-pressed") == "true"
    iphone = page.locator("#frames .tpl-frame[data-canvas='iphone']")
    assert "iPhone (portrait): 1290×2796 wallpaper" in iphone.locator("img").get_attribute("alt")
    stage, other = page.locator("#stageFrame").bounding_box(), iphone.bounding_box()
    assert other["x"] + other["width"] <= stage["x"]  # iPhone first, then iPad, in one row
    assert abs((other["y"] + other["height"]) - (stage["y"] + stage["height"])) < 4
    assert page.evaluate("document.documentElement.scrollWidth") <= page.viewport_size["width"]
    # Every layer starts linked to the iPhone layout.
    chips = page.locator("#layerList .tpl-link-chip")
    assert chips.all_inner_texts() == ["Linked", "Linked"]
    assert "iPad (square): 0 own positions, 2 linked" in page.inner_text("#setSummary")


def test_the_name_text_is_edited_once_and_both_canvases_update(designer):
    page = designer
    add_ipad(page)
    page.click("#layerList > li:nth-child(1) .layer-select")
    page.fill("#propText", "{{device_name}} at the desk")
    page.wait_for_function(
        "document.querySelector('#previewImage').alt.includes('Front Desk iPhone at the desk')"
        " && document.querySelector(\"#frames .tpl-frame[data-canvas='iphone'] img\").alt"
        ".includes('Front Desk iPhone at the desk')", timeout=RENDER_WAIT_MS)


def test_a_qr_moved_on_the_ipad_only_gets_an_ipad_position_and_relinks(designer):
    page = designer
    add_ipad(page)
    linked = page.evaluate("JSON.parse(JSON.stringify(document.querySelector('#overlay .tpl-boxframe"
                           "[data-index=\"1\"]').style.top))")
    drag(page, 1, -60)
    row = page.locator("#layerList > li:nth-child(2)")
    row.locator(".tpl-link-chip:has-text('◆ iPad position')").wait_for()
    assert page.inner_text('#overlay .tpl-boxframe[data-index="1"] .tpl-boxlabel').endswith("◆")
    saved = draft(page)
    assert list(saved["canvases"][1]["layers"]) == ["1"]
    assert saved["template"]["layers"][1]["box"] == {"x": 0.35, "y": 0.66, "w": 0.3, "h": 0.14}  # iPhone unmoved
    page.wait_for_function("document.querySelector('#setSummary').textContent"
                           ".includes('iPad (square): 1 own position, 1 linked')")

    row.locator("button:has-text('Relink')").click()
    row.locator(".tpl-link-chip:has-text('Linked')").wait_for()
    assert draft(page)["canvases"][1]["layers"] == {}
    assert page.evaluate("document.querySelector('#overlay .tpl-boxframe[data-index=\"1\"]').style.top") == linked


def test_the_ipad_boxes_match_wallrender(designer):
    """The stage lays linked layers out in the page; the frames beside it come
    from wallrender.sets.expand. Both must put every box in the same place."""
    page = designer
    add_ipad(page)
    drag(page, 1, -60)
    page.wait_for_function("JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].layers[1]")
    saved = draft(page)
    tset = {"kind": wsets.KIND, "set_version": 1, "name": "x", "template": saved["template"],
            "canvases": [{**c, "layers": c["layers"]} for c in saved["canvases"]]}
    expected = [layer["box"] for layer in wsets.expand(tset)[1]["template"]["layers"]]
    shown = page.evaluate("""[...document.querySelectorAll('#overlay .tpl-boxframe')].map((f) => ({
        x: parseFloat(f.style.left) / 100, y: parseFloat(f.style.top) / 100,
        w: parseFloat(f.style.width) / 100, h: parseFloat(f.style.height) / 100}))""")
    for got, want in zip(shown, expected):
        assert got == pytest.approx(want, abs=1e-6)


def test_the_set_survives_a_reload(designer):
    page = designer
    add_ipad(page)
    drag(page, 1, -60)
    page.wait_for_function("JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].layers[1]")
    page.reload()
    page.wait_for_selector("#frames .tpl-frame[data-canvas='iphone'] img:not(.is-waiting)")
    assert "a set of 2 canvases" in page.inner_text("#ioStatus")
    assert page.inner_text("#stageCaption") == "✎ Editing · iPad (square)"
    page.locator("#layerList > li:nth-child(2) .tpl-link-chip:has-text('◆ iPad position')").wait_for()


def test_one_download_gives_the_set_zip_and_it_opens_again(designer, tmp_path):
    page = designer
    page.fill("#tplName", "Kiosk")
    add_ipad(page)
    drag(page, 1, -60)
    page.wait_for_function("JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].layers[1]")
    saved = draft(page)
    with page.expect_download() as got:
        page.click("#downloadPackage")
    download = got.value
    assert download.suggested_filename == "kiosk-set.zip"
    path = tmp_path / "kiosk-set.zip"
    download.save_as(path)
    with zipfile.ZipFile(path) as z:
        assert sorted(z.namelist()) == ["README.txt", "kiosk-ipad-square.json", "kiosk-iphone.json",
                                        "kiosk.set.json"]
        tset = json.loads(z.read("kiosk.set.json"))
    assert tset["canvases"][1]["layers"] == {"1": saved["canvases"][1]["layers"]["1"]}

    # Start over, then open the .zip: the set comes back, iPad position and all.
    page.on("dialog", lambda d: d.accept())
    page.click("#moreActions summary")
    page.click("#newTemplate")
    page.wait_for_function("document.querySelector('#canvasPicks').hidden")
    page.set_input_files("#openTemplate", str(path))
    page.wait_for_function("document.querySelector('#ioStatus').textContent.includes('A set of 2 canvases')")
    page.click("#canvasPicks [data-canvas='ipad-square']")
    page.locator("#layerList > li:nth-child(2) .tpl-link-chip:has-text('◆ iPad position')").wait_for()
    assert draft(page)["canvases"][1]["layers"]["1"] == saved["canvases"][1]["layers"]["1"]


def test_moving_a_layer_keeps_its_ipad_position_with_it(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    add_ipad(page)
    drag(page, 1, -60)
    page.wait_for_function("JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].layers[1]")
    own = draft(page)["canvases"][1]["layers"]["1"]
    page.click('[aria-label="Move layer 2 up"]')
    page.wait_for_function("JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].layers[0]")
    assert draft(page)["canvases"][1]["layers"] == {"0": own}
    page.click('[aria-label="Delete layer 1"]')
    page.wait_for_function("Object.keys(JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id))"
                           ".canvases[1].layers).length === 0")


def test_removing_the_ipad_is_undone(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    add_ipad(page)
    page.click("#removeCanvas")
    page.wait_for_function("document.querySelector('#canvasPicks').hidden")
    assert page.locator("#frames .tpl-frame").count() == 1
    assert not page.is_disabled("#canvasPreset")
    page.click("#undoButton")
    page.wait_for_selector("#frames .tpl-frame[data-canvas]")
    assert page.is_disabled("#canvasPreset")  # each canvas keeps its size while in a set
