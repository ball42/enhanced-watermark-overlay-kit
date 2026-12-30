"""A large design the shelf has never saved, and its tab closed at once: past
the 64 KB a browser lets a closing page send, and with no copy on disk to send
changes to (EWOK-198). Opening a file makes the card before the page hears
back; a draft restored here is sent without the wait after an edit."""

import json
import threading
import time

import pytest

import config
from tests.browser.test_template_last_edit import close, large
from tests.browser.test_template_shelf import ready, saved
from utils import shelf
from views import template_api

# The wait after an edit (SHELF_DELAY) never ends, so only what is sent at once is sent.
NO_DELAYED_SAVE = """(() => {
  const real = window.setTimeout;
  window.setTimeout = (f, ms, ...rest) => real(f, ms === 700 ? 1e8 : ms, ...rest);
})()"""


def names():
    return [c["name"] for c in shelf.cards(config.TEMPLATE_SHELF_FOLDER)]


def names_become(want, seconds=10):
    end = time.monotonic() + seconds
    while sorted(names()) != sorted(want) and time.monotonic() < end:
        time.sleep(0.05)
    return names()


@pytest.fixture()
def tab(browser, live_url):
    context = browser.new_context(base_url=live_url)
    page = context.new_page()
    page.on("dialog", lambda d: d.accept())
    yield page
    context.close()


def pick(page, name="Large"):
    data = json.dumps(large(name)["template"]).encode()
    assert len(data) > 64 * 1024
    page.evaluate("document.querySelector('#ioStatus').textContent = ''")  # what an earlier Open said
    page.set_input_files("#openTemplate", files=[{"name": "large.json", "mimeType": "application/json",
                                                  "buffer": data}])


def opened(page):
    page.wait_for_function("document.querySelector('#ioStatus').textContent.startsWith('Opened large.json.')")


def test_a_large_file_opened_and_closed_at_once_is_on_disk_once(tab):
    ready(tab)
    with tab.expect_response("**/api/template/import"):
        pick(tab)
    close(tab)
    assert names_become(["Large"], 3) == ["Large"]
    card = shelf.cards(config.TEMPLATE_SHELF_FOLDER)[0]
    assert shelf.read(config.TEMPLATE_SHELF_FOLDER, card["id"])["body"] == large("Large")


def test_closed_while_ewok_still_reads_the_file(tab, monkeypatch):
    real, arrived, go = template_api._load_template, threading.Event(), threading.Event()

    def slow(raw):
        arrived.set()
        go.wait(10)
        return real(raw)

    ready(tab)
    monkeypatch.setattr(template_api, "_load_template", slow)
    pick(tab)
    for _ in range(100):
        if arrived.is_set():
            break
        tab.wait_for_timeout(50)
    assert arrived.is_set()
    close(tab)
    go.set()
    assert names_become(["Large"], 3) == ["Large"]


def test_the_next_page_and_the_same_file_again_add_no_second_card(tab):
    ready(tab)
    pick(tab)
    opened(tab)
    saved(tab)
    assert names() == ["Large"]
    second = tab.context.new_page()
    second.on("dialog", lambda d: d.accept())
    ready(second)
    assert second.input_value("#tplName") == "Large"
    saved(second)
    pick(second)
    opened(second)
    assert "already on the shelf" in second.inner_text("#ioStatus")
    assert names() == ["Large"]


def test_an_edit_of_a_large_opened_file_just_before_closing_reaches_disk(tab):
    ready(tab)
    pick(tab)
    opened(tab)
    tab.fill("#tplName", "Last words")
    close(tab)
    assert names_become(["Last words"]) == ["Last words"]


def test_a_file_landing_on_a_card_keeps_the_edits_only_this_browser_has(tab):
    ready(tab)
    pick(tab)
    opened(tab)
    saved(tab)
    tab.route("**/api/template/shelf/**",
              lambda route: route.abort() if route.request.method == "PUT" else route.continue_())
    tab.fill("#tplName", "Only here")
    tab.wait_for_function("document.querySelector('#shelfState').textContent.includes('Not saved')")
    pick(tab)
    opened(tab)
    drafts = tab.evaluate("JSON.parse(localStorage.getItem('ewok-drafts')).map((d) => d.name)")
    assert sorted(drafts) == ["Large", "Only here"]
    tab.unroute("**/api/template/shelf/**")
    tab.reload()
    assert sorted(names_become(["Large", "Only here"])) == ["Large", "Only here"]


def restore(tab, design):
    """The page as it opens on a draft the shelf never confirmed."""
    tab.goto("/static/css/style.css")
    tab.evaluate("""(d) => {
      localStorage.setItem('ewok-draft:b2', JSON.stringify({ ...d, rev: 'r1' }));
      localStorage.setItem('ewok-drafts', JSON.stringify([{ id: 'b2', name: d.template.name, at: 1700000000000, thumb: '' }]));
    }""", design)
    tab.add_init_script(NO_DELAYED_SAVE)
    ready(tab)


def test_a_large_restored_draft_is_sent_without_the_wait(tab):
    restore(tab, large("Never saved"))
    assert names_become(["Never saved"], 5) == ["Never saved"]
    saved(tab)


def test_a_small_restored_draft_waits_and_goes_with_the_closing_tab(tab):
    small = large("Small")
    small["template"]["layers"] = small["template"]["layers"][:2]
    restore(tab, small)
    tab.wait_for_timeout(300)
    assert names() == []
    assert "Saved" not in tab.inner_text("#shelfState")
    close(tab)
    assert names_become(["Small"]) == ["Small"]
