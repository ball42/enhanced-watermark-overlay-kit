"""One list of templates (EWOK-184): Open shows the shelf on disk and what only
this browser holds. Remove acts on both at once, and nothing an older browser
kept (drafts, removed drafts, drafts pushed out by ten newer) is lost."""

import json
from importlib import resources

import pytest

import config
from utils import shelf

AXE = resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()
DAY = 24 * 3600 * 1000
LIST = "JSON.parse(localStorage.getItem('ewok-drafts') || '[]')"
REMOVED = "JSON.parse(localStorage.getItem('ewok-drafts-removed') || '[]')"
PIXEL = ("data:image/gif;base64,R0lGODlhAQABAIAAAAUEBAAAACwAAAAAAQABAAACAkQBADs=")


def design(name, layers=1, **more):
    text = {"type": "text", "text": name, "box": {"x": 0.1, "y": 0.6, "w": 0.8, "h": 0.05},
            "size": 0.028, "color": "#FFFFFF"}
    return {"schema_version": 1, "name": name, "canvas": {"width": 1290, "height": 2796},
            "background": {"color": "#112233"}, "layers": [dict(text) for _ in range(layers)], **more}


def seed(page, names, removed=(), ages=None):
    """Drafts edited an hour apart, the first one newest, plus removed ones:
    (name, days ago or None for no date)."""
    script = [f"const now = Date.now(); const list = []; const gone = []; const px = {json.dumps(PIXEL)};"]
    for n, name in enumerate(names):
        body = json.dumps({"template": design(name, n + 1), "roleLabels": {}, "rev": f"r{n}"})
        script.append(f"localStorage.setItem('ewok-draft:d{n}', {json.dumps(body)});"
                      f"list.push({{id: 'd{n}', name: {json.dumps(name)}, at: now - {n + 1} * 3600000, thumb: px}});")
    for n, (name, days) in enumerate(removed):
        body = json.dumps({"template": design(name), "roleLabels": {}})
        at = "undefined" if days is None else f"now - {days} * {DAY}"
        script.append(f"localStorage.setItem('ewok-draft:g{n}', {json.dumps(body)});"
                      f"gone.push({{id: 'g{n}', name: {json.dumps(name)}, at: now - 90 * {DAY}, thumb: px, removedAt: {at}}});")
    script.append("localStorage.setItem('ewok-drafts', JSON.stringify(list));"
                  "if (gone.length) localStorage.setItem('ewok-drafts-removed', JSON.stringify(gone));"
                  "localStorage.setItem('seeded', '1');")
    page.add_init_script("if (!localStorage.getItem('seeded')) { " + "".join(script) + " }")


def open_designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")


def open_shelf(page):
    page.click("#openShelf")
    page.wait_for_selector("#shelfDialog[open]")
    page.wait_for_function("document.querySelector('#shelfList').children.length > 0"
                           " || !document.querySelector('#shelfEmpty').hidden")


def removed_open(page):
    page.wait_for_selector("#shelfRemoved:not([hidden])")
    page.click("#shelfRemoved > summary")


def names(page):
    return page.locator("#shelfList .tpl-card-name").all_inner_texts()


def removed_names(page):
    return page.locator("#shelfRemovedList .tpl-download-file").all_text_contents()


def card(page, name):
    return page.locator("#shelfList .tpl-card").filter(has=page.get_by_text(name, exact=True))


def kept(page, draft_id):
    return page.evaluate(f"localStorage.getItem('ewok-draft:{draft_id}')")


def on_disk():
    return sorted(c["name"] for c in shelf.cards(config.TEMPLATE_SHELF_FOLDER))


def in_disk_trash():
    return [r["name"] for r in shelf.removed(config.TEMPLATE_SHELF_FOLDER)]


def wait_disk(page, wanted):
    for _ in range(100):
        if on_disk() == sorted(wanted):
            return
        page.wait_for_timeout(100)
    assert on_disk() == sorted(wanted)


def shelf_off(page):
    page.context.route("**/api/template/shelf**", lambda route: route.abort())
    page.context.route("**/api/template/shelf/**", lambda route: route.abort())


def shelf_on(page):
    page.context.unroute("**/api/template/shelf**")
    page.context.unroute("**/api/template/shelf/**")


def refuse(page, draft_id):
    """The shelf will not take this design, as for one over 2 MB."""
    page.context.route(f"**/api/template/shelf/{draft_id}", lambda route: route.fulfill(
        status=400, content_type="application/json", body='{"error": "That design is larger than 2 MB."}')
        if route.request.method == "PUT" else route.fallback())


