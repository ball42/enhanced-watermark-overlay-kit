"""The red-green colour-blind view's numbers, and the warning for two roles
whose wallpapers differ only in a colour that red-green colour blindness hides."""

import io
import json
import re

import pytest
from PIL import Image

from utils import color_vision as cv
from views import template_api

RED, GREEN, BLUE = "#C62828", "#2E7D32", "#1565C0"


def template(variants, text="{{device_name}}", **roles):
    return {"schema_version": 1, "name": "Roles", "canvas": {"width": 400, "height": 800},
            "background": {"color": "#0B2545"},
            "layers": [{"type": "text", "text": text, "box": {"x": 0.1, "y": 0.4, "w": 0.8, "h": 0.1},
                        "size": 0.04, "color": "#FFFFFF"}],
            "roles": {"variants": variants, **roles}}


def role(color=None, **values):
    out = {"values": values} if values else {}
    if color:
        out["background"] = {"color": color}
    return out


def about(tpl, values=None):
    return cv.role_warnings(tpl, values or {"device_name": "Ward 3 iPad"})


# ── The simulation ──

@pytest.mark.parametrize("kind", ["deutan", "protan"])
def test_greys_stay_as_they_are(kind):
    for level in (0, 90, 200, 255):
        assert all(abs(c - level) <= 1 for c in cv.simulate((level,) * 3, kind))


def test_red_and_green_come_close_and_blue_stays_apart():
    red, green, blue = (198, 40, 40), (46, 125, 50), (21, 101, 192)
    for kind in cv.KINDS:
        assert cv.difference(cv.simulate(red, kind), cv.simulate(green, kind)) < cv.difference(red, green) / 4
        assert cv.difference(cv.simulate(red, kind), cv.simulate(blue, kind)) > 70


def test_the_published_numbers():
    """Machado, Oliveira and Fernandes 2009, severity 1.0: each row adds up to 1."""
    assert cv.KINDS["deutan"]["matrix"][0] == (0.367322, 0.860646, -0.227968)
    assert cv.KINDS["protan"]["matrix"][0] == (0.152286, 1.052583, -0.204868)
    for kind in cv.KINDS.values():
        for row in kind["matrix"]:
            assert abs(sum(row) - 1) < 1e-5


# ── The warning ──

def test_a_red_and_a_green_role_are_named():
    found = about(template({"nurse": role(RED), "lobby": role(GREEN)}))
    assert len(found) == 1
    assert "'nurse'" in found[0] and "'lobby'" in found[0] and "red-green" in found[0]
    assert "word" in found[0] and "symbol" in found[0]


def test_a_word_or_a_glyph_on_each_ends_it():
    for a, b in (("Nurses", "Lobby"), ("▲", "●")):
        assert about(template({"nurse": role(RED, title=a), "lobby": role(GREEN, title=b)}, "{{role.title}}")) == []
    assert about(template({"nurse": role(RED), "lobby": role(GREEN)}, "{{role.name}}")) == []


def test_words_that_are_not_printed_or_are_the_same_do_not_count():
    assert len(about(template({"nurse": role(RED, title="Nurses"), "lobby": role(GREEN, title="Lobby")}))) == 1
    assert len(about(template({"nurse": role(RED, title="Staff"), "lobby": role(GREEN, title="Staff ")},
                              "{{role.title}}"))) == 1


def test_a_different_qr_code_is_not_a_word():
    tpl = template({"nurse": role(RED, code="1"), "lobby": role(GREEN, code="2")})
    tpl["layers"].append({"type": "qr", "data": "{{role.code}}", "box": {"x": 0.3, "y": 0.6, "w": 0.3, "h": 0.15}})
    assert len(about(tpl)) == 1


@pytest.mark.parametrize("a, b", [
    (RED, BLUE), (GREEN, BLUE), ("#0B2545", GREEN),  # told apart without red or green
    ("#FFFFFF", "#000000"),
    ("#0B2545", "#0D2B52"), (RED, RED),  # as close for everyone: not about colour blindness
])
def test_only_clear_cases(a, b):
    assert about(template({"nurse": role(a), "lobby": role(b)})) == []


def test_a_role_without_a_background_has_the_templates():
    tpl = template({"nurse": role(), "lobby": role(GREEN)})
    tpl["background"] = {"color": RED}
    assert len(about(tpl)) == 1


def test_no_role_and_any_other_role_count_when_they_have_a_background():
    tpl = template({"nurse": role(RED)}, empty=role(GREEN), default=role("#1B5E20"))
    found = about(tpl)
    assert any("'nurse' and no role set look" in w for w in found)
    assert any("'nurse' and any other role look" in w for w in found)
    assert about(template({"nurse": role(RED)}, empty={}, default={})) == []


def test_photos_are_left_alone():
    assert about(template({"nurse": {"background": {"asset": "ward"}}, "lobby": role(GREEN)})) == []


def test_a_picture_of_one_colour_counts_as_that_colour():
    flat = {"red": (198, 40, 40), "green": (46, 125, 50)}.get  # any other is a photo
    def pictures(a, b):
        return template({"nurse": {"background": {"asset": a}}, "lobby": {"background": {"asset": b}}})
    assert len(cv.role_warnings(pictures("red", "green"), {}, flat)) == 1
    assert cv.role_warnings(pictures("red", "red"), {}, flat) == []
    assert cv.role_warnings(pictures("red", "ward"), {}, flat) == []
    mixed = template({"nurse": {"background": {"asset": "red"}}, "lobby": role(GREEN)})
    assert len(cv.role_warnings(mixed, {}, flat)) == 1


