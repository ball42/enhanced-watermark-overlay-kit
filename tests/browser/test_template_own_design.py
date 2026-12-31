"""A tab comes back to its own design on reload: when another tab gave it a card
of its own (EWOK-188), and when this browser no longer holds it (EWOK-190)."""

import pytest

import config
from tests.browser.test_template_shelf import T0, body, on_disk, open_shelf, ready, saved, seed
from utils import shelf

TAB = "JSON.parse(sessionStorage.getItem('ewok-draft-tab'))"
CARDS = "**/api/template/shelf/**"


def folder():
    return config.TEMPLATE_SHELF_FOLDER


def name(page):
    return page.input_value("#tplName")


def shows(page, wanted):
    page.wait_for_function("(name) => document.querySelector('#tplName').value === name", arg=wanted)


def reload(page):
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")


def wait_disk(page, wanted):
    for _ in range(100):
        if sorted(on_disk()) == sorted(wanted):
            return
        page.wait_for_timeout(100)
    assert sorted(on_disk()) == sorted(wanted)


def new_design(page, title):
    page.once("dialog", lambda d: d.accept())
    page.click("#moreActions > summary")
    page.click("#newTemplate")
    page.fill("#tplName", title)
    saved(page)


def other_tab(page):
    """A second tab of the same browser, on a new template: it opens no draft."""
    tab = page.context.new_page()
    tab.add_init_script("if (!sessionStorage.getItem('ewok-draft-tab'))"
                        " sessionStorage.setItem('ewok-draft-tab', JSON.stringify({ id: null, rev: null }));")
    return tab


def changed_elsewhere(page):
    """Another browser saves the design this tab has open."""
    tid = page.evaluate(TAB)["id"]
    shelf.save(folder(), tid, body("Theirs"), "zz9", [shelf.read(folder(), tid)["rev"]], T0 * 2)
    return tid


@pytest.fixture()
def forked(page):
    """This tab's last edit has not reached the shelf, another browser changed
    the card, and a second tab's sync meets the 409."""
    ready(page)
    page.fill("#tplName", "Mine")
    saved(page)
    page.route(CARDS, lambda route: route.abort())
    page.fill("#tplName", "Mine, edited")
    page.wait_for_function("document.querySelector('#shelfState').textContent.includes('Not saved')")
    tid = changed_elsewhere(page)
    second = other_tab(page)
    ready(second)
    wait_disk(second, ["Mine, edited", "Theirs"])
    return page, second, tid


def test_a_reload_after_another_tab_forked_the_design_shows_it(forked):
    page, second, _tid = forked
    second.fill("#tplName", "Other")  # now the newest draft
    saved(second)
    page.unroute(CARDS)
    reload(page)
    assert name(page) == "Mine, edited"
    saved(page)
    assert sorted(on_disk()) == ["Mine, edited", "Other", "Theirs"]


def test_also_when_the_other_tab_then_opens_the_shelfs_copy(forked):
    page, second, tid = forked
    open_shelf(second)
    second.click('[aria-label="Open Theirs"]')
    shows(second, "Theirs")
    page.unroute(CARDS)
    reload(page)
    assert name(page) == "Mine, edited"
    assert page.evaluate(TAB)["id"] != tid
    assert sorted(on_disk()) == ["Mine, edited", "Theirs"]


def test_without_a_reload_the_tab_goes_on_with_its_own_card(forked):
    page, _second, tid = forked
    page.unroute(CARDS)
    page.wait_for_function(f"{TAB}.id !== '{tid}'")
    assert "separate template" in page.inner_text("#ioStatus")
    page.fill("#tplName", "Mine, later")
    wait_disk(page, ["Mine, later", "Theirs"])  # the same card, not a third
    assert page.is_hidden("#draftConflict")


