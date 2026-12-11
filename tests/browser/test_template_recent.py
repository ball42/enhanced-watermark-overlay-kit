"""More › Recent templates: the designs kept in this browser, each with Open and
Remove. A removed one waits 30 days and comes back as it was."""

import json
from importlib import resources

import pytest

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


def open_recent(page):
    page.click("#moreActions > summary")
    page.click("#showRecent")
    page.wait_for_selector("#recentDialog[open]")


def rows(page, which="#recentList"):
    return page.locator(f"{which} > li").all_inner_texts()


def names(page, which="#recentList"):
    return page.locator(f"{which} > li .tpl-download-file").all_inner_texts()


def kept(page, draft_id):
    return page.evaluate(f"localStorage.getItem('ewok-draft:{draft_id}')")


def settled(page):
    page.wait_for_function("!document.querySelector('.tpl-preview').classList.contains('is-stale')")
    page.wait_for_timeout(100)


# ── The list ───────────────────────────────────────────

def test_the_list_shows_each_design_and_marks_the_one_being_edited(page):
    seed(page, ["Lobby screens", "Library kiosk", "Science wing"])
    open_designer(page)
    open_recent(page)
    assert names(page) == ["Lobby screens", "Library kiosk", "Science wing"]
    first, second, third = rows(page)
    assert "Editing now in this tab" in first and "Open" not in first and "Remove" not in first
    assert "Edited " in second and "2 layers" in second and "Open" in second and "Remove" in second
    assert "3 layers" in third
    assert page.locator("#recentList > li[aria-current=true]").count() == 1
    assert page.locator("#recentList .tpl-download-thumb img").count() == 3
    box = page.locator("#recentList .tpl-download-thumb").first.bounding_box()
    assert (box["width"], box["height"]) == (40, 64)


def test_with_nothing_kept_the_list_says_what_fills_it(page):
    open_designer(page)
    open_recent(page)
    assert "No templates kept in this browser yet" in page.inner_text("#recentList")
    assert page.is_hidden("#recentRemoved")


def test_roles_and_canvases_are_counted(page):
    body = {"template": design("Sets", 2, roles={"variants": {"lobby": {}, "ward": {}}, "empty": {}, "default": {}}),
            "roleLabels": {"lobby": "Front lobby", "ward": "Ward 3"},
            "canvases": [{"id": "iphone", "label": "iPhone", "canvas": {"width": 1290, "height": 2796}, "layers": {}},
                         {"id": "ipad", "label": "iPad", "canvas": {"width": 2048, "height": 2732}, "layers": {}}]}
    seed(page, ["Now", "Sets"])
    page.add_init_script(f"if (!sessionStorage.getItem('sets')) {{ sessionStorage.setItem('sets', '1');"
                         f"localStorage.setItem('ewok-draft:d1', {json.dumps(json.dumps(body))}); }}")
    open_designer(page)
    open_recent(page)
    assert "2 layers, 2 roles, 2 canvases" in rows(page)[1]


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
    open_recent(page)
    page.click('[aria-label="Open Wards"]')
    assert page.is_hidden("#recentDialog")
    assert asked == []  # nothing is lost, so nothing is asked
    assert page.input_value("#tplName") == "Wards"
    assert page.locator("#layerList > li").count() == 2
    assert "Ward 3 (Köln)" in page.inner_text("#rolesSection")
    assert page.inner_text("#ioStatus") == "Opened Wards. Lobby 2 is kept in Recent templates."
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
    open_recent(page)
    page.click('[aria-label="Open Wards"]')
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
    open_recent(page)
    page.click('[aria-label="Open Wards"]')
    assert page.input_value("#tplName") == "Wards"
    assert sorted(d["name"] for d in page.evaluate(LIST)) == ["Mine", "Theirs", "Wards"]


# ── Remove, Undo, Restore ──────────────────────────────

