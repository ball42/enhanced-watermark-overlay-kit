"""Both pages share one colour field: parseHex and attachHex live in
static/js/hex-field.js, loaded before each page's own script, and the
colour-field CSS is one block in style.css. Two copies let a fix reach one
page and miss the other."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "static" / "js"
CSS = ROOT / "static" / "css"


def test_the_shared_script_holds_the_parser_and_the_field():
    shared = (JS / "hex-field.js").read_text(encoding="utf-8")
    assert "function parseHex(" in shared
    assert "function attachHex(" in shared
    assert "function setSwatch(" in shared


@pytest.mark.parametrize("name", ["app.js", "template.js"])
def test_neither_page_script_keeps_its_own_copy(name):
    js = (JS / name).read_text(encoding="utf-8")
    for fn in ("parseHex", "attachHex", "setSwatch"):
        assert f"function {fn}(" not in js, f"{name} defines {fn}"
    assert "window.EwokHex" in js


@pytest.mark.parametrize("path, page_script", [("/", "js/app.js"), ("/template", "js/template.js")])
def test_each_page_loads_the_shared_script_before_its_own(client, path, page_script):
    body = re.sub(r"\?v=[0-9a-f]{12}", "", client.get(path).get_data(as_text=True))
    shared = body.index('<script src="/static/js/hex-field.js"></script>')
    assert shared < body.index(f'<script src="/static/{page_script}"></script>')


def test_one_set_of_colour_field_css_in_style_css():
    style = (CSS / "style.css").read_text(encoding="utf-8")
    template = (CSS / "template.css").read_text(encoding="utf-8")
    for cls in (".color-field", ".color-input", ".color-hex", ".color-hex-error"):
        assert cls in style, cls
    # template.css may place a field (a margin in the roles list), never style one.
    for cls in (".color-input", ".color-hex"):
        assert cls not in template, cls
    assert ".tpl-hex" not in template and ".tpl-color" not in template
