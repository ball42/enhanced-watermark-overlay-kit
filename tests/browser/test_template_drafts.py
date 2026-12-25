"""Template designer in a browser: designs kept as drafts.

Open asks before it replaces an edited design. Each design is its own draft,
so New template or Open never writes over another, and two tabs on one
draft say so instead of replacing each other's design.
"""

import json

import pytest

import config
from utils import shelf

ASK = "Start a new template? The current design is kept: find it under Open."
TAB_DRAFT = ("JSON.parse(localStorage.getItem('ewok-draft:'"
             " + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id) || 'null')")
DRAFT_LIST = "JSON.parse(localStorage.getItem('ewok-drafts') || '[]')"
OPENED = {"schema_version": 1, "name": "Opened", "canvas": {"width": 1290, "height": 2796},
          "background": {"color": "#112233"},
          "layers": [{"type": "text", "text": "Opened", "box": {"x": 0.1, "y": 0.6, "w": 0.8, "h": 0.05},
                      "size": 0.028, "color": "#FFFFFF"}]}


def layer_count(page):
    return page.locator("#layerList > li").count()


def open_designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")


def add_text_layer(page):
    before = layer_count(page)
    page.click('[data-add="text"]')
    page.wait_for_function(f"document.querySelectorAll('#layerList > li').length > {before}")


def rename(page, name):
    page.fill("#tplName", name)
    page.wait_for_function(f"({TAB_DRAFT} || {{template: {{}}}}).template.name === {json.dumps(name)}")


def open_file(page):
    page.set_input_files("#openTemplate", files=[
        {"name": "opened.json", "mimeType": "application/json", "buffer": json.dumps(OPENED).encode()}])


def status(page):
    return page.inner_text("#ioStatus")


# ── Open asks first ────────────────────────────────────

def test_open_over_an_edited_design_asks_and_cancel_changes_nothing(page):
    open_designer(page)
    add_text_layer(page)
    rename(page, "Lobby")
    # Past the render of the last edit, which becomes its thumbnail.
    page.wait_for_function("!document.querySelector('.tpl-preview').classList.contains('is-stale')")
    page.wait_for_timeout(100)
    # And past its save to the shelf, which notes the rev the disk confirmed.
    page.wait_for_function("document.querySelector('#shelfState').textContent.includes('Saved')")
    stored = page.evaluate("JSON.stringify(localStorage)")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    open_file(page)
    page.wait_for_timeout(800)  # past the import and a preview, had Open gone ahead
    assert asked == [ASK]
    assert page.input_value("#tplName") == "Lobby"
    assert layer_count(page) == 3
    assert page.evaluate("JSON.stringify(localStorage)") == stored


def test_open_over_an_edited_design_goes_ahead_after_ok(page):
    open_designer(page)
    rename(page, "Lobby")
    page.once("dialog", lambda d: d.accept())
    open_file(page)
    page.wait_for_function("document.querySelector('#ioStatus').textContent.startsWith('Opened opened.json.')")
    assert page.input_value("#tplName") == "Opened"


def test_an_untouched_template_opens_without_asking(page):
    open_designer(page)
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    open_file(page)
    page.wait_for_function("document.querySelector('#ioStatus').textContent.startsWith('Opened opened.json.')")
    assert asked == []
    assert page.input_value("#tplName") == "Opened"


# ── One draft per design ────────────────────────────────

def test_new_template_keeps_the_last_design_as_its_own_draft(page):
    open_designer(page)
    rename(page, "Lobby")
    page.once("dialog", lambda d: d.accept())
    page.click("#moreActions > summary")
    page.click("#newTemplate")
    rename(page, "Library")
    drafts = page.evaluate(DRAFT_LIST)
    assert [d["name"] for d in drafts] == ["Library", "Lobby"]
    kept = page.evaluate(f"JSON.parse(localStorage.getItem('ewok-draft:' + {json.dumps(drafts[1]['id'])}))")
    assert kept["template"]["name"] == "Lobby"
    assert drafts[0]["thumb"].startswith("data:image/jpeg")  # from the last render
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    assert page.input_value("#tplName") == "Library"
    assert status(page) == "Restored your last draft."


def test_open_keeps_the_last_design_as_its_own_draft(page):
    open_designer(page)
    rename(page, "Lobby")
    page.once("dialog", lambda d: d.accept())
    open_file(page)
    page.wait_for_function(f"{DRAFT_LIST}.length === 2")
    assert [d["name"] for d in page.evaluate(DRAFT_LIST)] == ["Opened", "Lobby"]


def test_drafts_keep_the_ten_newest(page):
    page.add_init_script("""
        if (!localStorage.getItem('ewok-drafts')) {
          const list = [];
          for (let i = 0; i < 10; i++) {
            const t = {schema_version: 1, name: 'Old ' + i, canvas: {width: 1290, height: 2796},
                       background: {color: '#000000'}, layers: []};
            localStorage.setItem('ewok-draft:old' + i, JSON.stringify({template: t, roleLabels: {}}));
            list.push({id: 'old' + i, name: t.name, at: i, thumb: ''});
          }
          localStorage.setItem('ewok-drafts', JSON.stringify(list));
        }""")
    open_designer(page)
    assert page.input_value("#tplName") == "Old 0"  # a new tab opens the newest
    page.wait_for_function("Object.values(JSON.parse(localStorage.getItem('ewok-shelf') || '{}'))"
                           ".filter((e) => e.rev).length === 10")
    page.once("dialog", lambda d: d.accept())
    page.click("#moreActions > summary")
    page.click("#newTemplate")
    rename(page, "Fresh")
    drafts = page.evaluate(DRAFT_LIST)
    assert len(drafts) == 10
    assert drafts[0]["name"] == "Fresh"
    assert "old9" not in [d["id"] for d in drafts]
    # The eleventh is on the shelf, so it leaves the browser (test_template_one_shelf.py).
    assert shelf.read(config.TEMPLATE_SHELF_FOLDER, "old9")["name"] == "Old 9"
    assert page.evaluate("localStorage.getItem('ewok-draft:old9')") is None


