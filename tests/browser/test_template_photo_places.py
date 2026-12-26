"""Assets: how many pictures still say where they were taken, and one button
that asks before it cleans them (EWOK-195)."""

import time
from importlib import resources

import pytest

from tests.browser.test_template_asset_delete import open_designer, uses_logo
from tests.test_photo_details import keep_as_before, photo, says_nothing, shown, stored

AXE = resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()


def before(page):
    """A library from an older EWOK: two photos and a replaced one with a place."""
    raw = photo()
    keep_as_before(raw)
    keep_as_before(photo("PNG"), "crest.png")
    keep_as_before(raw, f"old.{time.time_ns()}.jpg", ".trash/replaced")
    open_designer(page, uses_logo())
    page.wait_for_selector("#assetPlaces")
    return raw


def test_a_clean_library_says_nothing(page):
    with page.expect_response("**/api/template/positions"):
        open_designer(page, uses_logo())
    page.wait_for_load_state("networkidle")
    assert page.is_hidden("#assetPlaces") and page.is_hidden("#assetPlacesBadge")


def test_it_counts_asks_and_cleans_only_on_yes(page):
    raw = before(page)
    assert page.inner_text("#assetPlacesTitle") == (
        "Warning: 3 pictures still say where they were taken (2 in the library, 1 in Recently deleted).")
    assert page.inner_text("#assetPlacesBadge") == "Warning: 3 with a position"
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.click("#cleanPlaces")
    assert asked == ["Remove the position from 3 pictures? The date, the phone's name and any comments go with it. "
                     "The pictures look the same. This can't be undone."]
    assert stored() == raw and page.is_visible("#assetPlaces")
    page.once("dialog", lambda d: d.accept())
    page.click("#cleanPlaces")
    page.wait_for_selector("#assetPlaces", state="hidden")
    assert page.inner_text("#assetStatus") == "Removed the position from 3 pictures."
    assert says_nothing(stored()) and shown(stored()) == shown(raw)
    page.wait_for_function("document.activeElement.matches('#assetsSection > summary')")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_warning_passes_axe(page, theme):
    page.add_init_script(f"localStorage.setItem('roster-theme', '{theme}');")
    before(page)
    page.evaluate(AXE)
    found = page.evaluate("async () => (await axe.run('#assetsSection')).violations.map((v) => "
                          "[v.id, v.nodes.map((n) => n.html)])")
    assert found == []
