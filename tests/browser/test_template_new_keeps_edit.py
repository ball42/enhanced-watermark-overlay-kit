"""New template clicked right after an edit: the edit of the design being left
still reaches the shelf, with no other click or page load (EWOK-214)."""

import threading

import pytest

import config
from tests.browser.test_template_last_edit import close, disk, disk_becomes, tab  # noqa: F401  (tab is a fixture)
from utils import shelf


def edit_and_new(page):
    """The edit and the click in one go, well inside SHELF_DELAY on any machine."""
    page.evaluate("""() => {
      const name = document.querySelector('#tplName');
      name.value = 'Last words';
      name.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('#newTemplate').click();
    }""")
    assert page.input_value("#tplName") != "Last words"


def cards():
    return [c["name"] for c in shelf.cards(config.TEMPLATE_SHELF_FOLDER)]


@pytest.fixture()
def held(monkeypatch):
    """The first save, named "On its way", waits in the server until go is set."""
    real, arrived, go = shelf.save, threading.Event(), threading.Event()

    def slow(folder, tid, body, *args, **kw):
        if body["template"]["name"] == "On its way":
            arrived.set()
            go.wait(10)
        return real(folder, tid, body, *args, **kw)

    monkeypatch.setattr(shelf, "save", slow)
    yield arrived, go
    go.set()


def start_a_save(page, arrived):
    page.fill("#tplName", "On its way")
    for _ in range(100):
        if arrived.is_set():
            break
        page.wait_for_timeout(50)
    assert arrived.is_set()


def test_an_edit_just_before_new_template_reaches_disk(tab):  # noqa: F811
    edit_and_new(tab)
    assert disk_becomes("Last words", 5)
    assert cards() == ["Last words"]
    assert tab.inner_text("#shelfState") == ""  # the new template itself is not a card


def test_also_when_the_tab_is_closed_right_after(tab):  # noqa: F811
    edit_and_new(tab)
    close(tab)
    assert disk_becomes("Last words", 5)
    assert cards() == ["Last words"]


def test_a_save_still_on_its_way_makes_no_second_card(tab, held):  # noqa: F811
    arrived, go = held
    start_a_save(tab, arrived)
    edit_and_new(tab)
    go.set()
    assert disk_becomes("Last words", 5)
    tab.wait_for_timeout(300)
    assert cards() == ["Last words"]


def test_closed_while_a_save_before_it_is_still_on_its_way(tab, held):  # noqa: F811
    """The edit waits behind the earlier save, so the closing tab sends it: a
    large design, as its changes."""
    arrived, go = held
    start_a_save(tab, arrived)
    edit_and_new(tab)
    close(tab)
    assert disk_becomes("Last words", 5)
    go.set()
    assert cards() == ["Last words"]


def test_the_next_designs_first_edit_does_not_push_it_out(tab, held):  # noqa: F811
    arrived, go = held
    start_a_save(tab, arrived)
    edit_and_new(tab)
    tab.fill("#tplName", "Next design")
    close(tab)
    assert disk_becomes("Last words", 5)
    for _ in range(100):
        if len(cards()) == 2:
            break
        threading.Event().wait(0.05)
    assert sorted(cards()) == ["Last words", "Next design"]


def away(page):
    page.route("**/api/template/shelf/**",
               lambda route: route.abort() if route.request.method == "PUT" else route.continue_())


def test_with_ewok_away_it_is_sent_when_ewok_is_back(tab):  # noqa: F811
    away(tab)
    with tab.expect_event("requestfailed", lambda r: "/api/template/shelf/" in r.url):
        edit_and_new(tab)
    assert disk()["name"] == "Large"
    tab.unroute("**/api/template/shelf/**")
    assert disk_becomes("Last words", 8)  # SHELF_RETRY is 5 s


def test_a_design_removed_meanwhile_is_not_sent(tab):  # noqa: F811
    away(tab)
    with tab.expect_event("requestfailed", lambda r: "/api/template/shelf/" in r.url):
        edit_and_new(tab)
    tab.evaluate("""() => {
      const list = JSON.parse(localStorage.getItem('ewok-drafts'));
      const gone = list.filter((d) => d.id === 'a1').map((d) => ({ ...d, removedAt: Date.now() }));
      localStorage.setItem('ewok-drafts-removed', JSON.stringify(gone));
      localStorage.setItem('ewok-drafts', JSON.stringify(list.filter((d) => d.id !== 'a1')));
    }""")
    tab.unroute("**/api/template/shelf/**")
    assert not disk_becomes("Last words", 6)