def test_many_roles_do_not_flood_the_list():
    found = about(template({f"r{n}": role(RED if n % 2 else GREEN) for n in range(50)}))
    assert len(found) == cv.MAX_PAIRS + 1
    assert re.search(r"\b620 more pairs of roles", found[-1])


def test_no_roles_no_warning():
    tpl = template({})
    assert about(tpl) == []
    del tpl["roles"]
    assert about(tpl) == []


# ── On the preview ──

def preview(client, tpl):
    resp = client.post("/api/template/preview", json={"template": tpl, "values": {"device_name": "iPad", "role": "nurse"}})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["renders"][0]


def test_the_preview_carries_it_as_a_role_warning(client):
    render = preview(client, template({"nurse": role(RED), "lobby": role(GREEN)}))
    at = next(n for n, w in enumerate(render["warnings"]) if "red-green" in w)
    assert render["kinds"][at] == "role" and len(render["kinds"]) == len(render["warnings"])
    render = preview(client, template({"nurse": role(RED, t="Nurses"), "lobby": role(GREEN, t="Lobby")}, "{{role.t}}"))
    assert not any("red-green" in w for w in render["warnings"])


def add(client, name, image, fmt="PNG"):
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    buffer.seek(0)
    answer = client.post("/api/template/assets", data={"file": (buffer, f"{name}.{fmt.lower()}")})
    assert answer.status_code == 201, answer.get_json()


def photo(seed):
    """Blocks of many colours, as no flat picture has."""
    image = Image.new("RGB", (60, 120))
    image.putdata([((x * seed) % 256, (y * 7) % 256, (x * y * seed) % 256) for y in range(120) for x in range(60)])
    return image


def alike(client, backgrounds):
    roles = {f"r{n}": {"background": {"asset": name}} for n, name in enumerate(backgrounds)}
    return [w for w in preview(client, template(roles))["warnings"] if "red-green" in w]


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_flat_red_and_green_pictures_get_it_and_photos_do_not(client, fmt):
    add(client, "red", Image.new("RGB", (400, 800), RED), fmt)
    add(client, "green", Image.new("RGB", (400, 800), GREEN), fmt)
    add(client, "ward", photo(3), fmt)
    add(client, "hall", photo(11), fmt)
    assert len(alike(client, ["red", "green"])) == 1
    assert alike(client, ["ward", "hall"]) == []
    assert alike(client, ["red", "hall"]) == []


def test_a_small_mark_on_a_flat_picture_tells_it_apart(client):
    marked = Image.new("RGB", (400, 800), RED)
    marked.paste((255, 255, 255), (190, 390, 210, 410))
    add(client, "red", marked)
    add(client, "green", Image.new("RGB", (400, 800), GREEN))
    assert alike(client, ["red", "green"]) == []


def test_a_see_through_flat_picture_is_seen_over_black(client):
    add(client, "red", Image.new("RGBA", (400, 800), (198, 40, 40, 0)))
    add(client, "green", Image.new("RGB", (400, 800), GREEN))
    assert alike(client, ["red", "green"]) == []


def test_a_missing_picture_is_no_trouble_for_the_warning(client):
    add(client, "red", Image.new("RGB", (400, 800), RED))
    assert alike(client, ["red", "nowhere"]) == []


def test_each_picture_is_looked_at_once_however_many_roles_and_edits(client, monkeypatch):
    looked = []
    real = template_api._one_color
    monkeypatch.setattr(template_api, "_one_color", lambda *args: looked.append(1) or real(*args))
    for n in range(12):
        add(client, f"p{n}", Image.new("RGB", (40, 80), RED if n % 2 else GREEN))
    names = [f"p{n}" for n in range(12)]
    assert alike(client, names)
    assert len(looked) == 12
    assert alike(client, names * 3)
    assert len(looked) == 12  # an edit, or more roles on the same pictures, opens none again


def test_a_picture_replaced_under_its_name_is_looked_at_again(client):
    add(client, "red", Image.new("RGB", (400, 800), RED))
    add(client, "green", Image.new("RGB", (400, 800), GREEN))
    assert alike(client, ["red", "green"])
    add(client, "green", Image.new("RGB", (400, 800), BLUE))
    assert alike(client, ["red", "green"]) == []


def test_the_page_filters_with_the_same_numbers(client):
    page = client.get("/template").get_data(as_text=True)
    for name, kind in cv.KINDS.items():
        block = re.search(rf'<filter id="cvd-{name}"[^>]*>(.*?)</filter>', page, re.S)
        assert 'color-interpolation-filters="linearRGB"' in block.group(0)
        numbers = [float(n) for n in re.search(r'values="([^"]+)"', block.group(1)).group(1).split()]
        assert [tuple(numbers[r * 5:r * 5 + 3]) for r in range(3)] == [tuple(row) for row in kind["matrix"]]
        assert numbers[15:] == [0, 0, 0, 1, 0]
