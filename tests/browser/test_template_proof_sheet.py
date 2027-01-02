"""Template designer in a browser: the proof sheet of a device check, on screen, on paper and as a PDF."""

import json
import re

import pytest

from tests.browser.test_template_fleet_stale_contrast import AXE
from tests.browser.test_template_phone_targets import SMALL, TINY
from utils.proof_sheet import unprintable

CSV = ("device_name,asset_tag,jss_id,location.building\r\n"
       "North Lobby 1,A-1,1,North Hall\r\n"
       "Cedar Map 1,A-2,2,Cedar Annex\r\n"
       + "W" * 48 + ",A-3,3,North Hall\r\n"
       "North Lobby 2,A-4,4,North Hall\r\n"
       "Spare 1,A-5,5,\r\n")


@pytest.fixture()
def designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.fill("#tplName", "Kiosk wallpaper v4")
    return page


def check(page, text=CSV):
    page.set_input_files("#fleetFile", {"name": "kiosks.csv", "mimeType": "text/csv", "buffer": text.encode()})
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.startsWith('Checked ')", timeout=120000)


def cover(page):
    return re.sub(r"\s+", " ", page.inner_text("#proofCover"))


def headings(page):
    return page.locator("#proofWall h2").all_text_contents()


def names(page):
    return page.locator("#proofWall .tpl-proof-name").all_text_contents()


def test_the_sheet_shows_every_device_by_building_with_its_state_in_words(designer):
    page = designer
    check(page)
    page.click("#fleetProof")
    assert page.is_visible("#proofSheet")
    assert page.is_hidden("#templateEditor")
    assert page.evaluate("document.activeElement.id") == "proofHeading"
    assert "Kiosk wallpaper v4" in cover(page)
    assert "5 devices · ⚠ 1 needs attention" in cover(page)
    assert headings(page) == ["Cedar Annex", "North Hall", "No building"]
    # In the file's order inside a building, not warnings first.
    assert names(page) == ["Cedar Map 1", "North Lobby 1", "W" * 48, "North Lobby 2", "Spare 1"]
    states = [re.sub(r"\s+", " ", s).strip() for s in page.locator("#proofWall .tpl-proof-state").all_inner_texts()]
    assert states[0] == "✓ Fits"
    assert states[2].startswith("⚠ Text")
    assert page.evaluate("[...document.querySelectorAll('#proofWall img')].every((i) => i.complete && i.naturalWidth > 100)")

    page.click("#proofBack")
    assert page.is_visible("#templateEditor")
    assert page.is_hidden("#proofSheet")
    assert page.evaluate("document.activeElement.id") == "fleetProof"


def test_all_fit_and_escape_goes_back(designer):
    page = designer
    check(page, "device_name,asset_tag,jss_id\r\nA,1,1\r\nB,2,2\r\n")
    page.click("#fleetProof")
    assert "2 devices · ✓ all fit" in cover(page)
    assert headings(page) == ["All devices"]
    assert page.is_hidden("#proofPick")  # no buildings, nothing to pick
    page.keyboard.press("Escape")
    assert page.is_visible("#templateEditor")


def test_one_building_makes_a_sheet_for_that_site(designer):
    page = designer
    check(page)
    page.click("#fleetProof")
    page.select_option("#proofBuilding", label="Cedar Annex (1)")
    assert headings(page) == ["Cedar Annex"]
    assert "1 device · ✓ fits" in cover(page)
    page.click("#proofBack")
    # A building picked in By building is the one the sheet opens on.
    page.locator("#fleetBuildings .tpl-fleet-building", has_text="North Hall").click()
    page.click("#fleetProof")
    assert headings(page) == ["North Hall"]
    with page.expect_download() as info:
        page.click("#proofDownload")
    assert info.value.suggested_filename == "kiosk-wallpaper-v4-north-hall-proof-sheet.pdf"