def test_the_single_draft_from_before_opens_once_and_moves_into_the_list(page):
    old = {"template": {**OPENED, "name": "From before"}, "roleLabels": {"lobby": "Lobby"}}
    page.add_init_script(f"if (!sessionStorage.getItem('seeded')) {{ sessionStorage.setItem('seeded', '1');"
                         f" localStorage.setItem('ewok-template-draft', {json.dumps(json.dumps(old))}); }}")
    open_designer(page)
    assert page.input_value("#tplName") == "From before"
    assert page.evaluate("localStorage.getItem('ewok-template-draft')") is None
    assert [d["name"] for d in page.evaluate(DRAFT_LIST)] == ["From before"]
    assert page.evaluate(TAB_DRAFT)["roleLabels"] == {"lobby": "Lobby"}


# ── Two tabs on one draft ───────────────────────────────

@pytest.fixture()
def two_tabs(page):
    """Two designer tabs on the same draft: the second opens the newest."""
    open_designer(page)
    add_text_layer(page)
    rename(page, "Shared")
    other = page.context.new_page()
    open_designer(other)
    assert other.input_value("#tplName") == "Shared"
    return page, other


def select_layer(page, i):
    page.locator("#layerList > li").nth(i).click()


def test_an_edit_in_one_tab_shows_changed_in_another_tab_in_the_other(two_tabs):
    first, second = two_tabs
    assert first.is_hidden("#draftConflict")  # the second tab opening it changed nothing
    select_layer(first, 0)
    rename(first, "First's edit")
    second.wait_for_selector("#draftConflict:not([hidden])")
    assert second.inner_text("#draftConflict .rb-alert__title") == "Changed in another tab"
    assert second.is_visible("#draftLoad") and second.inner_text("#draftLoad") == "Load"
    assert second.is_visible("#draftKeep") and second.inner_text("#draftKeep") == "Keep mine"
    # The second tab's own edit waits: it does not write over the first's.
    add_text_layer(second)
    second.wait_for_timeout(500)
    assert first.evaluate(TAB_DRAFT)["template"]["name"] == "First's edit"
    assert first.is_hidden("#draftConflict")


def test_keep_mine_keeps_both_designs(two_tabs):
    first, second = two_tabs
    rename(first, "First's edit")
    second.wait_for_selector("#draftConflict:not([hidden])")
    second.fill("#tplName", "Second's edit")
    second.click("#draftKeep")
    assert second.is_hidden("#draftConflict")
    assert status(second).startswith("Kept your design as a separate draft.")
    second.wait_for_function(f"{DRAFT_LIST}.length === 2")
    names = sorted(d["name"] for d in second.evaluate(DRAFT_LIST))
    assert names == ["First's edit", "Second's edit"]
    assert first.evaluate(TAB_DRAFT)["template"]["name"] == "First's edit"
    second.reload()
    second.wait_for_selector("#previewImage:not([hidden])")
    assert second.input_value("#tplName") == "Second's edit"
    assert status(second) == "Restored your last draft."


def test_load_shows_the_other_tabs_design(two_tabs):
    first, second = two_tabs
    add_text_layer(first)
    rename(first, "First's edit")
    second.wait_for_selector("#draftConflict:not([hidden])")
    second.click("#draftLoad")
    assert second.is_hidden("#draftConflict")
    assert second.input_value("#tplName") == "First's edit"
    assert layer_count(second) == 4
    assert status(second) == "Loaded the design from the other tab."
    # Back on one design: the next edit in either tab is no surprise to the other.
    rename(second, "Together")
    first.wait_for_selector("#draftConflict:not([hidden])")


def test_a_reload_says_when_it_shows_the_other_tabs_design(two_tabs):
    first, second = two_tabs
    rename(first, "First's edit")
    second.wait_for_selector("#draftConflict:not([hidden])")
    second.reload()
    second.wait_for_selector("#previewImage:not([hidden])")
    assert second.input_value("#tplName") == "First's edit"
    assert status(second) == "Restored your last draft, as another tab last changed it."


def test_two_new_templates_in_two_tabs_are_two_drafts(page):
    open_designer(page)
    page.once("dialog", lambda d: d.accept())
    page.click("#moreActions > summary")
    page.click("#newTemplate")
    other = page.context.new_page()
    open_designer(other)
    other.once("dialog", lambda d: d.accept())
    other.click("#moreActions > summary")
    other.click("#newTemplate")
    rename(page, "One")
    rename(other, "Two")
    other.wait_for_timeout(300)
    assert sorted(d["name"] for d in page.evaluate(DRAFT_LIST)) == ["One", "Two"]
    assert page.is_hidden("#draftConflict") and other.is_hidden("#draftConflict")


@pytest.mark.parametrize("width", [390, 1280])
def test_the_banner_fits_at_phone_and_desktop_width(two_tabs, width):
    first, second = two_tabs
    second.set_viewport_size({"width": width, "height": 844})
    rename(first, "First's edit")
    second.wait_for_selector("#draftConflict:not([hidden])")
    assert second.evaluate("document.documentElement.scrollWidth") == width
    for button in ("#draftLoad", "#draftKeep"):
        box = second.locator(button).bounding_box()
        assert box["height"] >= 44
        assert box["x"] >= 0 and box["x"] + box["width"] <= width