def settled(page):
    page.wait_for_function("!document.querySelector('.tpl-preview').classList.contains('is-stale')")
    page.wait_for_timeout(100)


def said(page, text):
    page.wait_for_function("(t) => document.querySelector('#shelfStatus').textContent.includes(t)", arg=text)


FULL = """() => {
  const size = () => Object.keys(localStorage).reduce((n, k) => n + localStorage[k].length, 0);
  const set = Storage.prototype.setItem;
  const limit = size() - 100;
  Storage.prototype.setItem = function (k, v) {
    if (this === localStorage && size() - (this.getItem(k) || '').length + v.length > limit) {
      throw new DOMException('full', 'QuotaExceededError');
    }
    set.call(this, k, v);
  }; }"""


# ── One list ───────────────────────────────────────────

def test_there_is_no_second_list(page):
    open_designer(page)
    assert page.locator("#showRecent, #recentDialog").count() == 0
    assert "Recent" not in page.text_content("#moreActions")


def test_remove_takes_the_design_off_disk_and_out_of_this_browser(page):
    seed(page, ["Lobby", "Library", "Science"])
    open_designer(page)
    wait_disk(page, ["Lobby", "Library", "Science"])
    open_shelf(page)
    assert names(page) == ["Lobby", "Library", "Science"]  # each once
    page.click('[aria-label="Remove Library"]')
    said(page, "Removed Library")
    assert names(page) == ["Lobby", "Science"]
    assert on_disk() == ["Lobby", "Science"] and in_disk_trash() == ["Library"]
    assert [d["id"] for d in page.evaluate(LIST)] == ["d0", "d2"] and kept(page, "d1") is None
    assert page.evaluate(REMOVED) == []  # one trash, not two
    assert page.inner_text("#shelfRemovedCount") == "1"
    page.click('[aria-label="Undo removing Library"]')
    said(page, "Restored Library")
    assert names(page) == ["Lobby", "Library", "Science"] and on_disk() == ["Library", "Lobby", "Science"]
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    settled(page)
    assert on_disk() == ["Library", "Lobby", "Science"]


def test_remove_sends_the_last_edit_to_disk_first(page):
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    wait_disk(page, ["Lobby", "Library"])
    open_shelf(page)
    # Another tab edits it while this list is open.
    page.evaluate("""() => { const d = JSON.parse(localStorage.getItem('ewok-draft:d1'));
      d.template.name = 'Library, later'; d.rev = 'later'; localStorage.setItem('ewok-draft:d1', JSON.stringify(d)); }""")
    page.click('[aria-label="Remove Library"]')
    said(page, "Removed Library")
    assert in_disk_trash() == ["Library, later"]


def test_a_design_removed_in_another_browser_leaves_this_one_too(page):
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    wait_disk(page, ["Lobby", "Library"])
    shelf.remove(config.TEMPLATE_SHELF_FOLDER, "d1", 1_900_000_000_000)
    open_shelf(page)
    assert names(page) == ["Lobby"] and removed_names(page) == ["Library"]
    assert [d["id"] for d in page.evaluate(LIST)] == ["d0"]


def test_a_design_missing_from_the_shelf_is_still_listed_and_opening_it_puts_it_there(page):
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    wait_disk(page, ["Lobby", "Library"])
    page.wait_for_timeout(200)
    shelf.shutil.rmtree(config.TEMPLATE_SHELF_FOLDER + "/d1")  # the folder was lost
    open_shelf(page)
    assert names(page) == ["Lobby", "Library"]
    assert "Only in this browser" in card(page, "Library").inner_text()
    assert "1 is only in this browser" in page.inner_text("#shelfCount")
    page.click('[aria-label="Open Library"]')
    assert page.input_value("#tplName") == "Library"
    wait_disk(page, ["Lobby", "Library"])


# ── An older browser ───────────────────────────────────

def push_out(page, *indexes):
    """These removed designs were not removed by hand: ten newer took their place."""
    page.add_init_script("""if (!localStorage.getItem('pushed')) { localStorage.setItem('pushed', '1');
      const gone = JSON.parse(localStorage.getItem('ewok-drafts-removed'));
      %s.forEach((i) => { gone[i].full = true; });
      localStorage.setItem('ewok-drafts-removed', JSON.stringify(gone)); }""" % json.dumps(indexes))


