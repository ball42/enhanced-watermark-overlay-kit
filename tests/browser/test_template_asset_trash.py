"""Assets › Recently deleted: each deleted or replaced copy, the day it goes for
good, Restore, and Delete forever, which asks first."""

import io
from importlib import resources

import pytest
from PIL import Image

from tests.browser.test_template_asset_delete import asset_ids, open_designer, uses_logo

AXE = resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()


def png(color):
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), color).save(buf, "PNG")
    return buf.getvalue()


def served(page, asset_id):
    return page.request.get(f"/api/template/assets/{asset_id}").body()


def delete(page, asset_id):
    page.click(f'[aria-label="Delete asset {asset_id}"]')
    page.wait_for_selector(f'[aria-label="Restore {asset_id}"]', state="attached")


def test_nothing_deleted_shows_no_list(page):
    open_designer(page, uses_logo())
    assert page.is_hidden("#assetTrash")


def test_a_deleted_asset_is_listed_with_its_day_and_restores_whole(page):
    open_designer(page, uses_logo())
    before = served(page, "spare")
    delete(page, "spare")
    assert page.inner_text("#assetTrash > summary") == "Recently deleted (1)"
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    page.click("#assetsSection > summary")
    page.click("#assetTrash > summary")
    row = page.inner_text("#assetTrashList > li")
    goes = page.evaluate("new Date(Date.now() + 30 * 864e5).toLocaleDateString([], {month: 'short', day: 'numeric'})")
    assert row.startswith("spare") and "Deleted Today" in row and f"Goes for good {goes}" in row
    page.wait_for_function("document.querySelector('#assetTrashList img').naturalWidth > 0")
    page.click('[aria-label="Restore spare"]')
    page.wait_for_selector('[aria-label="Delete asset spare"]')
    assert page.inner_text("#assetStatus") == "Restored spare."
    assert served(page, "spare") == before
    assert page.is_hidden("#assetTrash")


def test_delete_forever_asks_first(page):
    open_designer(page, uses_logo())
    delete(page, "spare")
    page.click("#assetTrash > summary")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.click('[aria-label="Delete spare forever"]')
    assert asked == ["Delete spare forever? EWOK keeps the only copy, so it can't be brought back."]
    assert len(page.request.get("/api/template/trash").json()["items"]) == 1
    page.once("dialog", lambda d: d.accept())
    page.click('[aria-label="Delete spare forever"]')
    page.wait_for_function("document.querySelector('#assetStatus').textContent === 'Deleted spare forever.'")
    assert page.request.get("/api/template/trash").json()["items"] == []
    assert page.is_hidden("#assetTrash")


def test_a_replaced_copy_asks_before_it_takes_the_newer_ones_place(page):
    open_designer(page, uses_logo())
    old = served(page, "logo")
    page.once("dialog", lambda d: d.accept())
    page.set_input_files("#assetFile", files=[
        {"name": "logo.png", "mimeType": "image/png", "buffer": png((0, 0, 255))}])
    page.wait_for_selector('[aria-label="Restore logo"]', state="attached")
    new = served(page, "logo")
    page.click("#assetTrash > summary")
    assert "Replaced Today" in page.inner_text("#assetTrashList > li")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.click('[aria-label="Restore logo"]')
    assert asked == ["Put this older logo back, used by the background and layer 3? "
                     "The one in the library now moves to Recently deleted."]
    assert served(page, "logo") == new
    page.once("dialog", lambda d: d.accept())
    page.click('[aria-label="Restore logo"]')
    page.wait_for_function("document.querySelector('#assetStatus').textContent === 'Restored logo.'")
    assert served(page, "logo") == old
    assert page.inner_text("#assetTrash > summary") == "Recently deleted (1)"


def test_undo_right_after_a_delete_still_works_and_clears_the_list(page):
    open_designer(page, uses_logo())
    delete(page, "spare")
    page.click('[aria-label="Undo deleting spare"]')
    page.wait_for_selector('[aria-label="Delete asset spare"]')
    page.wait_for_selector("#assetTrash", state="hidden")
    assert asset_ids(page) == ["logo", "spare"]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_list_passes_axe(page, theme):
    page.add_init_script(f"localStorage.setItem('roster-theme', '{theme}');")
    open_designer(page, uses_logo())
    delete(page, "spare")
    page.click("#assetTrash > summary")
    page.evaluate(AXE)
    found = page.evaluate("async () => (await axe.run('#assetsSection')).violations.map((v) => "
                          "[v.id, v.nodes.map((n) => n.html)])")
    assert found == []
