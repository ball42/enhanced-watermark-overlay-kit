"""Template designer in a browser: "need attention" across this session's checks (EWOK-86)."""

import pytest

CSV = ("device_name,asset_tag,jss_id,location.building\r\n"
       "Lab iPad,HR-3,3,South\r\n" + "W" * 48 + ",HR-2,2,South\r\n")


@pytest.fixture()
def designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    return page


def done(page):
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.includes('Pick a device')")


def load(page):
    page.evaluate("document.querySelector('#fleetStatus').textContent = ''")
    page.set_input_files("#fleetFile", {"name": "fleet.csv", "mimeType": "text/csv", "buffer": CSV.encode()})
    done(page)


def recheck(page):
    page.evaluate("document.querySelector('#fleetStatus').textContent = ''")
    page.click("#fleetRecheck")
    done(page)


def points(page):
    return page.locator("#fleetTrendPlot circle.tpl-fleet-trend-point").count()


def test_the_line_starts_at_the_second_check_and_names_each_point(designer):
    page = designer
    load(page)
    assert page.is_hidden("#fleetTrend")  # one check is not a trend
    page.click('[aria-label="Delete layer 1"]')  # the name layer, the one that warned
    recheck(page)
    assert page.is_visible("#fleetTrend")
    assert points(page) == 2
    assert page.text_content("#fleetTrendValue") == "0 need attention"
    assert page.locator("#fleetTrendPlot circle.is-latest").count() == 1

    plot = page.locator("#fleetTrendPlot")
    assert plot.get_attribute("aria-valuetext") == "Check 2: 0 need attention"
    plot.focus()
    page.keyboard.press("ArrowLeft")
    assert plot.get_attribute("aria-valuetext") == "Check 1: 1 needs attention"
    assert page.text_content("#fleetTrendSay") == "Check 1: 1 needs attention"
    page.keyboard.press("End")
    assert page.text_content("#fleetTrendSay") == "Check 2: 0 need attention"

    box = plot.bounding_box()
    assert box["height"] >= 44
    page.mouse.move(box["x"] + 2, box["y"] + box["height"] / 2)
    assert page.text_content("#fleetTrendSay") == "Check 1: 1 needs attention"


def test_the_line_keeps_twenty_checks_and_a_new_list_starts_again(designer):
    page = designer
    load(page)
    for _ in range(21):
        recheck(page)
    assert points(page) == 20
    plot = page.locator("#fleetTrendPlot")
    plot.focus()
    page.keyboard.press("Home")
    assert plot.get_attribute("aria-valuetext") == "Check 3: 1 needs attention"
    load(page)
    assert page.is_hidden("#fleetTrend")
    recheck(page)
    assert points(page) == 2


def test_a_stopped_check_adds_no_point(designer):
    page = designer
    load(page)
    recheck(page)
    page.route("**/api/template/preview-batch", lambda r: r.abort())
    page.click("#fleetRecheck")
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.startsWith('Not checked')")
    assert points(page) == 2
