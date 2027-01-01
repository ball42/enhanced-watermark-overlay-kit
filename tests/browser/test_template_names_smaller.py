"""Template designer in a browser: the name-length strip says when a name that
fits still prints smaller than the size set for it (EWOK-216)."""

import json
import re

import pytest

NAME = "Library Cart Twelve Spare iPad Number 04"  # 40 characters, made up
SMALLER = re.compile(r"↓ (\d+) names? prints? smaller than the set size: (\d+) px at the smallest, not (\d+) px")


def load(page, names):
    csv = "device_name\r\n" + "".join(f"{n}\r\n" for n in names)
    page.set_input_files("#fleetFile", {"name": "fleet.csv", "mimeType": "text/csv", "buffer": csv.encode()})
    page.wait_for_function(f"document.querySelectorAll('#fleetSheet .tpl-fleet-pick').length === {len(names)}"
                           " && document.querySelector('#fleetRecheck').disabled === false")


@pytest.fixture()
def designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    return page


def test_a_40_character_name_that_prints_smaller_is_said_in_words(designer):
    page = designer
    assert len(NAME) == 40
    load(page, ["Lab iPad", NAME])
    said = page.text_content("#fleetNamesSay")
    assert "Every name fits. The longest is 40 characters." in said  # not a warning
    count, px, of = map(int, SMALLER.search(said).groups())
    assert (count, of) == (1, 78)  # 0.028 of 2796 px
    assert 39 <= px < 78
    assert page.locator(".tpl-fleet-mark.is-shrank").count() == 0
    titles = [m.get_attribute("title") for m in page.locator(".tpl-fleet-mark").all()]
    assert titles[0].endswith("✓ fits")
    assert titles[1].endswith(f"✓ fits, prints at {px} px, not {of} px")


def test_names_at_the_set_size_say_nothing_more(designer):
    load(designer, ["Lab iPad", "Front Desk iPhone"])
    assert designer.text_content("#fleetNamesSay") == "Every name fits. The longest is 17 characters."


def test_names_past_the_break_point_count_too(designer):
    load(designer, ["Lab iPad", NAME, "W" * 32])
    said = designer.text_content("#fleetNamesSay")
    assert "Names fit up to" in said
    assert SMALLER.search(said).group(1) == "2"


def test_another_layer_that_shrinks_is_not_a_name(designer):
    page = designer
    page.context.route("**/api/template/preview-batch", lambda route: route.fulfill(
        content_type="application/json", body=json.dumps({"readable_px": 34, "results": [
            {"label": "x", "thumb": "", "warnings": [], "kinds": [], "smallest_text": None,
             "smaller_text": [{"layer": 99, "px": 40, "set_px": 78}]}
            for _ in route.request.post_data_json["devices"]]})))
    load(page, ["Lab iPad"])
    assert "smaller" not in page.text_content("#fleetNamesSay")


def test_a_set_names_the_canvas_of_the_smallest(designer):
    page = designer
    page.context.route("**/api/template/preview-batch", lambda route: route.fulfill(
        content_type="application/json", body=json.dumps({
            "readable_px": 34, "canvases": [{"id": "a", "label": "iPhone (portrait)", "readable_px": 34},
                                            {"id": "b", "label": "iPad (square)", "readable_px": 30}],
            "results": [{"label": "x", "thumb": "", "thumb_canvas": 0, "smallest_text": None,
                         "canvases": [{"warnings": [], "kinds": []}] * 2,
                         "smaller_text": [{"layer": 0, "px": 60, "set_px": 78, "canvas": 0},
                                          {"layer": 0, "px": 41, "set_px": 70, "canvas": 1}]}
                        for _ in route.request.post_data_json["devices"]]})))
    load(page, ["Lab iPad"])
    said = page.text_content("#fleetNamesSay")
    assert "↓ 1 name prints smaller than the set size: 41 px at the smallest, not 70 px, on iPad" in said


def test_try_a_name_gives_the_set_size_beside_a_smaller_one(designer):
    page = designer
    page.fill("#fleetTry", NAME)
    page.wait_for_function("document.querySelector('#fleetTrySay').textContent.includes('fits')")
    assert re.search(r"✓ fits · 40 characters\. Prints at \d+ px, smaller than the 78 px set\.",
                     page.text_content("#fleetTrySay"))
