"""Template designer: a colour with transparency (#RRGGBBAA) from an opened
template keeps it. All 8 digits show beside the swatch with the opacity in
words, and picking or typing another RGB leaves the alpha as it was."""

import json

import pytest

from tests.browser.test_template_hex_colors import AXE, hex_of, ready

VARIANT = "#variantList input[type='color']"


def template():
    box = {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.1}
    return {
        "schema_version": 1, "canvas": {"width": 400, "height": 800}, "background": {"color": "#0B254580"},
        "layers": [
            {"type": "text", "box": box, "text": "Lobby", "size": 0.04, "color": "#FFFFFF80"},
            {"type": "text", "box": {**box, "y": 0.3}, "text": "Solid", "size": 0.04, "color": "#FFFFFF"},
            {"type": "qr", "box": {"x": 0.1, "y": 0.5, "w": 0.4, "h": 0.2}, "data": "x",
             "color": "#000000E6", "background": "#FFFFFFCC"},
            {"type": "panel", "box": {**box, "y": 0.8}, "color": "#00000040"},
        ],
        "roles": {"attribute": "Role",
                  "variants": {"lobby": {"background": {"color": "#33669980"}}}},
    }


def open_template(page, design=None):
    ready(page)
    page.on("dialog", lambda d: d.accept())
    package = {"kind": "brander-template", "format": 1, "name": "Glass",
               "template": design or template(), "assets": {}}
    page.set_input_files("#openTemplate", files=[
        {"name": "glass.brander.json", "mimeType": "application/json", "buffer": json.dumps(package).encode()}])
    page.wait_for_function("document.querySelector('#ioStatus').textContent.startsWith('Opened glass')")


def select_layer(page, number):
    page.click(f"#layerList > li:nth-child({number}) .layer-select")


def pick(page, swatch, color):
    """What the browser's colour picker does: RGB only, then input and change."""
    page.locator(swatch).first.evaluate("""(e, color) => { e.value = color;
      e.dispatchEvent(new Event('input', { bubbles: true }));
      e.dispatchEvent(new Event('change', { bubbles: true })); }""", color)


def previewed(page, act):
    """The template the next preview sends after act()."""
    with page.expect_request(lambda r: r.url.endswith("/api/template/preview")) as sent:
        act()
    return json.loads(sent.value.post_data)["template"]


def test_an_opened_text_colour_shows_all_8_digits_and_a_pick_keeps_its_alpha(page):
    open_template(page)
    select_layer(page, 1)
    assert hex_of(page, "#propColor").input_value() == "#FFFFFF80"
    sent = previewed(page, lambda: pick(page, "#propColor", "#ffaa00"))
    assert sent["layers"][0]["color"] == "#FFAA0080"
    assert hex_of(page, "#propColor").input_value() == "#FFAA0080"


def test_typing_6_digits_keeps_the_alpha_and_8_digits_set_it(page):
    open_template(page)
    select_layer(page, 1)
    field = hex_of(page, "#propColor")
    sent = previewed(page, lambda: field.fill("#336699"))
    assert sent["layers"][0]["color"] == "#33669980"
    field.press("Enter")
    assert field.input_value() == "#33669980"  # the kept alpha is shown, not silent

    sent = previewed(page, lambda: field.fill("#33669940"))
    assert sent["layers"][0]["color"] == "#33669940"
    sent = previewed(page, lambda: field.fill("#336699ff"))
    assert sent["layers"][0]["color"] == "#336699"  # solid again
    field.press("Enter")
    assert field.input_value() == "#336699"


def test_the_opacity_is_said_in_words_only_when_there_is_some(page):
    open_template(page)
    select_layer(page, 1)
    note = page.locator(".color-field", has=page.locator("#propColor")).locator(".color-hex-note")
    assert note.inner_text().startswith("50% opacity")
    assert note.get_attribute("id") in hex_of(page, "#propColor").get_attribute("aria-describedby").split()
    select_layer(page, 2)
    assert hex_of(page, "#propColor").input_value() == "#FFFFFF"  # no alpha left over from layer 1
    assert note.inner_text() == ""


@pytest.mark.parametrize("layer, swatch, key, shown, kept", [
    (3, "#propQrColor", "color", "#000000E6", "#112233E6"),
    (3, "#propQrBg", "background", "#FFFFFFCC", "#112233CC"),
    (4, "#propPanelColor", "color", "#00000040", "#11223340"),
])
def test_qr_and_panel_colours_keep_their_alpha(page, layer, swatch, key, shown, kept):
    open_template(page)
    select_layer(page, layer)
    assert hex_of(page, swatch).input_value() == shown
    sent = previewed(page, lambda: pick(page, swatch, "#112233"))
    assert sent["layers"][layer - 1][key] == kept


def test_the_background_colour_keeps_its_alpha(page):
    open_template(page)
    assert hex_of(page, "#bgColor").input_value() == "#0B254580"
    sent = previewed(page, lambda: pick(page, "#bgColor", "#112233"))
    assert sent["background"] == {"color": "#11223380"}


def test_a_role_background_keeps_its_alpha(page):
    open_template(page)
    if not page.locator(VARIANT).first.is_visible():
        page.click("#rolesSection > summary")
    assert hex_of(page, VARIANT).first.input_value() == "#33669980"
    sent = previewed(page, lambda: pick(page, VARIANT, "#112233"))
    assert sent["roles"]["variants"]["lobby"]["background"] == {"color": "#11223380"}


def test_undo_brings_back_the_old_alpha(page):
    open_template(page)
    select_layer(page, 1)
    field = hex_of(page, "#propColor")
    page.wait_for_timeout(400)  # Open is a history step of its own
    previewed(page, lambda: field.fill("#FFFFFF40"))
    page.wait_for_timeout(400)  # one history step
    page.click("#undoButton")
    select_layer(page, 1)
    assert field.input_value() == "#FFFFFF80"


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("dark", [False, True])
def test_8_digits_fit_and_pass_axe(page, width, dark):
    page.set_viewport_size({"width": width, "height": 900})
    page.emulate_media(color_scheme="dark" if dark else "light")
    open_template(page)
    for layer, swatches in ((1, ["#bgColor", "#propColor"]), (3, ["#propQrColor", "#propQrBg"]),
                            (4, ["#propPanelColor"])):
        select_layer(page, layer)
        for swatch in swatches:
            field = hex_of(page, swatch)
            assert field.evaluate("e => e.scrollWidth <= e.clientWidth"), swatch  # never clipped
            box = field.bounding_box()
            assert box["x"] + box["width"] <= width, swatch
    assert page.evaluate("document.documentElement.scrollWidth") == width
    page.add_script_tag(content=AXE)
    result = page.evaluate("""() => axe.run(
      { include: [...document.querySelectorAll('.color-field')].filter((e) => e.offsetParent) },
      { runOnly: ['wcag2a', 'wcag2aa'] })""")
    assert [(v["id"], [n["target"] for n in v["nodes"]]) for v in result["violations"]] == []
