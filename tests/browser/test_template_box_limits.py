"""A typed X, Y, W or H that would leave the canvas is held at the nearest value
that fits, and the page says so in words; the preview keeps rendering."""

import pytest

from tests.browser.test_template_shelf import ready


def field(name):
    return f"[data-box={name}]"


def start(page, **box):
    ready(page)
    page.click("[data-add=panel]")
    for name, value in {"x": 0, "y": 0, "w": 0.8, "h": 0.5, **box}.items():
        page.fill(field(name), str(value))
    page.wait_for_function("!document.querySelector('#boxNote').textContent")


def layer_box(page):
    return page.evaluate("""() => { const id = JSON.parse(sessionStorage.getItem('ewok-draft-tab')).id;
      return JSON.parse(localStorage.getItem('ewok-draft:' + id)).template.layers.find((l) => l.type === 'panel').box; }""")


def type_into(page, name, value):
    with page.expect_response("**/api/template/preview") as answer:
        page.fill(field(name), value)
    assert answer.value.status == 200


def test_x_past_the_edge_still_renders_and_the_field_says_the_largest(page):
    start(page)
    type_into(page, "x", "0.3")
    assert layer_box(page) == {"x": 0.2, "y": 0, "w": 0.8, "h": 0.5}
    assert page.inner_text("#boxNote") == "X can be at most 0.2 while W is 0.8, so 0.2 is used."
    assert page.input_value(field("x")) == "0.3"  # not rewritten under the typing
    page.keyboard.press("Tab")
    assert page.input_value(field("x")) == "0.2"
    assert "at most 0.2" in page.inner_text("#boxNote")  # still there to read
    page.fill(field("x"), "0.1")
    assert page.inner_text("#boxNote") == "" and layer_box(page)["x"] == 0.1


@pytest.mark.parametrize("name, value, used, words", [
    ("y", "0.9", 0.5, "Y can be at most 0.5 while H is 0.5, so 0.5 is used."),
    ("w", "3", 1, "W can be at most 1, so 1 is used."),
    ("h", "0", 0.01, "H can't be less than 0.01, so 0.01 is used."),
    ("x", "-1", 0, "X can't be less than 0, so 0 is used."),
])
def test_each_field_is_held_inside(page, name, value, used, words):
    start(page)
    type_into(page, name, value)
    page.keyboard.press("Tab")
    assert layer_box(page)[name] == used and page.input_value(field(name)) == str(used)
    assert page.inner_text("#boxNote") == words


def test_a_wider_layer_does_not_move(page):
    start(page, x=0.15)
    type_into(page, "w", "0.9")
    assert layer_box(page) == {"x": 0.15, "y": 0, "w": 0.85, "h": 0.5}
    assert page.inner_text("#boxNote") == "W can be at most 0.85 while X is 0.15, so 0.85 is used."


def test_typing_a_small_height_says_nothing_on_the_way(page):
    start(page)
    page.fill(field("h"), "0")  # the first key of 0.05
    assert page.inner_text("#boxNote") == ""
    page.fill(field("h"), "0.05")
    page.keyboard.press("Tab")
    assert page.inner_text("#boxNote") == "" and layer_box(page)["h"] == 0.05


def test_an_emptied_field_gets_its_value_back(page):
    start(page)
    page.fill(field("w"), "")
    page.keyboard.press("Tab")
    assert page.input_value(field("w")) == "0.8"


def test_another_layer_starts_without_the_note_and_the_field_names_it(page):
    start(page)
    page.fill(field("x"), "0.3")
    assert page.get_attribute(field("x"), "aria-describedby") == "boxNote"
    page.click("[data-add=qr]")
    assert page.inner_text("#boxNote") == ""
