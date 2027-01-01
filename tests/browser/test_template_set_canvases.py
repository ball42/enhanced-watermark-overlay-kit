"""Template designer in a browser: what each canvas of a set has of its own.

A set's other canvases are checked too (their warnings show under Preview,
named by canvas, and Ready for JAWA? counts them); the iPad canvas can have
a background of its own; and a text layer can have an iPad size of its own,
which Relink takes back."""

import json
import zipfile

import pytest

WIDTHS = [1280, 390]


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
    page.wait_for_selector("#frames .tpl-frame[data-canvas='iphone'] img:not(.is-waiting)")
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered 2732×2732')")


def pick(page, canvas_id, rendered):
    page.click(f"#canvasPicks [data-canvas='{canvas_id}']")
    page.wait_for_function(
        f"document.querySelector('#previewStatus').textContent.startsWith('Rendered {rendered}')")


def squeeze_name_on_ipad(page):
    """Give the name layer a narrow iPad box of its own, so the name shrinks there only."""
    page.click("#layerList > li:nth-child(1) .layer-select")
    page.fill("#propsSection [data-box='w']", "0.06")
    page.wait_for_function("JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].layers[0]")


# ── Warnings on every canvas ──


def test_an_ipad_warning_shows_while_the_iphone_is_open(designer):
    page = designer
    add_ipad(page)
    squeeze_name_on_ipad(page)
    pick(page, "iphone", "1290×2796")
    item = page.locator("#setWarningList li:has-text('iPad (square)')").first
    item.wait_for()
    assert "Layer 1" in item.inner_text()
    # The badge and the Warnings tab count it, though the iPhone itself has none.
    page.wait_for_function("document.querySelector('#warningCount').textContent.includes('warning')"
                           " && !document.querySelector('#warningCount').textContent.includes('No warnings')")
    assert page.inner_text("#tabWarnings").startswith("Warnings (")
    # Its Edit button opens the iPad canvas with that layer selected.
    item.locator("button:has-text('Edit on iPad')").click()
    page.wait_for_function("document.querySelector('#stageCaption').textContent.includes('iPad (square)')")
    assert page.evaluate("document.querySelector('#layerList > li:nth-child(1)').classList.contains('is-selected')"
                         " || document.querySelector('#propsTitle').textContent.startsWith('Layer 1')")


def test_ready_for_jawa_counts_every_canvas(designer):
    page = designer
    add_ipad(page)
    squeeze_name_on_ipad(page)
    pick(page, "iphone", "1290×2796")
    page.locator("#setWarningList li:has-text('iPad (square)')").first.wait_for()
    page.click("#preflightToggle")
    lines = page.locator("#preflightList li").all_inner_texts()
    warning = [t for t in lines if "warning" in t]
    assert warning and "iPad" in warning[0], lines
    assert "No warnings" not in " ".join(lines)
    assert not page.inner_text("#preflightVerdict").startswith("✓")


def test_no_set_warnings_list_without_a_set(designer):
    page = designer
    assert page.locator("#setWarningList li").count() == 0


# ── A background of the iPad's own ──


def test_the_ipad_can_have_its_own_background_and_the_set_zip_keeps_it(designer, tmp_path):
    page = designer
    page.fill("#tplName", "Kiosk")
    add_ipad(page)
    assert page.inner_text("#bgLegend") == "Background on iPad (square)"
    assert page.is_checked("input[name='bgKind'][value='same']")
    page.check("input[name='bgKind'][value='color']")
    page.evaluate("""(() => { const c = document.querySelector('#bgColor');
        c.value = '#ff8800'; c.dispatchEvent(new Event('input', { bubbles: true })); })()""")
    page.wait_for_function("(JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].background"
                           " || {}).color === '#FF8800'")
    saved = draft(page)
    assert saved["template"]["background"] == {"color": "#0B2545"}  # the iPhone keeps its own

    # On the iPhone the Canvas section edits the iPhone's background, and its
    # frame of the iPad shows orange.
    pick(page, "iphone", "1290×2796")
    assert page.inner_text("#bgLegend") == "Background"
    assert not page.is_visible("input[name='bgKind'][value='same']")
    assert page.input_value("#bgColor") == "#0b2545"
    page.wait_for_function("""(() => {
        const img = document.querySelector("#frames .tpl-frame[data-canvas='ipad-square'] img");
        if (!img || !img.complete || !img.naturalWidth) return false;
        const c = document.createElement('canvas'); c.width = img.naturalWidth; c.height = img.naturalHeight;
        const g = c.getContext('2d'); g.drawImage(img, 0, 0);
        const [r, gr, b] = g.getImageData(2, 2, 1, 1).data;
        return r > 240 && gr > 120 && gr < 150 && b < 20;
    })()""")

    with page.expect_download() as got:
        page.click("#downloadPackage")
    path = tmp_path / "kiosk-set.zip"
    got.value.save_as(path)
    with zipfile.ZipFile(path) as z:
        assert json.loads(z.read("kiosk-ipad-square.json"))["background"] == {"color": "#FF8800"}
        assert json.loads(z.read("kiosk-iphone.json"))["background"] == {"color": "#0B2545"}
        assert json.loads(z.read("kiosk.set.json"))["canvases"][1]["background"] == {"color": "#FF8800"}

    # Same as iPhone takes the iPad's own background away again.
    pick(page, "ipad-square", "2732×2732")
    assert page.input_value("#bgColor") == "#ff8800"
    page.check("input[name='bgKind'][value='same']")
    page.wait_for_function("!('background' in JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1])")


# ── A text size of the iPad's own ──