def test_a_tab_waiting_on_load_or_keep_mine_comes_back_to_its_design(page):
    ready(page)
    page.fill("#tplName", "Mine")
    saved(page)
    changed_elsewhere(page)
    page.fill("#tplName", "Mine, edited")
    page.wait_for_selector("#draftConflict:not([hidden])")
    second = other_tab(page)
    ready(second)
    wait_disk(second, ["Mine, edited", "Theirs"])
    second.fill("#tplName", "Other")
    saved(second)
    page.on("dialog", lambda d: d.accept())
    reload(page)
    assert name(page) == "Mine, edited"
    wait_disk(page, ["Mine, edited", "Other", "Theirs"])


# ── The browser let go of it ────────────────────────────

@pytest.fixture()
def let_go(page):
    """This tab shows the oldest design; another tab's ten newer ones pushed it
    out of the browser."""
    seed("a1", "Oldest")
    ready(page)
    page.click('[aria-label="Open Oldest"]')
    shows(page, "Oldest")
    saved(page)
    reload(page)
    saved(page)
    second = other_tab(page)
    ready(second)
    second.fill("#tplName", "Newer 1")
    saved(second)
    for n in range(2, 11):
        new_design(second, f"Newer {n}")
    second.wait_for_function("localStorage.getItem('ewok-draft:a1') === null")
    return page


def test_a_reload_gets_the_tabs_design_from_the_shelf(let_go):
    page = let_go
    reload(page)
    assert name(page) == "Oldest"
    assert page.inner_text("#ioStatus") == "Restored your last draft."
    saved(page)
    assert on_disk()["Oldest"]["at"] == T0  # a reload is not an edit
    assert len(on_disk()) == 11


def test_a_reload_with_the_shelf_away_says_so_and_the_next_one_finds_it(let_go):
    page = let_go
    page.route(CARDS, lambda route: route.abort())
    reload(page)
    assert name(page) == "Untitled template"  # not another design
    assert "Reload to try again" in page.inner_text("#ioStatus")
    page.unroute(CARDS)
    reload(page)
    assert name(page) == "Oldest"


def test_an_edit_after_the_browser_let_go_is_no_conflict(let_go):
    page = let_go
    page.fill("#tplName", "Oldest, edited")
    saved(page)
    assert page.is_hidden("#draftConflict")
    assert "Oldest, edited" in on_disk() and len(on_disk()) == 11


def test_a_reload_of_a_removed_design_says_why_another_is_shown(let_go):
    page = let_go
    shelf.remove(folder(), "a1", T0 * 2)
    reload(page)
    assert name(page) == "Newer 10"
    assert "was removed" in page.inner_text("#ioStatus")


@pytest.mark.parametrize("edited_there", [False, True])
def test_a_new_tab_does_not_open_a_design_another_browser_removed(page, edited_there):
    seed("a1", "Removed there")
    ready(page)
    page.click('[aria-label="Open Removed there"]')
    shows(page, "Removed there")
    saved(page)
    if edited_there:
        shelf.save(folder(), "a1", body("Removed there, edited"), "r2", ["r1"], T0 + 1)
    shelf.remove(folder(), "a1", T0 * 2)
    fresh = page.context.new_page()
    ready(fresh)
    assert name(fresh) == "Untitled template"
    assert on_disk() == {}


def test_a_new_tab_opens_the_newest_design_not_removed(page):
    ready(page)
    page.fill("#tplName", "Still here")
    saved(page)
    new_design(page, "Removed there")
    shelf.remove(folder(), page.evaluate(TAB)["id"], T0 * 2)
    fresh = page.context.new_page()
    ready(fresh)
    assert name(fresh) == "Still here"


def test_a_new_tab_still_opens_edits_the_trash_does_not_have(page):
    ready(page)
    page.fill("#tplName", "Saved")
    saved(page)
    page.route(CARDS, lambda route: route.abort())
    page.fill("#tplName", "Only here")
    page.wait_for_function("document.querySelector('#shelfState').textContent.includes('Not saved')")
    shelf.remove(folder(), page.evaluate(TAB)["id"], T0 * 2)
    fresh = page.context.new_page()
    ready(fresh)
    assert name(fresh) == "Only here"
