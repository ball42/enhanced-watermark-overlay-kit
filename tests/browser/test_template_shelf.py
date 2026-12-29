"""The shelf in a browser: every design saved to disk, Open as a gallery,
versions, two editors of one template, and EWOK away."""

import json
from importlib import resources

import pytest

import config
from tests.conftest import make_test_image
from utils import shelf

T0 = 1_700_000_000_000  # in the past: versions made by the page come after it
URL = "/api/template/shelf"


def body(name, color="#0B2545"):
    return {"template": {"schema_version": 1, "name": name, "canvas": {"width": 1290, "height": 2796},
                         "background": {"color": color},
                         "layers": [{"type": "text", "text": "{{device_name}}",
                                     "box": {"x": 0.1, "y": 0.5, "w": 0.8, "h": 0.05}, "size": 0.03,
                                     "color": "#FFFFFF"}]},
            "roleLabels": {}, "canvases": None, "active": 0}


def seed(tid, name, at=T0, color="#0B2545", rev="r1"):
    shelf.save(config.TEMPLATE_SHELF_FOLDER, tid, body(name, color), rev, [], at)


def on_disk():
    return {c["name"]: c for c in shelf.cards(config.TEMPLATE_SHELF_FOLDER)}


def ready(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")


def saved(page):
    page.wait_for_function("document.querySelector('#shelfState').textContent.includes('Saved')")


def open_shelf(page):
    page.click("#openShelf")
    page.wait_for_selector("#shelfDialog[open]")
    page.wait_for_function("document.querySelector('#shelfList').children.length > 0"
                           " || !document.querySelector('#shelfEmpty').hidden")


def names(page):
    return page.locator("#shelfList .tpl-card-name").all_inner_texts()


def test_an_edit_is_saved_to_disk_and_the_page_says_so(page):
    ready(page)
    assert page.inner_text("#shelfState") == ""  # an untouched new template is not a card
    page.fill("#tplName", "Front desk iPhones")
    saved(page)
    assert list(on_disk()) == ["Front desk iPhones"]
    page.fill("#tplName", "Front desk")
    page.wait_for_function("!document.querySelector('#shelfState').textContent.includes('Saved')")
    saved(page)
    assert list(on_disk()) == ["Front desk"]  # the same card


def test_open_is_a_gallery_newest_first_with_pictures_and_search(page):
    seed("a1", "Ward tablets", T0)
    seed("b2", "Library kiosks", T0 + 5, "#7C2D12")
    seed("c3", "Front desk", T0 + 9, "#14532D")
    ready(page)
    page.keyboard.press("Escape")  # a new tab with no draft opens on the shelf
    open_shelf(page)
    assert names(page) == ["Front desk", "Library kiosks", "Ward tablets"]
    assert "3 templates" in page.inner_text("#shelfCount")
    page.wait_for_function("[...document.querySelectorAll('#shelfList img')].every((i) => i.complete && i.naturalWidth > 0)")
    assert "iPhone (portrait)" in page.inner_text("#shelfList .tpl-card >> nth=0")
    page.fill("#shelfSearch", "kiosk")
    assert names(page) == ["Library kiosks"]
    page.fill("#shelfSearch", "zebra")
    assert names(page) == [] and "zebra" in page.inner_text("#shelfCount")
    page.click("#shelfClose")
    page.wait_for_function("document.activeElement.id === 'openShelf'")


def test_a_new_tab_with_nothing_in_the_browser_starts_on_the_shelf(page):
    ready(page)
    assert not page.is_visible("#shelfDialog")  # an empty shelf stays out of the way
    seed("a1", "Ward tablets")
    ready(page)
    page.wait_for_selector("#shelfDialog[open]")
    assert names(page) == ["Ward tablets"]
    page.click('[aria-label="Open Ward tablets"]')
    page.wait_for_function("document.querySelector('#tplName').value === 'Ward tablets'")
    assert not page.is_visible("#shelfDialog")
    assert "Opened Ward tablets" in page.inner_text("#ioStatus")
    saved(page)
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    assert page.input_value("#tplName") == "Ward tablets"  # this tab's design, not the shelf again
    assert not page.is_visible("#shelfDialog")


def test_the_empty_shelf_says_how_to_start(page):
    ready(page)
    open_shelf(page)
    assert "No templates on the shelf yet" in page.inner_text("#shelfEmpty")
    page.click("#shelfNew")
    assert not page.is_visible("#shelfDialog")


def test_the_card_being_edited_says_so_and_has_no_open_or_remove(page):
    ready(page)
    page.fill("#tplName", "Front desk")
    saved(page)
    open_shelf(page)
    card = page.locator("#shelfList .tpl-card")
    assert card.get_attribute("aria-current") == "true"
    assert "Editing now in this tab" in card.inner_text()
    assert card.locator("button").all_inner_texts() == ["Versions (0)"]


def test_versions_can_be_previewed_and_restored_keeping_the_present(page):
    seed("a1", "First wording")
    folder = config.TEMPLATE_SHELF_FOLDER
    old = shelf.add_version(folder, "a1", body("First wording"), "download", T0 + 1, file="first.brander.json",
                            sha256="ab" * 32)
    shelf.save(folder, "a1", body("Second wording", "#7C2D12"), "r2", ["r1"], T0 + 2)
    ready(page)
    page.click('[aria-label="Open Second wording"]')
    page.wait_for_function("document.querySelector('#tplName').value === 'Second wording'")
    open_shelf(page)
    page.click('[aria-label="Versions of Second wording"]')
    page.wait_for_selector("#versionList li >> nth=1")
    rows = page.locator("#versionList li")
    assert "Now" in rows.nth(0).inner_text() and "v1 downloaded" in rows.nth(1).inner_text()
    assert "first.brander.json" in rows.nth(1).inner_text() and "abababababab" in rows.nth(1).inner_text()
    assert rows.nth(0).locator("button").all_inner_texts() == ["Showing"]  # no Restore for the present
    rows.nth(1).get_by_role("button", name="Preview").click()
    page.wait_for_function(f"document.querySelector('#versionImage').src.includes('{old['id']}')")
    page.wait_for_function("document.querySelector('#versionImage').naturalWidth > 0")
    assert "v1 downloaded" in page.inner_text("#versionCaption")
    assert rows.nth(1).get_by_role("button", name="Showing").get_attribute("aria-pressed") == "true"
    rows.nth(1).get_by_role("button", name="Restore").click()
    page.wait_for_function("document.querySelector('#versionStatus').textContent.includes('Restored')")
    assert "Kept before a restore" in page.inner_text("#versionList")
    assert page.input_value("#tplName") == "First wording"  # this tab was editing it
    assert on_disk()["First wording"]["versions"] == 2
    kept = shelf.versions(folder, "a1")[0]
    assert kept["why"] == "before-restore" and kept["name"] == "Second wording"
    page.click("#shelfBack")
    page.wait_for_function("document.querySelector('#shelfList .tpl-card-name').textContent === 'First wording'")


def two_browsers(browser, live_url):
    made = []
    for _ in range(2):
        context = browser.new_context(base_url=live_url)
        made.append(context)
    return made


def both_on(browser, live_url):
    """Two browsers, each with the same card open."""
    seed("a1", "Shared")
    one, two = two_browsers(browser, live_url)
    tabs = []
    for context in (one, two):
        tab = context.new_page()
        ready(tab)
        tab.click('[aria-label="Open Shared"]')
        tab.wait_for_function("document.querySelector('#tplName').value === 'Shared'")
        tabs.append(tab)
    first, second = tabs
    first.fill("#tplName", "From the first")
    saved(first)
    second.fill("#tplName", "From the second")
    second.wait_for_selector("#draftConflict:not([hidden])")
    assert "Not saved" in second.inner_text("#shelfState")
    assert list(on_disk()) == ["From the first"]  # the later save wrote over nothing
    return one, two, first, second


def test_two_browsers_on_one_template_keep_mine_makes_a_second_card(browser, live_url):
    one, two, first, second = both_on(browser, live_url)
    try:
        second.click("#draftKeep")
        saved(second)
        assert sorted(on_disk()) == ["From the first", "From the second"]
        second.reload()
        second.wait_for_selector("#previewImage:not([hidden])")
        assert second.input_value("#tplName") == "From the second"
        saved(second)
        assert len(on_disk()) == 2  # and the first card was not written again from this browser
    finally:
        one.close()
        two.close()


def test_two_browsers_on_one_template_load_keeps_mine_as_a_version(browser, live_url):
    one, two, first, second = both_on(browser, live_url)
    try:
        second.click("#draftLoad")
        second.wait_for_function("document.querySelector('#tplName').value === 'From the first'")
        second.wait_for_function("document.querySelector('#ioStatus').textContent.includes('Set aside')")
        kept = shelf.versions(config.TEMPLATE_SHELF_FOLDER, "a1")
        # the newest is this browser's design; under it, the seeded card as the first browser found it
        assert [(v["why"], v["name"]) for v in kept] == [("set-aside", "From the second"), ("hour", "Shared")]
        second.fill("#tplName", "Carried on")
        saved(second)
        assert list(on_disk()) == ["Carried on"]
    finally:
        one.close()
        two.close()


def test_with_ewok_away_the_draft_stays_and_reaches_disk_when_it_is_back(page):
    ready(page)
    page.route("**/api/template/shelf/**", lambda route: route.abort())
    page.fill("#tplName", "Written offline")
    page.wait_for_function("document.querySelector('#shelfState').textContent.includes('Not saved')")
    assert "kept in this browser" in page.inner_text("#shelfState")
    assert on_disk() == {}
    drafts = page.evaluate("JSON.parse(localStorage.getItem('ewok-drafts')).map((d) => d.name)")
    assert drafts == ["Written offline"]
    page.unroute("**/api/template/shelf/**")
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    saved(page)
    assert list(on_disk()) == ["Written offline"]
    assert page.input_value("#tplName") == "Written offline"


def edits_while_away(page, count):
    """Edits that each get as far as a save, with EWOK not answering."""
    page.route("**/api/template/shelf/**", lambda route: route.abort())
    for n in range(count):
        with page.expect_event("requestfailed", lambda r: "/api/template/shelf/" in r.url):
            page.fill("#tplName", f"Away {n + 1}")
            page.clock.fast_forward(800)  # past SHELF_DELAY
    page.unroute("**/api/template/shelf/**")


def test_many_edits_with_ewok_away_are_taken_when_it_is_back(page):
    page.clock.install()
    ready(page)
    page.fill("#tplName", "Before")
    page.clock.fast_forward(800)
    saved(page)
    edits_while_away(page, 25)
    page.fill("#tplName", "Back again")
    page.clock.fast_forward(800)
    saved(page)
    assert page.is_hidden("#draftConflict")
    assert list(on_disk()) == ["Back again"]  # the same card, and no second one


def test_a_change_made_elsewhere_during_many_edits_away_is_still_caught(page):
    page.clock.install()
    ready(page)
    page.fill("#tplName", "Before")
    page.clock.fast_forward(800)
    saved(page)
    edits_while_away(page, 25)
    tid = page.evaluate("JSON.parse(sessionStorage.getItem('ewok-draft-tab')).id")
    on_it = shelf.cards(config.TEMPLATE_SHELF_FOLDER)[0]["rev"]
    shelf.save(config.TEMPLATE_SHELF_FOLDER, tid, body("From elsewhere"), "elsewhere1", [on_it], T0)
    page.fill("#tplName", "Back again")
    page.clock.fast_forward(800)
    page.wait_for_selector("#draftConflict:not([hidden])")
    assert list(on_disk()) == ["From elsewhere"]


@pytest.mark.parametrize("button,route", [("#downloadPackage", "**/api/template/package"),
                                          ("#downloadBundle", "**/api/template/export")])
def test_a_downloads_version_is_the_design_as_it_was_at_the_click(page, button, route):
    ready(page)
    page.fill("#tplName", "As clicked")
    saved(page)
    held = []
    page.route(route, lambda r: held.append(r))
    if page.is_hidden(button):
        page.click("#moreActions > summary")
    with page.expect_request(route):
        page.click(button)
    page.wait_for_timeout(100)
    page.fill("#tplName", "Changed meanwhile")
    with page.expect_response("**/versions") as kept:
        held[0].continue_()
    assert kept.value.ok
    tid = page.evaluate("JSON.parse(sessionStorage.getItem('ewok-draft-tab')).id")
    versions = [v for v in shelf.versions(config.TEMPLATE_SHELF_FOLDER, tid) if v["why"] == "download"]
    assert [v["name"] for v in versions] == ["As clicked"]
    assert versions[0]["file"].startswith("as-clicked.")
    assert list(on_disk()) == ["Changed meanwhile"]


def test_designs_already_in_the_browser_move_to_disk(page):
    ready(page)
    page.evaluate("""() => {
      const t = (name) => ({ schema_version: 1, name, canvas: { width: 1290, height: 2796 },
        background: { color: '#0B2545' }, layers: [] });
      localStorage.setItem('ewok-draft:old-1', JSON.stringify({ template: t('From last month'), roleLabels: {}, rev: 'x1' }));
      localStorage.setItem('ewok-draft:old-2', JSON.stringify({ template: t('From the summer'), roleLabels: {}, rev: null }));
      localStorage.setItem('ewok-drafts', JSON.stringify([
        { id: 'old-1', name: 'From last month', at: 1700000000000, thumb: '' },
        { id: 'old-2', name: 'From the summer', at: 1690000000000, thumb: '' }]));
      sessionStorage.clear();
    }""")
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    page.wait_for_function("Object.keys(JSON.parse(localStorage.getItem('ewok-shelf') || '{}')).length === 2")
    cards = on_disk()
    assert sorted(cards) == ["From last month", "From the summer"]
    assert cards["From last month"]["at"] == 1700000000000  # its own date, not today's


def test_a_design_changed_here_and_elsewhere_while_closed_becomes_two_cards(page):
    ready(page)
    page.fill("#tplName", "Mine, first")
    saved(page)
    tid = page.evaluate("JSON.parse(sessionStorage.getItem('ewok-draft-tab')).id")
    page.once("dialog", lambda d: d.accept())
    page.click("#moreActions > summary")
    page.click("#newTemplate")
    page.fill("#tplName", "Another design")
    saved(page)
    # Another browser saves the first card, and this browser's own draft of it moved on too.
    folder = config.TEMPLATE_SHELF_FOLDER
    shelf.save(folder, tid, body("Theirs"), "zz9", [shelf.read(folder, tid)["rev"]], T0 * 2)
    page.evaluate("""(id) => {
      const draft = JSON.parse(localStorage.getItem('ewok-draft:' + id));
      draft.template.name = 'Mine, second';
      draft.rev = 'mine2';
      localStorage.setItem('ewok-draft:' + id, JSON.stringify(draft));
    }""", tid)
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    for _ in range(50):
        if len(on_disk()) == 3:
            break
        page.wait_for_timeout(100)
    assert sorted(on_disk()) == ["Another design", "Mine, second", "Theirs"]
    assert on_disk()["Theirs"]["id"] == tid  # the shelf's copy kept its card; this browser's got a new one
    assert page.input_value("#tplName") == "Another design"


def package(name):
    return json.dumps(body(name)["template"]).encode()


def test_opening_a_file_adds_a_card_and_the_same_file_lands_on_it(page):
    ready(page)
    open_shelf(page)
    page.set_input_files("#openTemplate", files=[{"name": "kiosk.json", "mimeType": "application/json",
                                                  "buffer": package("Kiosk")}])
    page.wait_for_function("document.querySelector('#ioStatus').textContent.includes('Opened kiosk.json')")
    assert not page.is_visible("#shelfDialog")
    saved(page)
    assert list(on_disk()) == ["Kiosk"]
    page.click("#moreActions > summary")
    page.once("dialog", lambda d: d.accept())
    page.click("#newTemplate")
    page.set_input_files("#openTemplate", files=[{"name": "kiosk.json", "mimeType": "application/json",
                                                  "buffer": package("Kiosk")}])
    page.wait_for_function("document.querySelector('#ioStatus').textContent.includes('already on the shelf')")
    assert len(shelf.cards(config.TEMPLATE_SHELF_FOLDER)) == 1


def test_a_download_is_kept_as_a_numbered_version(page):
    ready(page)
    page.fill("#tplName", "Front desk")
    saved(page)
    with page.expect_download():
        page.click("#downloadPackage")
    page.wait_for_function("document.querySelector('#ioStatus').textContent.includes('sha256')")
    for _ in range(50):
        if on_disk()["Front desk"]["download"]:
            break
        page.wait_for_timeout(100)
    assert on_disk()["Front desk"]["download"]["n"] == 1
    open_shelf(page)
    assert "v1 downloaded" in page.inner_text("#shelfList .tpl-card")
    page.click('[aria-label="Versions of Front desk"]')
    page.wait_for_selector("#versionList li >> nth=1")
    assert "front-desk.brander.json" in page.inner_text("#versionList")


def test_remove_waits_30_days_with_undo_and_restore(page):
    seed("a1", "Ward tablets")
    seed("b2", "Library kiosks", T0 + 5)
    ready(page)
    page.click('[aria-label="Remove Ward tablets"]')
    page.wait_for_function("document.querySelector('#shelfStatus').textContent.includes('Removed Ward tablets')")
    assert names(page) == ["Library kiosks"] and list(on_disk()) == ["Library kiosks"]
    assert page.inner_text("#shelfRemovedCount") == "1"
    page.click('[aria-label="Undo removing Ward tablets"]')
    page.wait_for_function("document.querySelectorAll('#shelfList .tpl-card').length === 2")
    assert names(page) == ["Library kiosks", "Ward tablets"]
    page.click('[aria-label="Remove Library kiosks"]')
    page.wait_for_function("document.querySelector('#shelfRemovedCount').textContent === '1'")
    page.click("#shelfRemoved > summary")
    assert "Goes for good" in page.inner_text("#shelfRemovedList")
    page.click('[aria-label="Restore Library kiosks"]')
    page.wait_for_function("document.querySelectorAll('#shelfList .tpl-card').length === 2")
    assert sorted(on_disk()) == ["Library kiosks", "Ward tablets"]


def test_delete_forever_names_the_template_and_leaves_the_others(page):
    for n, (tid, name) in enumerate((("a1", "Ward tablets"), ("b2", "Library kiosks"))):
        seed(tid, name, T0 + n)
        shelf.remove(config.TEMPLATE_SHELF_FOLDER, tid, page.evaluate("Date.now()") - n)
    ready(page)
    open_shelf(page)
    page.click("#shelfRemoved > summary")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.click('[aria-label="Delete Ward tablets forever"]')
    assert asked == ["Delete Ward tablets and its versions forever? They can't be brought back."]
    assert len(shelf.removed(config.TEMPLATE_SHELF_FOLDER)) == 2
    page.once("dialog", lambda d: d.accept())
    page.click('[aria-label="Delete Ward tablets forever"]')
    page.wait_for_function("document.querySelector('#shelfStatus').textContent === 'Deleted Ward tablets forever.'")
    assert [r["name"] for r in shelf.removed(config.TEMPLATE_SHELF_FOLDER)] == ["Library kiosks"]
    assert page.inner_text("#shelfRemovedCount") == "1"
    assert page.evaluate("document.activeElement.matches('#shelfRemoved > summary')")
    page.once("dialog", lambda d: d.accept())
    page.click('[aria-label="Delete Library kiosks forever"]')
    page.wait_for_selector("#shelfRemoved", state="hidden")
    assert page.evaluate("document.activeElement.id") == "shelfSearch"


def upload_logo(page, color, asset_id="logo"):
    answer = page.request.post("/api/template/assets", multipart={
        "file": {"name": f"{asset_id}.png", "mimeType": "image/png",
                 "buffer": make_test_image(80, 80, color).getvalue()}, "replace": "yes"})
    assert answer.ok


def test_a_version_whose_logo_was_replaced_says_so_and_restore_asks(page):
    design = body("Front desk")
    design["template"]["layers"].append({"type": "image", "asset": "logo",
                                         "box": {"x": 0.3, "y": 0.1, "w": 0.4, "h": 0.2}})
    upload_logo(page, (200, 0, 0))
    page.request.put(f"{URL}/a1", data={"body": design, "rev": "r1", "seen": []})
    page.request.post(f"{URL}/a1/versions", data={"body": design, "why": "download"})
    changed = json.loads(json.dumps(design))
    changed["template"]["name"] = "Front desk, later"
    page.request.put(f"{URL}/a1", data={"body": changed, "rev": "r2", "seen": ["r1"]})
    upload_logo(page, (0, 0, 200))
    ready(page)
    page.wait_for_selector("#shelfDialog[open]")
    page.click('[aria-label="Versions of Front desk, later"]')
    row = page.locator("#versionList li").nth(1)
    row.wait_for()
    assert "logo was replaced since. The picture shows today's." in row.inner_text()
    assert "replaced" not in page.locator("#versionList li").nth(0).inner_text()
    row.get_by_role("button", name="Preview").click()
    assert "logo was replaced since" in page.inner_text("#versionCaption")
    page.evaluate(AXE)
    assert page.evaluate(VIOLATIONS) == []
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    row.get_by_role("button", name="Restore").click()
    page.wait_for_function("document.querySelector('#versionStatus').textContent.includes('Not restored')")
    assert len(asked) == 1 and "logo was replaced since" in asked[0] and "today's" in asked[0]
    assert list(on_disk()) == ["Front desk, later"]
    page.once("dialog", lambda d: d.accept())
    row.get_by_role("button", name="Restore").click()
    page.wait_for_function("document.querySelector('#versionStatus').textContent.startsWith('Restored')")
    assert list(on_disk()) == ["Front desk"]


AXE = resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()
VIOLATIONS = """axe.run('#shelfDialog').then((r) => r.violations.map((v) =>
  v.id + ': ' + v.nodes.map((n) => n.target.join(' ')).join(', ')))"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_shelf_and_a_version_list_pass_axe_in_light_and_dark(page, scheme):
    seed("a1", "Ward tablets")
    shelf.add_version(config.TEMPLATE_SHELF_FOLDER, "a1", body("Ward tablets"), "download", T0 + 1,
                      file="ward.brander.json", sha256="ab" * 32)
    seed("b2", "Library kiosks", T0 + 5)
    page.emulate_media(color_scheme=scheme)
    ready(page)
    page.click("#shelfClose")  # a new tab opens on the shelf
    page.fill("#tplName", "Front desk")
    saved(page)
    open_shelf(page)
    page.evaluate(AXE)
    assert page.evaluate(VIOLATIONS) == []
    page.click('[aria-label="Versions of Ward tablets"]')
    page.wait_for_selector("#versionList li >> nth=1")
    page.click("#versionList li >> nth=1 >> button >> nth=0")
    assert page.evaluate(VIOLATIONS) == []
    page.click("#shelfBack")
    page.click('[aria-label="Remove Library kiosks"]')
    page.wait_for_selector('[aria-label="Undo removing Library kiosks"]')
    page.click("#shelfRemoved > summary")
    assert page.evaluate(VIOLATIONS) == []


def test_a_shelf_that_can_not_be_read_says_so(page):
    ready(page)
    page.route("**/api/template/shelf", lambda route: route.abort())
    page.click("#openShelf")
    page.wait_for_function("document.querySelector('#shelfStatus').textContent.includes('could not be read')")
    assert page.is_visible("#shelfNew")
