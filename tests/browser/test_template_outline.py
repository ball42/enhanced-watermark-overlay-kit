"""Template designer's document outline: the title and intro sit inside the
main landmark, and the headings go h1, h2, h3 without skipping a level, so
screen reader landmark and heading navigation reach every part of the page."""

from importlib import resources

import pytest

AXE = resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()

RULES = ["region", "heading-order", "landmark-one-main", "page-has-heading-one"]

# Each heading's level, in page order, read the way a screen reader lists them.
# The proof sheet takes the designer's place while it is open, so each of the
# two has an outline of its own, with its own h1.
LEVELS = """(sheet) => [...document.querySelectorAll('h1,h2,h3,h4,h5,h6')]
  .filter((h) => Boolean(h.closest('#proofSheet')) === sheet).map((h) => +h.tagName[1])"""


@pytest.fixture()
def designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    return page


def add_a_role(page):
    page.click("#rolesSection > summary")  # the Roles section starts collapsed
    page.check("#rolesOn")
    page.click("#addVariant")
    page.wait_for_selector("#variantList > li")


@pytest.mark.parametrize("dark", [False, True])
def test_axe_finds_no_landmark_or_heading_order_problem(page, dark):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    add_a_role(page)
    if dark:
        page.click(".ewok-theme-toggle")
    page.add_script_tag(content=AXE)
    found = page.evaluate(
        "async (rules) => (await axe.run(document, {runOnly: rules}))"
        ".violations.map((v) => v.id + ': ' + v.nodes.map((n) => n.target).join(' '))",
        RULES)
    assert found == []


def test_title_and_intro_are_inside_main(designer):
    page = designer
    assert page.evaluate("document.querySelectorAll('main').length") == 1
    assert page.evaluate("!!document.querySelector('main h1')")
    assert page.evaluate("!!document.querySelector('main .page-intro p')")


def test_headings_never_skip_a_level(designer):
    page = designer
    add_a_role(page)
    # Every heading counts, including the ones a check or a menu shows later.
    levels = page.evaluate(LEVELS, False)
    assert levels[0] == 1 and levels.count(1) == 1
    assert all(b - a <= 1 for a, b in zip(levels, levels[1:])), levels


def test_the_proof_sheet_has_an_outline_of_its_own_and_never_shows_beside_the_designer(designer):
    page = designer
    page.set_input_files("#fleetFile", {"name": "k.csv", "mimeType": "text/csv",
                                        "buffer": b"device_name,location.building\r\nA,North\r\nB,South\r\n"})
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.startsWith('Checked ')")
    shown = "() => [...document.querySelectorAll('h1')].filter((h) => h.checkVisibility()).length"
    assert page.evaluate(shown) == 1
    page.click("#fleetProof")
    assert page.evaluate(shown) == 1
    assert page.evaluate(LEVELS, True) == [1, 2, 2]