def test_an_old_browser_with_the_shelf_off_loses_nothing(page):
    seed(page, ["Lobby", "Library"], removed=[("Pushed out", 3), ("By hand", 4), ("Pushed long ago", 45)])
    push_out(page, 0, 2)
    shelf_off(page)
    open_designer(page)
    open_shelf(page)
    said(page, "could not be read")
    assert names(page)[:2] == ["Lobby", "Library"] and sorted(names(page)[2:]) == ["Pushed long ago", "Pushed out"]
    assert "Kept in this browser" in card(page, "Library").inner_text()
    assert page.locator('#shelfList [aria-label^="Remove"]').count() == 0  # nothing to remove it from yet
    assert removed_names(page) == ["By hand"]
    page.click('[aria-label="Open Pushed out"]')
    assert page.input_value("#tplName") == "Pushed out"
    page.fill("#tplName", "Pushed out, edited")
    open_shelf(page)
    said(page, "could not be read")
    removed_open(page)
    page.click('[aria-label="Restore By hand"]')
    said(page, "Restored By hand")
    assert "By hand" in names(page)
    assert on_disk() == []
    # EWOK is back: everything reaches disk, once.
    shelf_on(page)
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    everything = ["Pushed out, edited", "Lobby", "Library", "Pushed long ago", "By hand"]
    wait_disk(page, everything)
    open_shelf(page)
    assert sorted(names(page)) == sorted(everything)
    assert "Only in this browser" not in page.inner_text("#shelfList")
    assert page.is_hidden("#shelfRemoved")


def test_a_design_removed_by_hand_before_stays_removed_and_can_come_back(page):
    seed(page, ["Lobby"], removed=[("Old", 3)])
    open_designer(page)
    wait_disk(page, ["Lobby"])
    open_shelf(page)
    assert names(page) == ["Lobby"] and removed_names(page) == ["Old"]
    removed_open(page)
    assert "Goes for good" in page.inner_text("#shelfRemovedList")
    page.click('[aria-label="Restore Old"]')
    said(page, "Restored Old")
    assert names(page) == ["Lobby", "Old"] and on_disk() == ["Lobby", "Old"]
    assert page.evaluate(REMOVED) == [] and page.is_hidden("#shelfRemoved")
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Open Old"


def test_a_design_removed_from_the_old_list_but_still_on_the_shelf_is_shown_once(page):
    """What EWOK-184 left behind: removed under Recent templates, still a card."""
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    wait_disk(page, ["Lobby", "Library"])
    page.evaluate("""() => { const [a, b] = JSON.parse(localStorage.getItem('ewok-drafts'));
      localStorage.setItem('ewok-drafts-removed', JSON.stringify([{ ...b, removedAt: Date.now() }]));
      localStorage.setItem('ewok-drafts', JSON.stringify([a])); }""")
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    open_shelf(page)
    assert names(page) == ["Lobby", "Library"] and page.is_hidden("#shelfRemoved")


def test_opening_a_card_keeps_a_different_design_this_browser_removed(page):
    seed(page, ["Lobby"], removed=[("Mine, removed", 3)])
    shelf.save(config.TEMPLATE_SHELF_FOLDER, "g0", {"template": design("On disk")}, "r1", [], 1_700_000_000_000)
    open_designer(page)
    wait_disk(page, ["Lobby", "On disk"])
    open_shelf(page)
    page.click('[aria-label="Open On disk"]')
    page.wait_for_function("document.querySelector('#tplName').value === 'On disk'")
    settled(page)
    assert on_disk() == ["Lobby", "On disk"]  # what was removed did not go to disk
    open_shelf(page)
    assert removed_names(page) == ["Mine, removed"]


# ── What the shelf will not take ───────────────────────

def test_a_design_the_shelf_refuses_is_listed_removed_and_restored_here(page):
    refuse(page, "d1")
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    wait_disk(page, ["Lobby"])
    open_shelf(page)
    assert names(page) == ["Lobby", "Library"]
    assert "Only in this browser: the shelf did not take it" in card(page, "Library").inner_text()
    assert card(page, "Library").locator(".tpl-card-thumb img").count() == 1
    body = kept(page, "d1")
    page.click('[aria-label="Remove Library"]')
    said(page, "Removed Library")
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Undo removing Library"
    assert names(page) == ["Lobby"] and removed_names(page) == ["Library"]
    page.keyboard.press("Enter")
    said(page, "Restored Library")
    assert names(page) == ["Lobby", "Library"] and kept(page, "d1") == body


