"""Template designer in a browser: the red-green colour-blind view redraws the
preview (and only the preview), and a warning names roles it would hide."""

import io
import json

import pytest
from PIL import Image

from utils import color_vision as cv

RED, GREEN = (198, 40, 40), (46, 125, 50)


def design(text="{{device_name}}"):
    return {
        "schema_version": 1, "name": "Two roles", "canvas": {"width": 1290, "height": 2796},
        "background": {"color": "#C62828"},
        "layers": [{"type": "text", "text": text, "box": {"x": 0.1, "y": 0.8, "w": 0.8, "h": 0.05},
                    "size": 0.028, "color": "#FFFFFF"}],
        "roles": {"variants": {"nursestation": {"background": {"color": "#C62828"}, "values": {"title": "Nurses"}},
                               "lobby": {"background": {"color": "#2E7D32"}, "values": {"title": "Lobby"}}},
                  "empty": {}, "default": {}},
    }


def open_designer(page, tpl=None):
    draft = json.dumps({"template": tpl or design(), "roleLabels": {"nursestation": "Nurse Station", "lobby": "Lobby"}})
    page.add_init_script("if (!localStorage.getItem('ewok-drafts')) "
                         f"localStorage.setItem('ewok-template-draft', {json.dumps(draft)});")
    page.goto("/template")
    page.wait_for_function("document.querySelector('#previewImage').naturalWidth === 1290")


def seen(page, sel, at=(0.5, 0.5)):
    """The colour on the screen at a point of an element."""
    page.locator(sel).first.scroll_into_view_if_needed()
    img = Image.open(io.BytesIO(page.locator(sel).first.screenshot())).convert("RGB")
    return img.getpixel((int(img.width * at[0]), int(img.height * at[1])))


def close(a, b):
    return all(abs(x - y) <= 4 for x, y in zip(a, b))


@pytest.mark.parametrize("kind", ["deutan", "protan"])
def test_the_switch_redraws_the_preview_that_way(page, kind):
    open_designer(page)
    assert close(seen(page, "#previewImage", (0.5, 0.3)), RED)
    assert page.locator("#cvdNote").is_hidden()
    page.click(f'[data-cvd-pick="{kind}"]')
    assert close(seen(page, "#previewImage", (0.5, 0.3)), cv.simulate(RED, kind))
    note = page.text_content("#cvdNote")
    assert "About how it looks" in note and cv.KINDS[kind]["name"] in note and "Machado" in note
    assert page.get_attribute(f'[data-cvd-pick="{kind}"]', "aria-pressed") == "true"
    page.click('[data-cvd-pick="off"]')
    assert close(seen(page, "#previewImage", (0.5, 0.3)), RED)
    assert page.locator("#cvdNote").is_hidden()


def test_it_covers_the_device_drawing_the_role_renders_and_the_grid(page):
    open_designer(page)
    page.click('[data-cvd-pick="deutan"]')
    page.click('[data-view="device"]')
    assert close(seen(page, ".tpl-mock-wall", (0.5, 0.5)), cv.simulate(RED, "deutan"))
    page.click("#tabStress")
    page.check("#stressToggle")
    page.wait_for_selector("#stressRenders figure:has(figcaption:text-is('Role: Lobby')) img")
    assert close(seen(page, "#stressRenders figure:has(figcaption:text-is('Role: Lobby')) img", (0.5, 0.3)),
                 cv.simulate(GREEN, "deutan"))
    page.click("#tabDevices")
    assert close(seen(page, "#deviceGrid .tpl-screen", (0.5, 0.5)), cv.simulate(RED, "deutan"))


def test_it_never_changes_the_template_or_a_download(page):
    open_designer(page)
    before = page.evaluate("Object.entries(localStorage).filter(([k]) => /^ewok-draft:/.test(k)).map(([, v]) => JSON.parse(v).template)")
    src = page.get_attribute("#previewImage", "src")
    page.click('[data-cvd-pick="protan"]')
    page.wait_for_timeout(500)
    assert page.get_attribute("#previewImage", "src") == src  # no new render either
    after = page.evaluate("Object.entries(localStorage).filter(([k]) => /^ewok-draft:/.test(k)).map(([, v]) => JSON.parse(v).template)")
    assert after == before
    with page.expect_download() as got:
        page.click("#downloadPreview")
    with Image.open(got.value.path()) as img:
        assert img.convert("RGB").getpixel((645, 600)) == RED


def test_two_roles_that_differ_only_by_colour_are_named_as_typed(page):
    open_designer(page)
    warning = page.locator("#warningList li", has_text="red-green")
    warning.wait_for()
    assert "'Nurse Station' and 'Lobby' look alike" in warning.text_content()
    see = warning.locator("button", has_text="See it that way")
    see.click()
    assert page.get_attribute('[data-cvd-pick="deutan"]', "aria-pressed") == "true"


def test_the_same_roles_with_a_word_on_each_get_none(page):
    open_designer(page, design("{{role.title}}"))
    page.wait_for_function("document.querySelector('#previewStatus').textContent.startsWith('Rendered')")
    assert page.locator("#warningList li", has_text="red-green").count() == 0
