"""Template designer in a browser: "Fit the longest name" sizes the name layer
so the names that shrank fit, says what changed, and can be undone."""

import json

import pytest

CSV = ("device_name,asset_tag\r\n"
       "Front Desk iPhone,HR-1\r\n"
       + "W" * 30 + ",HR-2\r\n"
       + "W" * 32 + ",HR-3\r\n"
       "Lab iPad,HR-4\r\n")
SHRANK = "#fleetStrip .tpl-fleet-mark.is-shrank"


@pytest.fixture()
def checked(page, tmp_path):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    csv = tmp_path / "fleet.csv"
    csv.write_text(CSV)
    page.set_input_files("#fleetFile", str(csv))
    page.wait_for_function("document.querySelectorAll('#fleetSheet .tpl-fleet-pick').length === 4"
                           " && document.querySelector('#fleetRecheck').disabled === false")
    return page


def wait_checked(page):
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.includes('Checked 4 devices')"
                           " && document.querySelector('#fleetRecheck').disabled === false")


def test_fit_the_longest_name_leaves_no_device_shrinking(checked):
    page = checked
    assert page.locator(SHRANK).count() == 2
    assert page.is_visible("#fleetFitButton")
    page.click("#fleetFitButton")
    page.wait_for_function("document.querySelector('#fleetFitSay').textContent.includes('Fitted')")
    say = page.text_content("#fleetFitSay")
    assert "Layer 1 size 0.028 → 0.0" in say
    new = float(say.split("→ ")[1][:5])
    assert new < 0.028
    page.wait_for_function("!document.querySelector('#fleetFitSay').textContent.includes('Checking again')")
    wait_checked(page)
    assert page.locator(SHRANK).count() == 0
    assert "Every name fits." in page.text_content("#fleetNamesSay")
    assert page.is_hidden("#fleetFitButton")  # nothing left to fit; the note and Undo stay
    assert page.input_value("#propSize") == str(new)

    page.click("#fleetFitSay button:has-text('Undo')")
    page.wait_for_function("document.querySelector('#fleetFitSay').textContent.startsWith('Undone')")
    assert page.input_value("#propSize") == "0.028"
    page.wait_for_function(f"document.querySelectorAll('{SHRANK}').length === 2")


def test_names_too_long_to_read_say_so_and_change_nothing(page, tmp_path):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    csv = tmp_path / "fleet.csv"
    csv.write_text("device_name\r\nLab iPad\r\n" + "W" * 60 + "\r\n")
    page.set_input_files("#fleetFile", str(csv))
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.includes('Checked 2 devices')")
    page.click("#fleetFitButton")
    page.wait_for_function("document.querySelector('#fleetFitSay').textContent.includes('readable')")
    assert "Make the box wider" in page.text_content("#fleetFitSay")
    assert page.input_value("#propSize") == "0.028"


# ── Names with no warning that only print smaller than the set size (EWOK-217) ──

LONG_NAME = "Library Cart Twelve Spare iPad Number 04"  # 40 characters, made up


def load(page, names):
    csv = "device_name\r\n" + "".join(f"{n}\r\n" for n in names)
    page.set_input_files("#fleetFile", {"name": "fleet.csv", "mimeType": "text/csv", "buffer": csv.encode()})
    page.wait_for_function("(n) => document.querySelectorAll('#fleetSheet .tpl-fleet-pick').length === n"
                           " && document.querySelector('#fleetRecheck').disabled === false", arg=len(names))


@pytest.fixture()
def designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    return page


def test_names_that_only_print_smaller_are_fitted_to_the_set_size(designer):
    page = designer
    load(page, ["Lab iPad", LONG_NAME])
    assert page.locator(SHRANK).count() == 0  # no warnings at all
    assert "smaller than the set size" in page.text_content("#fleetNamesSay")
    page.click("#fleetFitButton")
    page.wait_for_function("document.querySelector('#fleetFitSay').textContent.includes('Fitted')"
                           " && !document.querySelector('#fleetFitSay').textContent.includes('Checking again')")
    assert page.text_content("#fleetNamesSay") == "Every name fits. The longest is 40 characters."
    assert page.is_hidden("#fleetFitButton")
    assert float(page.input_value("#propSize")) < 0.028
    page.click("#fleetFitSay button:has-text('Undo')")
    page.wait_for_function("document.querySelector('#fleetNamesSay').textContent.includes('smaller than the set size')")
    assert page.input_value("#propSize") == "0.028"
    assert page.is_visible("#fleetFitButton")


def test_names_at_the_set_size_are_offered_no_fit(designer):
    load(designer, ["Lab iPad", "Front Desk iPhone"])
    assert designer.is_hidden("#fleetFitButton")


def test_names_smaller_on_another_canvas_only_say_which_to_open(designer):
    page = designer
    page.click("#addCanvas summary")
    page.click("#addCanvasMenu button:has-text('iPad (square)')")
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered 2732×2732')")
    page.click("#layerList > li:nth-child(1) .layer-select")
    page.fill("#propsSection [data-box='w']", "0.2")
    page.keyboard.press("Tab")
    page.click("#canvasPicks [data-canvas='iphone']")
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered 1290')")
    load(page, ["Lab iPad", "Front Desk iPhone"])
    assert "on iPad" in page.text_content("#fleetNamesSay")
    page.click("#fleetFitButton")
    say = page.text_content("#fleetFitSay")
    assert "Open iPad above and fit them there" in say
    page.click("#canvasPicks [data-canvas='ipad-square']")
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered 2732×2732')")
    page.click("#fleetFitButton")
    page.wait_for_function("document.querySelector('#fleetFitSay').textContent.includes('Fitted')"
                           " && !document.querySelector('#fleetFitSay').textContent.includes('Checking again')")
    assert "smaller" not in page.text_content("#fleetNamesSay")


def test_the_tightest_names_are_fitted_not_the_ones_with_most_characters(designer):
    page = designer
    wide = "W" * 20  # fewer characters than the rest, but printed smallest

    def answer(route):
        devices = route.request.post_data_json["devices"]
        route.fulfill(content_type="application/json", body=json.dumps({"readable_px": 34, "results": [
            {"label": d["device_name"], "thumb": "", "warnings": [], "kinds": [], "smallest_text": None,
             "smaller_text": [{"layer": 0, "px": 50 if d["device_name"] == wide else 70, "set_px": 78}]}
            for d in devices]}))

    page.context.route("**/api/template/preview-batch", answer)
    load(page, ["i" * 60] * 210 + [wide])
    with page.expect_request("**/api/template/fit-names") as asked:
        page.click("#fleetFitButton")
    sent = [d["device_name"] for d in asked.value.post_data_json["devices"]]
    assert wide in sent and len(sent) <= 200