def test_opening_the_shelfs_copy_keeps_newer_edits_it_refused(page):
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    wait_disk(page, ["Lobby", "Library"])
    refuse(page, "*")
    page.evaluate("""() => { const d = JSON.parse(localStorage.getItem('ewok-draft:d1'));
      d.template.name = 'Library, too big'; d.rev = 'big'; localStorage.setItem('ewok-draft:d1', JSON.stringify(d));
      const list = JSON.parse(localStorage.getItem('ewok-drafts')); list[1].name = 'Library, too big';
      localStorage.setItem('ewok-drafts', JSON.stringify(list)); }""")
    open_shelf(page)
    assert sorted(names(page)) == ["Library", "Library, too big", "Lobby"]
    page.click('[aria-label="Open Library"]')
    page.wait_for_function("document.querySelector('#tplName').value === 'Library'")
    open_shelf(page)
    assert sorted(names(page)) == ["Library", "Library, too big", "Lobby"]


# ── Open ───────────────────────────────────────────────

def test_open_restores_the_design_with_its_role_labels_and_keeps_the_other(page):
    body = {"template": design("Wards", 2, roles={"variants": {"ward-3": {}}, "empty": {}, "default": {}}),
            "roleLabels": {"ward-3": "Ward 3 (Köln)"}, "rev": "x"}
    seed(page, ["Lobby", "Wards"])
    page.add_init_script(f"if (!sessionStorage.getItem('w')) {{ sessionStorage.setItem('w', '1');"
                         f"localStorage.setItem('ewok-draft:d1', {json.dumps(json.dumps(body))}); }}")
    open_designer(page)
    before = page.evaluate(LIST)
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.fill("#tplName", "Lobby 2")
    open_shelf(page)
    page.click('[aria-label="Open Wards"]')
    page.wait_for_selector("#shelfDialog", state="hidden")
    assert asked == []  # nothing is lost, so nothing is asked
    assert page.input_value("#tplName") == "Wards"
    assert page.locator("#layerList > li").count() == 2
    assert "Ward 3 (Köln)" in page.inner_text("#rolesSection")
    assert page.inner_text("#ioStatus") == "Opened Wards. Lobby 2 is kept under Open."
    page.wait_for_function("document.activeElement.id === 'tplName'")
    settled(page)
    after = page.evaluate(LIST)
    assert [d["name"] for d in after] == ["Lobby 2", "Wards"]
    assert after[1]["at"] == before[1]["at"]  # opened, not edited
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    assert page.input_value("#tplName") == "Wards"  # this tab's design now


def test_a_reload_is_not_an_edit(page):
    seed(page, ["Lobby", "Wards"])
    open_designer(page)
    before = page.evaluate(LIST)
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    settled(page)
    assert [(d["id"], d["at"]) for d in page.evaluate(LIST)] == [(d["id"], d["at"]) for d in before]


def test_the_thumbnail_is_of_the_design_it_sits_beside(page):
    seed(page, ["Lobby", "Wards"])
    open_designer(page)
    page.fill("#bgColorHex", "#FFFFFF")
    page.press("#bgColorHex", "Enter")
    settled(page)
    open_shelf(page)
    page.click('[aria-label="Open Wards"]')
    page.wait_for_selector("#shelfDialog", state="hidden")
    settled(page)
    mean = """async (i) => {
      const img = new Image(); img.src = JSON.parse(localStorage.getItem('ewok-drafts'))[i].thumb; await img.decode();
      const c = document.createElement('canvas'); c.width = c.height = 1;
      const g = c.getContext('2d'); g.drawImage(img, 0, 0, 4, 4, 0, 0, 1, 1);
      return [...g.getImageData(0, 0, 1, 1).data].slice(0, 3); }"""
    assert min(page.evaluate(mean, 0)) > 240  # Lobby: white, its last edit included
    assert max(page.evaluate(mean, 1)) < 80  # Wards: its own dark blue