def test_the_ipad_size_field_shows_and_sets_an_ipad_size_that_relink_takes_back(designer):
    page = designer
    add_ipad(page)
    page.click("#layerList > li:nth-child(1) .layer-select")
    # The iPhone's 0.028 laid out on the square iPad (the iPhone's height
    # fits it, so the fraction stays the same).
    shown = float(page.input_value("#propSize"))
    assert shown == pytest.approx(0.028)
    page.fill("#propSize", "0.04")
    page.wait_for_function("(JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].layers[0]"
                           " || {}).size === 0.04")
    saved = draft(page)
    assert saved["template"]["layers"][0]["size"] == 0.028  # the iPhone keeps its size
    row = page.locator("#layerList > li:nth-child(1)")
    row.locator(".tpl-link-chip:has-text('◆ iPad size')").wait_for()
    assert "now has its own iPad size" in page.inner_text("#previewStatus")
    # A smallest size above the iPad size is held at it, so the iPad stays valid.
    page.fill("#propMinSize", "0.05")
    page.wait_for_function("(JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].layers[0]"
                           " || {}).min_size === 0.04")
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered 2732×2732')")
    assert "1 own size" in page.inner_text("#setSummary")

    # On the iPhone the field is the iPhone's size again.
    pick(page, "iphone", "1290×2796")
    page.click("#layerList > li:nth-child(1) .layer-select")
    assert page.input_value("#propSize") == "0.028"

    pick(page, "ipad-square", "2732×2732")
    page.click("#layerList > li:nth-child(1) .layer-select")
    assert page.input_value("#propSize") == "0.04"
    row.locator("button:has-text('Relink')").click()
    row.locator(".tpl-link-chip:has-text('Linked')").wait_for()
    assert "0" not in draft(page)["canvases"][1]["layers"]
    assert float(page.input_value("#propSize")) == pytest.approx(shown)


def test_typing_an_ipad_box_says_it_is_its_own_position(designer):
    page = designer
    add_ipad(page)
    page.click("#layerList > li:nth-child(1) .layer-select")
    assert page.inner_text("#boxLegend").startswith("Box on iPad (square) (changing it unlinks it)")
    page.fill("#propsSection [data-box='w']", "0.5")
    page.wait_for_function("document.querySelector('#boxLegend').textContent"
                           ".startsWith('Box on iPad (square), its own position')")


def test_a_layer_with_only_an_ipad_size_copies_and_keeps_its_box_linked(designer):
    page = designer
    add_ipad(page)
    page.click("#layerList > li:nth-child(1) .layer-select")
    page.fill("#propSize", "0.04")
    page.wait_for_function("(JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).canvases[1].layers[0]"
                           " || {}).size === 0.04")
    # Its box still follows the iPhone: no ◆ on the stage, and the legend says so.
    assert not page.inner_text('#overlay .tpl-boxframe[data-index="0"] .tpl-boxlabel').endswith("◆")
    assert "(changing it unlinks it)" in page.inner_text("#boxLegend")
    page.click('[aria-label="Copy layer 1"]')
    page.wait_for_function("JSON.parse(localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)).template.layers.length === 3")
    assert draft(page)["canvases"][1]["layers"] == {"0": {"size": 0.04}, "1": {"size": 0.04}}


# ── The device check covers every canvas ──


def test_one_device_check_covers_every_canvas(designer, tmp_path):
    page = designer
    add_ipad(page)
    squeeze_name_on_ipad(page)
    pick(page, "iphone", "1290×2796")
    csv = tmp_path / "fleet.csv"
    csv.write_text("device_name,jss_id\r\nFront Desk iPhone,1\r\nLab,2\r\n")
    page.set_input_files("#fleetFile", str(csv))
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.includes('Checked 2 devices')")
    # Both names fit the iPhone being edited; the long one is too wide for the iPad's narrow box.
    assert page.text_content("#fleetFitCount") == "1"
    assert page.text_content("#fleetFitOf") == "of 2 devices fits every canvas with no warnings"
    assert "2 canvases" in page.text_content("#fleetStatus")
    row = page.locator("#fleetSheet > li").first
    assert row.locator(".tpl-fleet-name").text_content() == "Front Desk iPhone"
    warning = row.locator(".tpl-warnings li").first.inner_text()
    assert warning.startswith("iPad:"), warning
    assert "iPhone:" not in row.inner_text()
    # The summary names the canvas of each problem.
    kinds = page.locator("#fleetKinds .tpl-fleet-kind").first.inner_text()
    assert "on iPad" in kinds, kinds
    page.click("#preflightToggle")
    lines = page.locator(".tpl-preflight-line").all_text_contents()
    assert any("1 of 2 devices fit on every canvas" in t for t in lines), lines
    page.keyboard.press("Escape")
    # Fit the longest name works on the canvas being edited, where the names fit.
    # The proof sheet says which canvas each picture is of.
    page.click("#fleetProof")
    on = dict(zip(page.locator("#proofWall .tpl-proof-name").all_text_contents(),
                  page.locator("#proofWall .tpl-proof-on").all_text_contents()))
    assert on["Front Desk iPhone"] == "Shown on iPad"
    assert len(on) == 2
    page.click("#proofBack")

    page.click("#fleetFitButton")
    assert page.text_content("#fleetFitSay") == ("Names fit iPhone; they shrink on iPad. "
                                                 "Open iPad above and fit them there.")
    # Switching canvases leaves the results current.
    pick(page, "ipad-square", "2732×2732")
    assert page.is_hidden("#fleetStale")
    assert not page.evaluate("document.querySelector('#fleetSummary').classList.contains('is-stale')")
    page.click("#preflightToggle")
    lines = page.locator(".tpl-preflight-line").all_text_contents()
    assert not any("out of date" in t for t in lines), lines
