"""Template designer in a browser: Clear the list (Downloads for JAWA) says how
many rows went and offers Undo, which brings back every row as it was. The
cleared rows can be brought back for 30 days, the same as removed designs."""

import json

DAY_MS = 24 * 3600 * 1000
THUMB = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP"


def rows(now):
    return [
        {"file": f"design-{n}.brander.json", "sha256": f"{n:x}" * 64, "at": now - n * 3600_000,
         "name": f"Design {n}", "thumb": THUMB if n != 2 else ""}
        for n in (1, 2, 3)
    ]


def open_downloads(page, seed=None, cleared=None):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    if seed is not None or cleared is not None:
        page.evaluate("""([seed, cleared]) => {
          if (seed) localStorage.setItem('ewok-downloads', JSON.stringify(seed));
          if (cleared) localStorage.setItem('ewok-downloads-cleared', JSON.stringify(cleared));
        }""", [seed, cleared])
    page.click("#moreActions > summary")
    page.click("#showDownloads")


def kept(page):
    return json.loads(page.evaluate("localStorage.getItem('ewok-downloads') || '[]'"))


def test_clear_says_how_many_went_and_undo_brings_every_row_back(page):
    page.goto("/template")
    now = page.evaluate("Date.now()")
    before = rows(now)
    open_downloads(page, seed=before)
    assert page.locator("#downloadsList .tpl-download").count() == 3
    shown_before = page.locator("#downloadsList").inner_text()

    page.click("#downloadsClear")
    status = page.text_content("#downloadsCleared")
    assert status.startswith("Cleared 3 rows from the list. They can be brought back until ")
    assert "No packages downloaded" in page.text_content("#downloadsList")
    assert kept(page) == []
    undo = page.locator('[aria-label="Undo clearing the list"]')
    assert undo.is_visible()
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Undo clearing the list"

    undo.click()
    assert kept(page) == before  # every row, in its order, with its sha256, time and thumbnail
    assert page.locator("#downloadsList").inner_text() == shown_before
    assert page.text_content("#downloadsCleared") == "Brought back 3 rows."
    assert page.evaluate("localStorage.getItem('ewok-downloads-cleared')") is None


def test_cleared_rows_can_still_be_brought_back_after_a_reload(page):
    page.goto("/template")
    before = rows(page.evaluate("Date.now()"))
    open_downloads(page, seed=before)
    page.click("#downloadsClear")
    page.click("#downloadsClose")
    open_downloads(page)
    assert page.text_content("#downloadsCleared").startswith("Cleared 3 rows from the list.")
    page.click('[aria-label="Undo clearing the list"]')
    assert kept(page) == before


def test_a_download_after_clear_stays_first_when_the_rest_come_back(page):
    page.goto("/template")
    now = page.evaluate("Date.now()")
    before = rows(now - DAY_MS)
    open_downloads(page, seed=before)
    page.click("#downloadsClear")
    newer = {"file": "fresh.brander.json", "sha256": "f" * 64, "at": now, "name": "Fresh", "thumb": ""}
    page.evaluate("(row) => localStorage.setItem('ewok-downloads', JSON.stringify([row]))", newer)
    page.click('[aria-label="Undo clearing the list"]')
    assert kept(page) == [newer, *before]


def test_cleared_rows_go_for_good_after_30_days(page):
    page.goto("/template")
    now = page.evaluate("Date.now()")
    old = [{**r, "removedAt": now - 31 * DAY_MS} for r in rows(now - 40 * DAY_MS)]
    open_downloads(page, cleared=old)
    assert not page.locator('[aria-label="Undo clearing the list"]').is_visible()
    assert page.text_content("#downloadsCleared") == ""
    assert page.evaluate("localStorage.getItem('ewok-downloads-cleared')") is None


def test_cleared_rows_are_kept_inside_30_days(page):
    page.goto("/template")
    now = page.evaluate("Date.now()")
    recent = [{**r, "removedAt": now - 29 * DAY_MS} for r in rows(now - 30 * DAY_MS)]
    open_downloads(page, cleared=recent)
    page.click('[aria-label="Undo clearing the list"]')
    assert kept(page) == rows(now - 30 * DAY_MS)