def test_open_while_another_tabs_change_waits_keeps_both_versions(page):
    seed(page, ["Shared", "Wards"])
    open_designer(page)
    other = page.context.new_page()
    open_designer(other)
    other.fill("#tplName", "Theirs")
    page.wait_for_selector("#draftConflict:not([hidden])")
    page.fill("#tplName", "Mine")
    open_shelf(page)
    page.click('[aria-label="Open Wards"]')
    page.wait_for_selector("#shelfDialog", state="hidden")
    assert page.input_value("#tplName") == "Wards"
    assert sorted(d["name"] for d in page.evaluate(LIST)) == ["Mine", "Theirs", "Wards"]


# ── Two tabs of one browser ────────────────────────────

def remove_in_another_tab(page):
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    wait_disk(page, ["Lobby", "Library"])
    other = page.context.new_page()
    open_designer(other)
    open_shelf(other)
    other.click('[aria-label="Open Library"]')
    other.wait_for_function("document.querySelector('#tplName').value === 'Library'")
    open_shelf(other)
    other.click('[aria-label="Remove Lobby"]')
    said(other, "Removed Lobby")
    return other


def test_a_removed_design_is_not_the_one_a_new_tab_opens(page):
    remove_in_another_tab(page)
    third = page.context.new_page()
    open_designer(third)
    assert third.input_value("#tplName") == "Library"


def test_a_tab_whose_design_is_removed_elsewhere_says_so_and_an_edit_keeps_it(page):
    remove_in_another_tab(page)
    page.wait_for_function("document.querySelector('#ioStatus').textContent.includes('removed in another tab')")
    page.fill("#tplName", "Lobby 2")
    assert [d["name"] for d in page.evaluate(LIST)] == ["Lobby 2", "Library"]
    wait_disk(page, ["Library", "Lobby 2"])
    assert in_disk_trash() == ["Lobby"]


def test_a_reload_after_a_removal_elsewhere_does_not_bring_it_back(page):
    remove_in_another_tab(page)
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    assert page.input_value("#tplName") == "Library"
    settled(page)
    assert on_disk() == ["Library"]


# ── Removed in this browser: 30 days ───────────────────

def test_delete_forever_asks_first(page):
    seed(page, ["Lobby"], removed=[("Old", 3)])
    open_designer(page)
    open_shelf(page)
    removed_open(page)
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.click('[aria-label="Delete Old forever"]')
    assert asked == ["Delete Old forever? It can't be brought back."]
    assert kept(page, "g0") is not None
    page.once("dialog", lambda d: d.accept())
    page.click('[aria-label="Delete Old forever"]')
    said(page, "Deleted Old forever.")
    assert page.evaluate(REMOVED) == [] and kept(page, "g0") is None


def test_delete_forever_leaves_a_design_another_tab_restored_meanwhile(page):
    seed(page, ["Lobby"], removed=[("Old", 3)])
    open_designer(page)
    open_shelf(page)
    removed_open(page)
    # While this tab asks, another tab restores it.
    page.evaluate("""() => { window.confirm = () => {
      const [{ removedAt, ...d }] = JSON.parse(localStorage.getItem('ewok-drafts-removed'));
      localStorage.removeItem('ewok-drafts-removed');
      localStorage.setItem('ewok-drafts', JSON.stringify([...JSON.parse(localStorage.getItem('ewok-drafts')), d]));
      return true; }; }""")
    page.click('[aria-label="Delete Old forever"]')
    said(page, "Not deleted: Old was restored in another tab.")
    assert kept(page, "g0") is not None and names(page) == ["Lobby", "Old"]


def test_a_removed_design_goes_after_30_days_and_one_with_no_date_stays(page):
    seed(page, ["Lobby"], removed=[("Day 29", 29), ("Day 31", 31), ("No date", None), ("Ahead", -400)])
    open_designer(page)
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Day 29", "No date", "Ahead"]
    assert kept(page, "g1") is None
    assert all(kept(page, g) for g in ("g0", "g2", "g3"))
    open_shelf(page)
    removed_open(page)
    assert "Kept until you delete it" in page.inner_text("#shelfRemovedList")


def test_a_clock_that_jumped_ahead_removes_nothing(page):
    seed(page, ["Lobby"], removed=[("Old", 3)])
    open_designer(page)
    page.evaluate("{ const real = Date.now; Date.now = () => real() + 400 * 864e5; }")
    open_shelf(page)
    assert kept(page, "g0") is not None
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Old"]


# ── Ten drafts, and a full browser ─────────────────────

def start_new(page, name):
    page.once("dialog", lambda d: d.accept())
    page.click("#moreActions > summary")
    page.click("#newTemplate")
    page.fill("#tplName", name)


