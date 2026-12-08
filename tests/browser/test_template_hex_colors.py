"""Template designer: every colour field shows its hex as text beside the
swatch, takes a typed hex, keeps both in step, and says in words what is
wrong with a bad entry. Hue alone can't tell a dark navy from a dark green
for a red-green colour-blind designer; a brand guide gives colours as hex."""

import json
from importlib import resources

import pytest

AXE = resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()

SWATCHES = ["#bgColor", "#propColor", "#propQrColor", "#propQrBg", "#propPanelColor"]


def ready(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.wait_for_function("!document.querySelector('.tpl-preview').classList.contains('is-stale')")


def hex_of(page, swatch):
    """The hex text field paired with a swatch."""
    return page.locator(f"{swatch} + input.tpl-hex")


def sent_background(request):
    return json.loads(request.post_data)["template"]["background"]


def test_every_colour_field_shows_its_hex(page):
    ready(page)
    assert hex_of(page, "#bgColor").input_value() == "#0B2545"
    assert hex_of(page, "#propColor").input_value() == page.eval_on_selector("#propColor", "e => e.value.toUpperCase()")
    for add, shown in ((None, SWATCHES[:2]), ("qr", SWATCHES[2:4]), ("panel", SWATCHES[4:])):
        if add:
            page.click(f"[data-add='{add}']")  # selects the new layer
        for sel in shown:
            field = hex_of(page, sel)
            assert field.is_visible(), sel
            assert field.get_attribute("aria-label"), sel
            assert field.input_value() == page.eval_on_selector(sel, "e => e.value.toUpperCase()"), sel
            assert field.input_value().startswith("#") and len(field.input_value()) == 7, sel

    # Role variant colours get one too.
    page.click("#rolesSection > summary")
    page.check("#rolesOn")
    page.locator("#variantList select").first.select_option("color")
    variant = page.locator("#variantList input[type='color']").first
    pair = page.locator("#variantList input[type='color'] + input.tpl-hex").first
    assert pair.is_visible()
    assert pair.input_value() == variant.evaluate("e => e.value.toUpperCase()")


def test_typing_a_hex_sets_the_swatch_and_the_next_preview(page):
    ready(page)
    field = hex_of(page, "#bgColor")
    field.click()
    field.press("ControlOrMeta+a")
    with page.expect_request(lambda r: r.url.endswith("/api/template/preview")
                             and sent_background(r).get("color") == "#336699"):
        field.type("#336699")
    assert page.input_value("#bgColor") == "#336699"
    assert page.locator("#bgColorRow .tpl-hex-error").inner_text() == ""
    assert field.get_attribute("aria-invalid") != "true"


def test_picking_on_the_swatch_updates_the_text(page):
    ready(page)
    page.evaluate("""() => { const c = document.querySelector('#bgColor');
      c.value = '#abcdef'; c.dispatchEvent(new Event('input', { bubbles: true })); }""")
    assert hex_of(page, "#bgColor").input_value() == "#ABCDEF"


def test_a_short_hex_is_spelled_out_when_committed(page):
    ready(page)
    field = hex_of(page, "#bgColor")
    field.fill("369")
    field.press("Enter")
    assert field.input_value() == "#336699"
    assert page.input_value("#bgColor") == "#336699"


@pytest.mark.parametrize("typed, words", [
    ("#33669", "5 hex digits"),
    ("#GG0000", "\"G\" is not a hex digit"),
    ("", "Type a color"),
    ("#33669900", "8 hex digits"),
])
def test_a_bad_entry_says_what_is_wrong_and_keeps_the_colour(page, typed, words):
    ready(page)
    field = hex_of(page, "#bgColor")
    field.fill(typed)
    field.press("Enter")
    error = page.locator("#bgColorRow .tpl-hex-error")
    assert words in error.inner_text()
    assert "#0B2545" in error.inner_text()  # what the template still uses
    assert field.get_attribute("aria-invalid") == "true"
    assert error.get_attribute("id") in field.get_attribute("aria-describedby")
    assert page.input_value("#bgColor") == "#0b2545"
    assert "Error" in page.evaluate("getComputedStyle(document.querySelector('#bgColorRow .tpl-hex-error'), '::before').content")

    field.fill("#336699")
    assert error.inner_text() == ""
    assert field.get_attribute("aria-invalid") != "true"


def test_undo_puts_the_old_hex_back_in_the_text(page):
    ready(page)
    field = hex_of(page, "#bgColor")
    field.fill("#336699")
    page.wait_for_timeout(400)  # one history step
    page.click("#undoButton")
    assert field.input_value() == "#0B2545"
    assert page.input_value("#bgColor") == "#0b2545"


def test_a_layer_colour_typed_as_hex_reaches_the_layer(page):
    ready(page)
    field = hex_of(page, "#propColor")
    with page.expect_request(lambda r: r.url.endswith("/api/template/preview")
                             and any(layer.get("color") == "#FFAA00"
                                     for layer in json.loads(r.post_data)["template"]["layers"])):
        field.fill("#ffaa00")
    assert page.input_value("#propColor") == "#ffaa00"


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("dark", [False, True])
def test_the_hex_sits_beside_its_swatch(page, width, dark):
    page.set_viewport_size({"width": width, "height": 900})
    page.emulate_media(color_scheme="dark" if dark else "light")
    ready(page)
    for sel in ("#bgColor", "#propColor"):
        swatch = page.locator(sel).bounding_box()
        text = hex_of(page, sel).bounding_box()
        assert abs(swatch["y"] - text["y"]) < 2, sel  # one line
        assert text["x"] > swatch["x"] and text["x"] + text["width"] <= width, sel
        assert text["width"] >= 70, sel  # "#0B2545" is never clipped
        assert swatch["width"] >= 44 and swatch["height"] >= 36, sel
    assert page.evaluate("document.documentElement.scrollWidth") == width


@pytest.mark.parametrize("dark", [False, True])
def test_the_hex_and_its_error_pass_axe_in_both_themes(page, dark):
    page.emulate_media(color_scheme="dark" if dark else "light")
    ready(page)
    field = hex_of(page, "#bgColor")
    field.fill("#12")
    field.press("Enter")
    page.add_script_tag(content=AXE)
    result = page.evaluate("""() => axe.run(
      { include: [...document.querySelectorAll('.tpl-color-field')].filter((e) => e.offsetParent) },
      { runOnly: ['wcag2a', 'wcag2aa'] })""")
    assert [(v["id"], [n["target"] for n in v["nodes"]]) for v in result["violations"]] == []


def test_the_keyboard_reaches_the_hex_right_after_its_swatch(page):
    ready(page)
    page.focus("#propColor")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.id") == "propColorHex"
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type("#0b2545")
    page.keyboard.press("Tab")
    assert hex_of(page, "#propColor").input_value() == "#0B2545"  # spelled out on leaving
    assert page.input_value("#propColor") == "#0b2545"