def test_download_pdf_saves_a_file_of_what_is_shown(designer):
    page = designer
    check(page)
    page.click("#fleetProof")
    sent = []
    page.on("request", lambda r: sent.append(r.post_data) if r.url.endswith("proof-sheet.pdf") else None)
    with page.expect_download() as info:
        page.click("#proofDownload")
    assert info.value.suggested_filename == "kiosk-wallpaper-v4-proof-sheet.pdf"
    assert open(info.value.path(), "rb").read(5) == b"%PDF-"
    body = json.loads(sent[0])
    assert [d["name"] for g in body["groups"] for d in g["devices"]] == names(page)
    page.wait_for_function("document.querySelector('#proofStatus').textContent.startsWith('Saved ')")
    assert "5 devices on 2 pages" in page.text_content("#proofStatus")


def test_ewok_away_is_said_in_words(designer):
    page = designer
    check(page)
    page.click("#fleetProof")
    page.route("**/proof-sheet.pdf", lambda r: r.abort())
    page.click("#proofDownload")
    page.wait_for_function("document.querySelector('#proofStatus').textContent.startsWith('Not saved: could not reach EWOK')")
    assert page.is_enabled("#proofDownload")


def test_an_edit_after_the_check_is_said_on_the_sheet(designer):
    page = designer
    check(page)
    page.click('[aria-label="Delete layer 2"]')
    page.wait_for_selector("#fleetStale:not([hidden])")
    page.click("#fleetProof")
    assert "Out of date" in page.inner_text("#proofNotes")
    # The keyboard's undo must not change a design that is out of sight.
    page.keyboard.press("ControlOrMeta+z")
    page.click("#proofBack")
    page.wait_for_timeout(500)
    assert page.is_visible("#fleetStale")


def test_another_template_does_not_put_its_name_on_these_pictures(designer):
    page = designer
    page.on("dialog", lambda d: d.accept())
    check(page)
    page.fill("#tplName", "Kiosk wallpaper v5")  # a new name alone does not change the pictures
    page.click("#fleetProof")
    assert "Kiosk wallpaper v5" in cover(page)
    page.click("#proofBack")
    page.click("#moreActions summary")
    page.click("#newTemplate")
    page.fill("#tplName", "Lobby signs")
    page.click('[aria-label="Delete layer 2"]')
    page.wait_for_selector("#fleetStale:not([hidden])")
    page.click("#fleetProof")
    assert "Kiosk wallpaper v4" in cover(page)
    with page.expect_download() as info:
        page.click("#proofDownload")
    assert info.value.suggested_filename == "kiosk-wallpaper-v4-proof-sheet.pdf"


def test_a_stopped_check_says_how_many_are_missing(designer):
    page = designer
    held = []
    page.route("**/preview-batch", lambda r: held.append(r)
               if json.loads(r.request.post_data)["first"] > 1 else r.continue_())
    rows = "".join(f"Lobby {n}\r\n" for n in range(1, 26))
    page.set_input_files("#fleetFile", {"name": "k.csv", "mimeType": "text/csv", "buffer": ("device_name\r\n" + rows).encode()})
    page.wait_for_function("document.querySelector('#fleetProgressText').textContent.startsWith('Checked 10 ')")
    assert page.is_disabled("#fleetProof")  # still checking
    page.click("#fleetStop")
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.startsWith('Stopped after')")
    page.unroute_all(behavior="ignoreErrors")
    page.click("#fleetProof")
    assert "10 devices" in cover(page)
    assert "15 of 25 devices are not here" in page.inner_text("#proofNotes")


def test_printing_gives_only_the_sheet_over_whole_tiles(designer):
    page = designer
    check(page, "device_name,location.building\r\n" + "".join(f"Lobby {n},Hall {n % 3}\r\n" for n in range(60)))
    page.click("#fleetProof")
    page.emulate_media(media="print")
    assert page.is_hidden(".ewok-nav")
    assert page.is_hidden("#proofBar")
    assert page.is_visible("#proofWall")
    assert page.evaluate("getComputedStyle(document.querySelector('#proofWall ul')).gridTemplateColumns.split(' ').length") == 6
    assert page.evaluate("getComputedStyle(document.querySelector('#proofWall li')).breakInside") == "avoid"
    pdf = page.pdf(format="Letter")
    assert 3 <= len(re.findall(rb"/Type\s*/Page\b", pdf)) <= 7


