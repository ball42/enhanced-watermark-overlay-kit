"""Template designer in a browser: the designer's own sample devices, kept in this browser."""

import json

import pytest

KEY = "ewok-sample-devices"


@pytest.fixture()
def designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    return page


def saved_options(page):
    return page.eval_on_selector_all(
        "#samplePreset optgroup[data-saved] option", "els => els.map(e => e.textContent)")


def save_as(page, name):
    page.click("#saveSample")
    assert page.is_visible("#saveSampleName")
    page.fill("#saveSampleName", name)
    page.click("#saveSampleForm button[type=submit]")


def type_my_ipad(page):
    page.fill("#sample-device_name", "Chief's iPad")
    page.fill("#sample-asset_tag", "IT-0001")
    assert page.input_value("#samplePreset") == "custom"


def test_save_names_the_device_and_adds_it_below_the_built_ins(designer):
    page = designer
    assert saved_options(page) == []
    type_my_ipad(page)
    page.click("#saveSample")
    # The name starts as the device name, ready to keep or change.
    assert page.input_value("#saveSampleName") == "Chief's iPad"
    page.fill("#saveSampleName", "My iPad")
    page.press("#saveSampleName", "Enter")

    assert saved_options(page) == ["My iPad"]
    labels = page.eval_on_selector_all("#samplePreset > *", "els => els.map(e => e.label || e.textContent)")
    assert labels[-2:] == ["Saved in this browser", "Custom (edit the values under Sample device)"]
    assert page.input_value("#samplePreset") == "saved-0"
    assert page.inner_text("#savedSampleStatus").startswith('✓ Saved "My iPad".')
    page.wait_for_function(
        "document.querySelector('#previewStatus').textContent.includes('My iPad (Chief')")
    assert page.inner_text("#savedSampleList").count("My iPad") == 1


def test_a_saved_device_survives_a_reload_and_previews_its_values(designer):
    page = designer
    type_my_ipad(page)
    save_as(page, "My iPad")
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    assert saved_options(page) == ["My iPad"]
    assert page.input_value("#sample-device_name") == "Front Desk iPhone"  # built-in first, as before
    with page.expect_request(lambda r: r.url.endswith("/api/template/preview")) as info:
        page.select_option("#samplePreset", "saved-0")
    assert info.value.post_data_json["values"]["asset_tag"] == "IT-0001"
    assert page.input_value("#sample-device_name") == "Chief's iPad"


def test_saving_the_same_name_again_updates_it(designer):
    page = designer
    type_my_ipad(page)
    save_as(page, "My iPad")
    page.fill("#sample-asset_tag", "IT-0002")
    page.click("#saveSample")
    assert page.input_value("#saveSampleName") == "Chief's iPad"
    page.fill("#saveSampleName", "My iPad")
    page.click("#saveSampleForm button[type=submit]")
    assert saved_options(page) == ["My iPad"]
    assert page.inner_text("#savedSampleStatus").startswith('✓ Updated "My iPad".')
    stored = json.loads(page.evaluate(f"localStorage.getItem('{KEY}')"))
    assert stored[0]["values"]["asset_tag"] == "IT-0002"


def test_an_empty_name_is_not_saved(designer):
    page = designer
    save_as(page, "   ")
    assert saved_options(page) == []
    assert page.inner_text("#savedSampleStatus") == "Not saved: give the device a name."
    page.click("#saveSampleCancel")
    assert not page.is_visible("#saveSampleForm")
    assert page.is_visible("#saveSample")


def test_rename_and_remove_with_undo(designer):
    page = designer
    type_my_ipad(page)
    save_as(page, "My iPad")
    page.fill("#sample-device_name", "Lobby Kiosk With A Very Long Name")
    save_as(page, "Kiosk")
    assert saved_options(page) == ["My iPad", "Kiosk"]

    page.click('[aria-label="Rename My iPad"]')
    page.fill('[aria-label="New name for My iPad"]', "Test iPad")
    page.press('[aria-label="New name for My iPad"]', "Enter")
    assert saved_options(page) == ["Test iPad", "Kiosk"]
    assert page.inner_text("#savedSampleStatus") == 'Renamed "My iPad" to "Test iPad".'
    assert page.input_value("#samplePreset") == "saved-1"  # the pick stays on Kiosk

    page.click('[aria-label="Remove Test iPad"]')
    assert saved_options(page) == ["Kiosk"]
    assert page.input_value("#samplePreset") == "saved-0"
    assert page.inner_text("#savedSampleStatus").startswith('Removed "Test iPad". It can be restored for 30 days.')
    page.click('[aria-label="Undo removing Test iPad"]')
    assert saved_options(page) == ["Test iPad", "Kiosk"]
    assert page.input_value("#samplePreset") == "saved-1"

    page.click('[aria-label="Remove Kiosk"]')
    page.click('[aria-label="Remove Test iPad"]')
    assert saved_options(page) == []
    assert page.locator("#samplePreset optgroup").count() == 0
    assert page.input_value("#samplePreset") == "custom"
    assert page.evaluate(f"localStorage.getItem('{KEY}')") is None
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    assert saved_options(page) == []


