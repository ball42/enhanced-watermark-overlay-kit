"""Template designer in a browser: the banner when every device fits (EWOK-87)."""

import pytest

HEAD = "device_name,asset_tag,jss_id,location.building\r\n"
FITS = HEAD + "Front Desk iPhone,HR-1,1,North\r\nLab iPad,HR-3,3,South\r\n"
LONG = HEAD + "Lab iPad,HR-3,3,South\r\n" + "W" * 48 + ",HR-2,2,South\r\n"


@pytest.fixture()
def designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    return page


def load(page, text, name="fleet.csv"):
    page.evaluate("document.querySelector('#fleetStatus').textContent = ''")
    page.set_input_files("#fleetFile", {"name": name, "mimeType": "text/csv", "buffer": text.encode()})
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.includes('Pick a device')")


def test_a_check_with_no_warnings_says_ready_and_offers_the_download(designer):
    page = designer
    load(page, FITS)
    banner = page.locator("#fleetReady")
    assert banner.is_visible()
    assert banner.locator("h4").text_content() == "✓ Ready for every device"
    assert "All 2 devices fit with no warnings" in banner.text_content()
    button = banner.get_by_role("button", name="Download for JAWA's template store")
    with page.expect_download() as download:
        button.click()
    assert download.value.suggested_filename.endswith(".brander.json")
    # The answer shows beside the button, not only at the top of the page.
    page.wait_for_function("document.querySelector('#fleetReadySaid').textContent.startsWith('Downloaded')")


def test_warnings_show_no_banner_and_an_edit_takes_it_away(designer):
    page = designer
    load(page, LONG)
    assert page.is_hidden("#fleetReady")
    load(page, FITS)
    assert page.is_visible("#fleetReady")
    page.click('[aria-label="Delete layer 1"]')
    page.wait_for_selector("#fleetStale:not([hidden])")
    assert page.is_hidden("#fleetReady")
    page.click("#undoButton")
    page.wait_for_selector("#fleetReady", state="visible")


def test_a_new_list_that_fails_does_not_borrow_the_last_result(designer):
    page = designer
    load(page, FITS)
    page.route("**/api/template/preview-batch", lambda r: r.abort())
    page.set_input_files("#fleetFile", {"name": "other.csv", "mimeType": "text/csv", "buffer": FITS.encode()})
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.startsWith('Not checked')")
    assert page.is_hidden("#fleetReady")


def test_rows_left_out_of_a_long_list_are_not_every_device(designer):
    page = designer
    page.route("**/api/template/preview-batch", lambda r: r.fulfill(json={"readable_px": 20, "results": [
        {"label": d["device_name"], "warnings": [], "thumb": "data:,"}
        for d in r.request.post_data_json["devices"]]}))
    load(page, "device_name\r\n" + "".join(f"iPad {n}\r\n" for n in range(301)))
    assert page.is_hidden("#fleetReady")


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
def test_the_banner_moves_only_when_motion_is_welcome(designer, motion):
    page = designer
    page.emulate_media(reduced_motion=motion)
    load(page, FITS)
    name = page.eval_on_selector("#fleetReady", "e => getComputedStyle(e).animationName")
    assert (name == "none") is (motion == "reduce")