def test_dark_mode_keeps_the_paper_light(designer):
    page = designer
    page.evaluate("document.documentElement.classList.add('dark')")
    check(page)
    page.click("#fleetProof")
    light = "(e) => getComputedStyle(e).backgroundColor"
    assert page.eval_on_selector("#proofPaper", light) == "rgb(255, 255, 255)"


@pytest.mark.parametrize("percent", [100, 200])
def test_the_sheet_fits_a_phone(page, percent):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    check(page)
    page.evaluate(f"document.documentElement.style.fontSize = '{percent}%'")
    page.click("#fleetProof")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.evaluate(SMALL) == []
    assert page.evaluate(TINY) == []


def test_axe_finds_nothing_wrong(designer):
    page = designer
    check(page)
    page.click("#fleetProof")
    page.evaluate(AXE)
    found = page.evaluate("axe.run(document).then((r) => r.violations.map((v) => `${v.id}: ${v.nodes[0].html}`))")
    assert found == []


@pytest.mark.alone
def test_300_devices_check_and_open_quickly(designer):
    page = designer
    check(page, "device_name,location.building\r\n" + "".join(f"Lobby {n},Hall {n % 9}\r\n" for n in range(300)))
    assert page.text_content("#fleetStatus").startswith("Checked 300 devices")
    opened = page.evaluate("""() => { const t = performance.now(); document.querySelector('#fleetProof').click();
      document.querySelector('#proofWall').getBoundingClientRect(); return performance.now() - t; }""")
    assert len(names(page)) == 300
    assert opened < 1500, f"{opened:.0f} ms to open"


def test_names_the_pdf_cannot_print_are_said_before_the_download(designer):
    page = designer
    check(page, "device_name,location.building\r\n受付 1,North Hall\r\nFront Desk 2,North Hall\r\nFront Desk 3,Annex\r\n")
    page.click("#fleetProof")
    page.wait_for_function("document.querySelector('#proofCant').textContent !== ''")
    said = re.sub(r"\s+", " ", page.inner_text("#proofCant"))
    assert said == "⚠ The PDF can't print every character in 受付 1: it shows boxes there. Print shows them all."
    assert "受付 1" in names(page)
    # On the sheet of a building whose names all print, nothing is said.
    page.select_option("#proofBuilding", label="Annex (1)")
    page.wait_for_function("document.querySelector('#proofCant').textContent === ''")
    page.emulate_media(media="print")
    assert page.is_hidden("#proofCant")


def sheet_in(browser, live_url, locale):
    """(the date line on screen, the sheet sent for the PDF) in a browser set to this language."""
    context = browser.new_context(base_url=live_url, locale=locale)
    try:
        page = context.new_page()
        page.goto("/template")
        page.wait_for_selector("#previewImage:not([hidden])")
        check(page)
        page.click("#fleetProof")
        with page.expect_request(lambda r: r.url.endswith("proof-sheet.pdf")) as sent, page.expect_download():
            page.click("#proofDownload")
        return page.inner_text("#proofFacts"), json.loads(sent.value.post_data)
    finally:
        context.close()


@pytest.mark.parametrize("locale", ["ja-JP", "zh-CN", "ar-EG"])
def test_the_pdfs_date_and_counts_are_readable_in_any_browser_language(browser, live_url, locale):
    facts, sheet = sheet_in(browser, live_url, locale)
    words = [facts, sheet["facts"], sheet["count"], sheet["summary"], *sheet["notes"],
             *(g[key] for g in sheet["groups"] for key in ("count", "summary"))]
    assert unprintable(words) == []
    assert re.search(r"checked [A-Z][a-z]+ \d{1,2}, \d{4}$", sheet["facts"]), sheet["facts"]
    assert sheet["count"] == "5 devices"


def test_british_english_keeps_its_own_date_order(browser, live_url):
    facts, _ = sheet_in(browser, live_url, "en-GB")
    assert re.search(r"checked \d{1,2} [A-Z][a-z]+ \d{4}$", facts), facts
