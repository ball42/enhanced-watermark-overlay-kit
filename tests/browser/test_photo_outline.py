"""Photo editor's document outline: the title and intro sit inside the main
landmark, and the headings go h1 then h2 without skipping a level, so screen
reader landmark and heading navigation reach every part of the page."""

from importlib import resources

import pytest

from .test_photo_live import upload

AXE = resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()

RULES = ["region", "heading-order", "landmark-one-main", "page-has-heading-one"]

# Each heading's level, in page order, read the way a screen reader lists them.
LEVELS = "() => [...document.querySelectorAll('h1,h2,h3,h4,h5,h6')].map((h) => +h.tagName[1])"


@pytest.mark.parametrize("dark", [False, True])
def test_axe_finds_no_landmark_or_heading_order_problem(page, tmp_path, dark):
    page.set_viewport_size({"width": 390, "height": 844})
    upload(page, tmp_path)
    if dark:
        page.click(".ewok-theme-toggle")
    page.add_script_tag(content=AXE)
    found = page.evaluate(
        "async (rules) => (await axe.run(document, {runOnly: rules}))"
        ".violations.map((v) => v.id + ': ' + v.nodes.map((n) => n.target).join(' '))",
        RULES)
    assert found == []


def test_title_and_intro_are_inside_main(page):
    page.goto("/")
    assert page.evaluate("document.querySelectorAll('main').length") == 1
    assert page.evaluate("!!document.querySelector('main h1')")
    assert page.evaluate("!!document.querySelector('main .page-intro p')")


def test_headings_never_skip_a_level(page, tmp_path):
    upload(page, tmp_path)
    levels = page.evaluate(LEVELS)
    assert levels[0] == 1
    assert all(b - a <= 1 for a, b in zip(levels, levels[1:])), levels
