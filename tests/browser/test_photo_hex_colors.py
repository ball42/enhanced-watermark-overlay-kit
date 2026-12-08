"""Photo editor: every colour shows its hex as text beside the swatch, takes
a typed hex, keeps both in step, and says in words what is wrong with a bad
entry. Hue alone can't tell a dark navy from a dark green for a red-green
colour-blind user, and a brand guide gives colours as hex."""

import json
from importlib import resources

from .test_photo_live import upload

AXE = resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()

STATIC = {
    "#backgroundColor": "#FFFFFF",
    "#gradientStart": "#FFFFFF",
    "#gradientEnd": "#000000",
    "#patternColor1": "#FFFFFF",
    "#patternColor2": "#E0E0E0",
    "#watermarkColor": "#FFFFFF",
}


def hex_of(page, swatch):
    """The hex text field paired with a swatch."""
    return page.locator(f"{swatch} + input.color-hex")


def error_of(page, swatch):
    return page.locator(f".color-field:has({swatch}) .color-hex-error")


def open_sections(page, *sections):
    for section in sections:
        page.click(f'[data-section="{section}"]')


def sent(request):
    return json.loads(request.post_data)


def is_process(request):
    return request.url.endswith("/api/process") and request.method == "POST"


def show_all_backgrounds(page):
    """Every background colour field visible at once, to read them all."""
    page.evaluate("() => document.querySelectorAll('#backgroundOptions, .bg-options')"
                  ".forEach(e => { e.style.display = 'block'; })")


def test_every_colour_shows_its_hex(page, tmp_path):
    upload(page, tmp_path)
    open_sections(page, "backgroundSection", "watermarkSection", "textSection")
    show_all_backgrounds(page)
    for swatch, initial in STATIC.items():
        field = hex_of(page, swatch)
        assert field.is_visible(), swatch
        assert field.input_value() == initial, swatch
        assert field.get_attribute("aria-label").endswith(", hex"), swatch
    page.click('[data-action="add-text"]')
    page.select_option(".text-effect", "shadow")  # shows the effect colour
    for swatch, initial in ((".overlay-color", "#FFFFFF"), (".effect-color", "#000000")):
        field = hex_of(page, swatch)
        assert field.is_visible(), swatch
        assert field.input_value() == initial, swatch
    assert hex_of(page, ".overlay-color").get_attribute("aria-label") == "Text 1 color, hex"


def test_typing_a_hex_into_the_watermark_colour_sets_the_swatch_and_the_render(page, tmp_path):
    upload(page, tmp_path)
    open_sections(page, "watermarkSection")
    page.fill("#watermarkText", "Proof")
    field = hex_of(page, "#watermarkColor")
    field.click()
    field.press("ControlOrMeta+a")
    with page.expect_request(lambda r: is_process(r)
                             and (sent(r).get("watermark") or {}).get("color") == "#336699"):
        field.type("#336699")
    assert page.input_value("#watermarkColor") == "#336699"
    assert error_of(page, "#watermarkColor").inner_text() == ""
    assert field.get_attribute("aria-invalid") != "true"


def test_picking_on_the_swatch_updates_the_text(page, tmp_path):
    upload(page, tmp_path)
    page.evaluate("""() => { const c = document.querySelector('#watermarkColor');
      c.value = '#abcdef'; c.dispatchEvent(new Event('input', { bubbles: true })); }""")
    assert hex_of(page, "#watermarkColor").input_value() == "#ABCDEF"


def test_a_short_hex_is_spelled_out_when_committed(page, tmp_path):
    upload(page, tmp_path)
    open_sections(page, "watermarkSection")
    field = hex_of(page, "#watermarkColor")
    field.fill("369")
    field.press("Enter")
    assert field.input_value() == "#336699"
    assert page.input_value("#watermarkColor") == "#336699"


def test_a_bad_entry_is_explained_in_words_and_keeps_the_colour(page, tmp_path):
    upload(page, tmp_path)
    open_sections(page, "watermarkSection")
    field = hex_of(page, "#watermarkColor")
    for typed, says in (("#12345", "has 5 hex digits"), ("#GG0000", '"G" is not a hex digit'),
                        ("", "Type a color"), ("#11223344", "Transparency is not set here")):
        field.fill(typed)
        field.press("Enter")
        message = error_of(page, "#watermarkColor").inner_text()
        assert message.startswith("Error:"), typed
        assert says in message, typed
        assert "Still using #FFFFFF" in message, typed
        assert field.get_attribute("aria-invalid") == "true", typed
        assert page.input_value("#watermarkColor") == "#ffffff", typed
    field.fill("#0B2545")
    field.press("Enter")
    assert error_of(page, "#watermarkColor").inner_text() == ""
    assert field.get_attribute("aria-invalid") is None


def test_a_text_overlay_colour_reaches_the_render(page, tmp_path):
    upload(page, tmp_path)
    open_sections(page, "textSection")
    page.click('[data-action="add-text"]')
    page.fill(".overlay-text", "Hello")
    field = hex_of(page, ".overlay-color")
    with page.expect_request(lambda r: is_process(r)
                             and [o.get("color") for o in sent(r).get("text_overlays", [])] == ["#ff8800"]):
        field.fill("#FF8800")
    assert page.input_value(".overlay-color") == "#ff8800"


def test_reset_puts_the_default_hex_back(page, tmp_path):
    upload(page, tmp_path)
    open_sections(page, "watermarkSection")
    field = hex_of(page, "#watermarkColor")
    field.fill("#123")
    field.press("Enter")
    page.on("dialog", lambda d: d.accept())
    page.click("#resetBtn")
    assert field.input_value() == "#FFFFFF"
    assert page.input_value("#watermarkColor") == "#ffffff"


def test_colour_fields_pass_axe_with_an_error_showing(page, tmp_path):
    upload(page, tmp_path)
    open_sections(page, "backgroundSection", "watermarkSection")
    field = hex_of(page, "#watermarkColor")
    field.fill("#12")
    field.press("Enter")
    for theme in ("light", "dark"):
        page.evaluate("t => document.documentElement.classList.toggle('dark', t === 'dark')", theme)
        # axe reads colours mid-transition as faded: let sections and theme settle.
        page.wait_for_function("document.getAnimations().every(a => a.playState !== 'running')")
        page.wait_for_timeout(400)
        page.add_script_tag(content=AXE)
        found = page.evaluate(
            "async () => (await axe.run('.controls-grid', {"
            "runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa']}})).violations"
            ".map(v => v.id + ': ' + v.nodes.map(n => n.target.join(' ')).join(', '))")
        assert found == [], theme