def test_saved_values_stay_out_of_the_draft_and_the_download(designer):
    page = designer
    type_my_ipad(page)
    save_as(page, "My iPad")
    draft = page.evaluate("localStorage.getItem('ewok-draft:' + (JSON.parse(sessionStorage.getItem('ewok-draft-tab')) || {}).id)") or ""
    assert "IT-0001" not in draft and "My iPad" not in draft
    with page.expect_download() as info:
        page.click("#downloadPackage")
    package = open(info.value.path()).read()
    assert "IT-0001" not in package and "My iPad" not in package


def test_blocked_storage_says_not_saved(designer):
    page = designer
    page.evaluate("() => { Storage.prototype.setItem = () => { throw new Error('blocked'); }; }")
    save_as(page, "My iPad")
    assert saved_options(page) == []
    assert page.inner_text("#savedSampleStatus") == (
        "Not saved: this browser does not allow EWOK to keep it.")


def test_the_saved_list_fits_a_phone(designer):
    page = designer
    page.set_viewport_size({"width": 390, "height": 844})
    page.fill("#sample-device_name", "Lobby Kiosk With A Very Long Device Name For Testing")
    save_as(page, "Lobby kiosk with a long name")
    row = page.locator("#savedSampleList li").bounding_box()
    assert row["x"] >= 0 and row["x"] + row["width"] <= 390
    assert page.evaluate("document.documentElement.scrollWidth") <= 390


# ── Removed devices wait 30 days ───────────────────────

GONE = "ewok-sample-devices-removed"
DAY = 24 * 3600 * 1000


def stored(page, key=KEY):
    return page.evaluate("(key) => JSON.parse(localStorage.getItem(key) || '[]')", key)


def saved_three(page):
    for name in ("Lobby", "Kiosk", "Ward"):
        page.fill("#sample-device_name", f"{name} iPad")
        page.fill("#sample-asset_tag", f"IT-{name}")
        save_as(page, name)


def reload(page):
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")


def removed_open(page):
    page.evaluate("document.querySelector('#valuesSection').open = true")
    page.click("#samplesRemoved > summary")


def put_removed(page, *entries):
    """Removed devices by (name, days ago); None is one with no date."""
    page.evaluate("""([key, entries]) => localStorage.setItem(key, JSON.stringify(entries.map(([name, days], i) => ({
      n: i + 1, name, values: { device_name: name }, ...(days === null ? {} : { removedAt: Date.now() - days * 864e5 }) }))))""",
                  [GONE, entries])


@pytest.mark.parametrize("first, second", [("Lobby", "Kiosk"), ("Kiosk", "Lobby")])
def test_two_removed_devices_come_back_after_a_reload_as_they_were(designer, first, second):
    page = designer
    saved_three(page)
    before = stored(page)
    page.click('[aria-label="Remove Lobby"]')
    page.click('[aria-label="Remove Kiosk"]')
    reload(page)
    assert saved_options(page) == ["Ward"]
    removed_open(page)
    assert page.inner_text("#samplesRemovedCount") == "2"
    assert "Goes for good" in page.inner_text("#samplesRemovedList")
    page.click(f'[aria-label="Restore {first}"]')
    assert page.inner_text("#savedSampleStatus") == f'Restored "{first}".'
    page.click(f'[aria-label="Restore {second}"]')
    assert saved_options(page) == ["Lobby", "Kiosk", "Ward"]
    assert stored(page) == before
    assert page.is_hidden("#samplesRemoved")
    assert page.evaluate(f"localStorage.getItem('{GONE}')") is None


def test_devices_saved_by_an_older_ewok_keep_their_order(designer):
    page = designer
    page.evaluate("(key) => localStorage.setItem(key, JSON.stringify(['A', 'B', 'C'].map((name) => ({ name, values: { device_name: name } }))))", KEY)
    reload(page)
    page.evaluate("document.querySelector('#valuesSection').open = true")
    page.click('[aria-label="Remove A"]')
    page.click('[aria-label="Remove B"]')
    reload(page)
    removed_open(page)
    page.click('[aria-label="Restore A"]')
    page.click('[aria-label="Restore B"]')
    assert saved_options(page) == ["A", "B", "C"]