def test_the_eleventh_leaves_the_browser_only_once_it_is_on_the_shelf(page):
    old = [f"Old {n}" for n in range(10)]
    seed(page, old)
    shelf_off(page)
    open_designer(page)
    start_new(page, "Fresh")
    assert len(page.evaluate(LIST)) == 11 and page.evaluate(REMOVED) == []  # the only copies: all stay
    shelf_on(page)
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    wait_disk(page, [*old, "Fresh"])
    page.wait_for_timeout(200)
    page.fill("#tplName", "Fresh 2")
    drafts = page.evaluate(LIST)
    assert len(drafts) == 10 and "Old 9" not in [d["name"] for d in drafts]
    assert kept(page, "d9") is None
    wait_disk(page, [*old, "Fresh 2"])
    open_shelf(page)
    assert len(names(page)) == 11
    page.click('[aria-label="Open Old 9"]')
    page.wait_for_function("document.querySelector('#tplName').value === 'Old 9'")
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    assert page.input_value("#tplName") == "Old 9"  # the oldest of all, and still this tab's


def test_full_storage_lets_go_of_what_the_shelf_has_first(page):
    seed(page, ["Lobby", "Library"], removed=[("Older", 9)])
    open_designer(page)
    wait_disk(page, ["Lobby", "Library"])
    settled(page)
    page.evaluate(FULL)
    page.fill("#tplName", "Lobby 2")
    assert [d["name"] for d in page.evaluate(LIST)] == ["Lobby 2"]
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Older"]
    assert "let go" not in page.inner_text("#ioStatus")  # nothing was lost
    wait_disk(page, ["Lobby 2", "Library"])


def test_full_storage_with_the_shelf_off_lets_go_of_removed_designs_and_says_so(page):
    seed(page, ["Lobby", "Library"], removed=[("Newer", 2), ("Older", 9)])
    shelf_off(page)
    open_designer(page)
    settled(page)
    page.evaluate(FULL)
    page.fill("#tplName", "Lobby 2")
    assert [d["name"] for d in page.evaluate(LIST)] == ["Lobby 2", "Library"]
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Newer"]
    assert "Older" in page.inner_text("#ioStatus")


def test_full_storage_never_lets_go_of_the_design_on_screen(page):
    seed(page, ["Lobby", "Library", "Science", "Two sizes"])
    open_designer(page)
    open_shelf(page)
    page.click('[aria-label="Open Two sizes"]')
    page.wait_for_selector("#shelfDialog", state="hidden")
    page.click("#addCanvas > summary")
    page.click("#addCanvasMenu button >> nth=0")
    page.wait_for_selector("#canvasPicks button")
    settled(page)
    # The oldest by its last edit, then no room for one more character.
    page.evaluate("""() => {
      const list = JSON.parse(localStorage.getItem('ewok-drafts'));
      list.push(list.shift());
      localStorage.setItem('ewok-drafts', JSON.stringify(list));
      const size = () => Object.keys(localStorage).reduce((n, k) => n + localStorage[k].length, 0);
      const set = Storage.prototype.setItem;
      const limit = size() - 100;
      Storage.prototype.setItem = function (k, v) {
        if (this === localStorage && size() - (this.getItem(k) || '').length + v.length > limit) {
          throw new DOMException('full', 'QuotaExceededError');
        }
        set.call(this, k, v);
      }; }""")
    page.click("#canvasPicks button[aria-pressed=false]")  # a save that is not an edit
    page.wait_for_timeout(200)
    assert "Two sizes" in [d["name"] for d in page.evaluate(LIST)]
    assert kept(page, "d3") is not None


# ── Looks and reach ────────────────────────────────────

@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_shelf_with_designs_of_this_browser_passes_axe(page, theme):
    refuse(page, "d1")
    seed(page, ["Lobby", "Library", "Science"], removed=[("Old", 3)])
    page.add_init_script(f"localStorage.setItem('roster-theme', '{theme}');")
    open_designer(page)
    wait_disk(page, ["Lobby", "Science"])
    open_shelf(page)
    removed_open(page)
    page.evaluate(AXE)
    check = ("async () => (await axe.run('#shelfDialog')).violations.map((v) => "
             "[v.id, v.nodes.map((n) => n.html)])")
    assert page.evaluate(check) == []
    page.click("#shelfClose")
    shelf_off(page)
    open_shelf(page)
    said(page, "could not be read")
    assert page.evaluate(check) == []