def test_remove_says_so_in_place_and_undo_puts_it_back_as_it_was(page):
    seed(page, ["Lobby", "Library", "Science"])
    open_designer(page)
    settled(page)
    before, body = page.evaluate(LIST), kept(page, "d1")
    open_recent(page)
    page.click('[aria-label="Remove Library"]')
    assert names(page) == ["Lobby", "Science"]
    assert rows(page)[1].startswith("Removed Library.")  # where the row was
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Undo removing Library"
    assert [d["id"] for d in page.evaluate(LIST)] == ["d0", "d2"]
    page.keyboard.press("Enter")
    assert names(page) == ["Lobby", "Library", "Science"]
    assert page.evaluate(LIST) == before and kept(page, "d1") == body
    assert page.evaluate(REMOVED) == []
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Open Library"


def test_the_removed_list_restores_it_days_later(page):
    seed(page, ["Lobby", "Library", "Science"])
    open_designer(page)
    settled(page)
    before, body = page.evaluate(LIST), kept(page, "d2")
    open_recent(page)
    page.click('[aria-label="Remove Science"]')
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    open_recent(page)
    assert names(page) == ["Lobby", "Library"]
    assert page.inner_text("#recentRemoved > summary") == "Recently removed (1)"
    page.click("#recentRemoved > summary")
    goes = page.evaluate("new Date(Date.now() + 30 * 864e5).toLocaleDateString([], {month: 'short', day: 'numeric'})")
    assert f"Goes for good {goes}" in rows(page, "#recentRemovedList")[0]
    page.click('[aria-label="Restore Science"]')
    assert names(page) == ["Lobby", "Library", "Science"]
    assert page.evaluate(LIST) == before and kept(page, "d2") == body
    assert page.is_hidden("#recentRemoved")
    assert page.inner_text("#recentStatus") == "Restored Science."


def test_delete_forever_asks_first(page):
    seed(page, ["Lobby"], removed=[("Old", 3)])
    open_designer(page)
    open_recent(page)
    page.click("#recentRemoved > summary")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.click('[aria-label="Delete Old forever"]')
    assert asked == ["Delete Old forever? It can't be brought back."]
    assert kept(page, "g0") is not None
    page.once("dialog", lambda d: d.accept())
    page.click('[aria-label="Delete Old forever"]')
    assert page.evaluate(REMOVED) == [] and kept(page, "g0") is None
    assert page.inner_text("#recentStatus") == "Deleted Old forever."


def test_a_removed_design_goes_after_30_days_and_one_with_no_date_stays(page):
    seed(page, ["Lobby"], removed=[("Day 29", 29), ("Day 31", 31), ("No date", None), ("Ahead", -400)])
    open_designer(page)
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Day 29", "No date", "Ahead"]
    assert kept(page, "g1") is None
    assert all(kept(page, g) for g in ("g0", "g2", "g3"))
    open_recent(page)
    page.click("#recentRemoved > summary")
    assert "Kept until you delete it" in "".join(rows(page, "#recentRemovedList"))


def test_a_clock_that_jumped_ahead_removes_nothing(page):
    seed(page, ["Lobby"], removed=[("Old", 3)])
    open_designer(page)
    page.evaluate("{ const real = Date.now; Date.now = () => real() + 400 * 864e5; }")
    open_recent(page)
    assert kept(page, "g0") is not None
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Old"]


def test_a_removed_design_is_not_the_one_a_new_tab_opens(page):
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    open_recent(page)
    page.click('[aria-label="Open Library"]')
    open_recent(page)
    page.click('[aria-label="Remove Lobby"]')
    other = page.context.new_page()
    open_designer(other)
    assert other.input_value("#tplName") == "Library"


def test_a_tab_whose_design_is_removed_elsewhere_says_so_and_an_edit_keeps_it(page):
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    other = page.context.new_page()
    open_designer(other)
    open_recent(other)
    other.click('[aria-label="Open Library"]')
    open_recent(other)
    other.click('[aria-label="Remove Lobby"]')
    page.wait_for_function("document.querySelector('#ioStatus').textContent.includes('removed in another tab')")
    page.fill("#tplName", "Lobby 2")
    assert [d["name"] for d in page.evaluate(LIST)] == ["Lobby 2", "Library"]
    assert page.evaluate(REMOVED) == []


