"""A tab closed at once after an edit: the edit still reaches the shelf, for a
design past the 64 KB a browser lets a closing page send, and an older tab
never writes over a newer save."""

import threading
import time

import pytest

import config
from tests.browser.test_template_shelf import ready, saved
from utils import shelf

WORDS = "語" * 500  # three bytes each


def large(name):
    return {"template": {"schema_version": 1, "name": name, "canvas": {"width": 1290, "height": 2796},
                         "background": {"color": "#0B2545"},
                         "layers": [{"type": "text", "text": WORDS, "color": "#FFFFFF", "size": 0.01,
                                     "box": {"x": 0.1, "y": 0.01 * i, "w": 0.8, "h": 0.01}} for i in range(50)]},
            "roleLabels": {}, "canvases": None, "active": 0}


def disk():
    return shelf.read(config.TEMPLATE_SHELF_FOLDER, "a1")


def disk_becomes(name, seconds=10):
    end = time.monotonic() + seconds
    while disk()["name"] != name and time.monotonic() < end:
        time.sleep(0.05)
    return disk()["name"] == name


@pytest.fixture()
def tab(browser, live_url):
    """A tab with a large design open and saved. No routes: a request a
    closing page leaves behind can't be answered by a test."""
    shelf.save(config.TEMPLATE_SHELF_FOLDER, "a1", large("Large"), "r1", [], 1_700_000_000_000)
    context = browser.new_context(base_url=live_url)
    page = context.new_page()
    page.on("dialog", lambda d: d.accept())
    ready(page)
    page.click('[aria-label="Open Large"]')
    page.wait_for_function("document.querySelector('#tplName').value === 'Large'")
    saved(page)
    yield page
    context.close()


def close(page):
    with page.expect_event("close"):
        page.close(run_before_unload=True)


def test_the_last_edit_of_a_large_design_reaches_disk(tab):
    tab.fill("#tplName", "Last words")
    close(tab)
    assert disk_becomes("Last words")
    want = large("Last words")
    assert disk()["body"] == want  # every layer as it was


def test_layers_added_removed_and_moved_just_before_closing_reach_disk(tab):
    tab.evaluate("""() => {
      document.querySelector('[data-add=panel]').click();
      const x = document.querySelector('[data-box=x]');
      x.value = '0.05';
      x.dispatchEvent(new Event('input', { bubbles: true }));
      const name = document.querySelector('#tplName');
      name.value = 'Reworked';
      name.dispatchEvent(new Event('input', { bubbles: true }));
    }""")
    want = tab.evaluate("""() => JSON.parse(localStorage.getItem('ewok-draft:a1'))""")
    close(tab)
    assert disk_becomes("Reworked")
    assert disk()["body"]["template"] == want["template"]


def test_an_older_tab_closing_does_not_write_over_a_newer_save(tab):
    newer = large("Newer, from elsewhere")
    shelf.save(config.TEMPLATE_SHELF_FOLDER, "a1", newer, "zz9", [disk()["rev"]], int(time.time() * 1000))
    tab.fill("#tplName", "Older tab")
    close(tab)
    assert not disk_becomes("Older tab", 1.5)
    assert disk()["body"] == newer


def test_a_save_still_on_its_way_does_not_land_on_the_last_edit(tab, monkeypatch):
    """The tab closes while an earlier save is being taken: the last edit is
    kept, and the earlier one, arriving after it, is not."""
    real, arrived, go, done = shelf.save, threading.Event(), threading.Event(), threading.Event()

    def slow(folder, tid, body, *args, **kw):
        if body["template"]["name"] != "On its way":
            return real(folder, tid, body, *args, **kw)
        arrived.set()
        go.wait(10)
        try:
            return real(folder, tid, body, *args, **kw)
        finally:
            done.set()

    monkeypatch.setattr(shelf, "save", slow)
    tab.fill("#tplName", "On its way")
    # The page answers while the server waits; threads: the save is held in the server's own.
    tab.wait_for_timeout(900)
    assert arrived.is_set()
    tab.fill("#tplName", "Last words")
    close(tab)
    assert disk_becomes("Last words")
    go.set()
    assert done.wait(10)
    assert disk()["name"] == "Last words"


def test_a_save_cut_off_by_closing_is_sent_again(tab, monkeypatch):
    """Closed after the 700 ms, with the save sent but not answered."""
    real, calls = shelf.save, []

    def lost(folder, tid, body, *args, **kw):
        calls.append(1)
        if len(calls) == 1:
            time.sleep(1.5)
            raise shelf.Refused("this one never arrived")
        return real(folder, tid, body, *args, **kw)

    monkeypatch.setattr(shelf, "save", lost)
    tab.fill("#tplName", "Last words")
    tab.wait_for_timeout(900)
    assert calls
    close(tab)
    assert disk_becomes("Last words")


def test_a_tab_another_tab_has_overtaken_asks_and_saves_nothing(tab):
    """Before the news of the other tab's edit gets here, this browser's
    storage already holds it: the older tab must not send its own."""
    newer = large("Newer, other tab")
    shelf.save(config.TEMPLATE_SHELF_FOLDER, "a1", newer, "zz9", [disk()["rev"]], int(time.time() * 1000))
    tab.evaluate("""(newer) => {
      const name = document.querySelector('#tplName');
      name.value = 'Older tab';
      name.dispatchEvent(new Event('input', { bubbles: true }));
      localStorage.setItem('ewok-draft:a1', JSON.stringify({ ...newer, rev: 'zz9' }));
      const map = JSON.parse(localStorage.getItem('ewok-shelf'));
      map.a1 = { rev: 'zz9', line: [...map.a1.line, 'zz9'] };
      localStorage.setItem('ewok-shelf', JSON.stringify(map));
    }""", newer)
    tab.wait_for_selector("#draftConflict:not([hidden])")
    assert disk()["name"] == "Newer, other tab"
    assert tab.input_value("#tplName") == "Older tab"  # still here, for Keep mine