def test_delete_forever_asks_first(designer):
    page = designer
    saved_three(page)
    page.click('[aria-label="Remove Kiosk"]')
    page.click("#samplesRemoved > summary")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.click('[aria-label="Delete Kiosk forever"]')
    assert asked == ["Delete Kiosk forever? It can't be brought back."]
    assert [d["name"] for d in stored(page, GONE)] == ["Kiosk"]
    page.once("dialog", lambda d: d.accept())
    page.click('[aria-label="Delete Kiosk forever"]')
    assert page.inner_text("#savedSampleStatus") == 'Deleted "Kiosk" forever.'
    assert stored(page, GONE) == []
    assert page.is_hidden("#samplesRemoved")


def test_a_device_goes_after_30_days_and_one_with_no_date_stays(designer):
    page = designer
    put_removed(page, ("Day 29", 29), ("Day 31", 31), ("No date", None))
    reload(page)
    assert [d["name"] for d in stored(page, GONE)] == ["Day 29", "No date"]
    removed_open(page)
    assert "Kept until you delete it" in page.inner_text("#samplesRemovedList")


def test_a_clock_that_jumped_ahead_removes_no_device(designer):
    page = designer
    saved_three(page)
    page.click('[aria-label="Remove Kiosk"]')
    page.evaluate("{ const real = Date.now; Date.now = () => real() + 400 * 864e5; }")
    page.click('[aria-label="Remove Ward"]')
    assert {d["name"] for d in stored(page, GONE)} == {"Kiosk", "Ward"}


def test_a_name_in_use_again_is_not_written_over(designer):
    page = designer
    saved_three(page)
    page.click('[aria-label="Remove Kiosk"]')
    page.fill("#sample-asset_tag", "IT-NEW")
    save_as(page, "Kiosk")
    page.click("#samplesRemoved > summary")
    page.click('[aria-label="Restore Kiosk"]')
    assert page.inner_text("#savedSampleStatus") == (
        'Not restored: "Kiosk" is the name of another saved device. Rename that one first.')
    assert saved_options(page) == ["Lobby", "Ward", "Kiosk"]
    page.click('[aria-label="Rename Kiosk"]')
    page.fill('[aria-label="New name for Kiosk"]', "New kiosk")
    page.press('[aria-label="New name for Kiosk"]', "Enter")
    page.click('[aria-label="Restore Kiosk"]')
    assert saved_options(page) == ["Lobby", "Kiosk", "Ward", "New kiosk"]


def test_a_full_list_takes_no_device_back(designer):
    page = designer
    page.evaluate("""(key) => localStorage.setItem(key, JSON.stringify(Array.from({ length: 30 }, (_, i) => (
      { n: i + 2, name: 'iPad ' + i, values: {} }))))""", KEY)
    put_removed(page, ("Lobby", 1))
    reload(page)
    removed_open(page)
    page.click('[aria-label="Restore Lobby"]')
    assert page.inner_text("#savedSampleStatus") == (
        "Not restored: 30 devices are saved already. Remove one first.")
    assert [d["name"] for d in stored(page, GONE)] == ["Lobby"]


def test_blocked_storage_removes_nothing(designer):
    page = designer
    saved_three(page)
    page.evaluate("() => { Storage.prototype.setItem = () => { throw new Error('blocked'); }; }")
    page.click('[aria-label="Remove Kiosk"]')
    assert page.inner_text("#savedSampleStatus").startswith("Not removed:")
    assert saved_options(page) == ["Lobby", "Kiosk", "Ward"]
    assert len(stored(page)) == 3


def test_another_tab_shows_what_was_removed_and_saved(designer):
    page = designer
    saved_three(page)
    other = page.context.new_page()
    other.goto("/template")
    other.wait_for_selector("#previewImage:not([hidden])")
    other.select_option("#samplePreset", "saved-2")
    page.click('[aria-label="Remove Lobby"]')
    other.wait_for_function("document.querySelector('#samplesRemovedCount').textContent === '1'")
    assert saved_options(other) == ["Kiosk", "Ward"]
    assert other.input_value("#samplePreset") == "saved-1"  # still on Ward


def test_the_keyboard_keeps_its_place(designer):
    page = designer
    saved_three(page)
    label = "document.activeElement.getAttribute('aria-label')"
    page.focus('[aria-label="Remove Kiosk"]')
    page.keyboard.press("Enter")
    assert page.evaluate(label) == "Undo removing Kiosk"
    page.click("#samplesRemoved > summary")
    page.focus('[aria-label="Restore Kiosk"]')
    page.keyboard.press("Enter")
    assert page.evaluate(label) == "Rename Kiosk"