def test_a_reload_after_a_removal_elsewhere_does_not_bring_it_back(page):
    seed(page, ["Lobby", "Library"])
    open_designer(page)
    other = page.context.new_page()
    open_designer(other)
    open_recent(other)
    other.click('[aria-label="Open Library"]')
    open_recent(other)
    other.click('[aria-label="Remove Lobby"]')
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    assert page.input_value("#tplName") == "Library"
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Lobby"]


# ── Ten are kept ───────────────────────────────────────

def test_the_eleventh_design_moves_to_the_removed_list_and_comes_back(page):
    seed(page, [f"Old {n}" for n in range(10)])
    open_designer(page)
    page.once("dialog", lambda d: d.accept())
    page.click("#moreActions > summary")
    page.click("#newTemplate")
    page.fill("#tplName", "Fresh")
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Old 9"]
    assert kept(page, "d9") is not None
    open_recent(page)
    page.click("#recentRemoved > summary")
    assert "Ten newer designs took its place" in rows(page, "#recentRemovedList")[0]
    page.click('[aria-label="Restore Old 9"]')
    assert len(names(page)) == 10 and "Old 9" in names(page)
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Old 8"]
    assert page.inner_text("#recentStatus") == "Restored Old 9. Old 8 moved to Recently removed: ten are kept here."


def test_full_storage_lets_go_of_removed_designs_first_and_says_so(page):
    seed(page, ["Lobby", "Library"], removed=[("Newer", 2), ("Older", 9)])
    open_designer(page)
    settled(page)
    page.evaluate("""() => {
      const size = () => Object.keys(localStorage).reduce((n, k) => n + localStorage[k].length, 0);
      const set = Storage.prototype.setItem;
      const limit = size() - 100;
      Storage.prototype.setItem = function (k, v) {
        if (this === localStorage && size() - (this.getItem(k) || '').length + v.length > limit) {
          throw new DOMException('full', 'QuotaExceededError');
        }
        set.call(this, k, v);
      }; }""")
    page.fill("#tplName", "Lobby 2")
    assert [d["name"] for d in page.evaluate(LIST)] == ["Lobby 2", "Library"]
    assert [d["name"] for d in page.evaluate(REMOVED)] == ["Newer"]
    assert "Older" in page.inner_text("#ioStatus")


def test_full_storage_never_lets_go_of_the_design_on_screen(page):
    seed(page, ["Lobby", "Library", "Science", "Two sizes"])
    open_designer(page)
    open_recent(page)
    page.click('[aria-label="Open Two sizes"]')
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


def test_delete_forever_leaves_a_design_another_tab_restored_meanwhile(page):
    seed(page, ["Lobby"], removed=[("Old", 3)])
    open_designer(page)
    open_recent(page)
    page.click("#recentRemoved > summary")
    # While this tab asks, another tab restores it.
    page.evaluate("""() => { window.confirm = () => {
      const [{ removedAt, ...d }] = JSON.parse(localStorage.getItem('ewok-drafts-removed'));
      localStorage.removeItem('ewok-drafts-removed');
      localStorage.setItem('ewok-drafts', JSON.stringify([...JSON.parse(localStorage.getItem('ewok-drafts')), d]));
      return true; }; }""")
    page.click('[aria-label="Delete Old forever"]')
    assert kept(page, "g0") is not None
    assert names(page) == ["Lobby", "Old"]
    assert page.inner_text("#recentStatus") == "Not deleted: Old was restored in another tab."


# ── Looks and reach ────────────────────────────────────

@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_dialog_passes_axe(page, theme):
    seed(page, ["Lobby", "Library", "Science"], removed=[("Old", 3)])
    page.add_init_script(f"localStorage.setItem('roster-theme', '{theme}');")
    open_designer(page)
    open_recent(page)
    page.click("#recentRemoved > summary")
    page.click('[aria-label="Remove Library"]')
    page.evaluate(AXE)
    found = page.evaluate("async () => (await axe.run('#recentDialog')).violations.map((v) => "
                          "[v.id, v.nodes.map((n) => n.html)])")
    assert found == []


def test_close_goes_back_to_the_more_button(page):
    seed(page, ["Lobby"])
    open_designer(page)
    open_recent(page)
    page.keyboard.press("Escape")
    assert page.is_hidden("#recentDialog")
    page.wait_for_function("document.activeElement.matches('#moreActions > summary')")
