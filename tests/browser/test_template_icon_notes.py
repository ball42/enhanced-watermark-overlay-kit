"""Template designer in a browser: on the home screen, a layer that app icons
may cover is said on the Devices tab, and stays out of every count of warnings."""

from tests.browser.test_template_fleet_stale_contrast import AXE
from tests.browser.test_template_warnings import QR_LOW, open_with_draft


def verdict(page):
    return page.text_content("#preflightVerdict"), page.text_content("#downloadPackageText")


def test_the_devices_tab_says_icons_may_cover_a_layer(page):
    open_with_draft(page, QR_LOW)
    page.click("#tabDevices")
    page.wait_for_function("document.querySelector('#deviceWarnings').textContent.includes('Fits every')")
    assert page.locator("#iconNotes li").count() == 0
    before = verdict(page), page.text_content("#warningCount")

    page.select_option("#guideScreen", "home")
    page.wait_for_selector("#iconNotes li")
    notes = page.locator("#iconNotes li").all_text_contents()
    assert notes[0] == "Layer 1 (Text: {{device_name}}): may sit under app icons on every selected device"
    sign = page.eval_on_selector("#iconNotes li", "(e) => getComputedStyle(e, '::before').content")
    assert "Note:" in sign and "Warning" not in sign
    # A note is no warning: no count, and Ready for JAWA? as it was.
    assert page.text_content("#tabDevices") == "Devices and safe areas"
    assert (verdict(page), page.text_content("#warningCount")) == before

    page.evaluate(AXE)
    bad = page.evaluate("async () => (await axe.run('#panelDevices')).violations.map((v) => v.id)")
    assert bad == []

    page.locator("#iconNotes .tpl-warn-layer").first.click()
    assert page.evaluate("document.activeElement.dataset.index") == "0"

    page.click("#tabDevices")
    page.select_option("#guideScreen", "lock")
    page.wait_for_function("!document.querySelector('#iconNotes li')")
