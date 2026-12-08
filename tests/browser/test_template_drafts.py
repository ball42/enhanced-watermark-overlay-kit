"""Template designer in a browser: Open asks before it replaces an edited design."""

import json

ASK = "Start a new template? The current design is not saved unless you downloaded it."
TAB_DRAFT = "JSON.parse(localStorage.getItem('ewok-template-draft') || 'null')"
OPENED = {"schema_version": 1, "name": "Opened", "canvas": {"width": 1290, "height": 2796},
          "background": {"color": "#112233"},
          "layers": [{"type": "text", "text": "Opened", "box": {"x": 0.1, "y": 0.6, "w": 0.8, "h": 0.05},
                      "size": 0.028, "color": "#FFFFFF"}]}


def layer_count(page):
    return page.locator("#layerList > li").count()


def open_designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")


def add_text_layer(page):
    before = layer_count(page)
    page.click('[data-add="text"]')
    page.wait_for_function(f"document.querySelectorAll('#layerList > li').length > {before}")


def rename(page, name):
    page.fill("#tplName", name)
    page.wait_for_function(f"({TAB_DRAFT} || {{template: {{}}}}).template.name === {json.dumps(name)}")


def open_file(page):
    page.set_input_files("#openTemplate", files=[
        {"name": "opened.json", "mimeType": "application/json", "buffer": json.dumps(OPENED).encode()}])


def status(page):
    return page.inner_text("#ioStatus")


# ── Open asks first ────────────────────────────────────

def test_open_over_an_edited_design_asks_and_cancel_changes_nothing(page):
    open_designer(page)
    add_text_layer(page)
    rename(page, "Lobby")
    stored = page.evaluate("JSON.stringify(localStorage)")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    open_file(page)
    page.wait_for_timeout(800)  # past the import and a preview, had Open gone ahead
    assert asked == [ASK]
    assert page.input_value("#tplName") == "Lobby"
    assert layer_count(page) == 3
    assert page.evaluate("JSON.stringify(localStorage)") == stored


def test_open_over_an_edited_design_goes_ahead_after_ok(page):
    open_designer(page)
    rename(page, "Lobby")
    page.once("dialog", lambda d: d.accept())
    open_file(page)
    page.wait_for_function("document.querySelector('#ioStatus').textContent.startsWith('Opened opened.json.')")
    assert page.input_value("#tplName") == "Opened"


def test_an_untouched_template_opens_without_asking(page):
    open_designer(page)
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    open_file(page)
    page.wait_for_function("document.querySelector('#ioStatus').textContent.startsWith('Opened opened.json.')")
    assert asked == []
    assert page.input_value("#tplName") == "Opened"
