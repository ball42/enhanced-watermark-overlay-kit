"""A hand-made request with a wrongly typed setting is refused with a plain
sentence or drawn with the default, never a 500 (EWOK-204)."""

import json

import pytest

from tests.test_photo_limits import upload

# Raw JSON, so NaN, Infinity and a 400-digit integer arrive as sent.
JUNK = ['null', '"x"', '"50"', '""', '0', '1', '-1', '1.5', 'true', 'false', '[1]', '[]',
        '{}', '{"a":1}', 'NaN', 'Infinity', '-Infinity', '1e308', '-1e308', '1' + '0' * 400]
HOLE = '"@@"'
# The only warnings an image overlay may give.
PLAIN = ("is not uploaded", "megapixels", "could not be drawn")

TEXT = {"text": "Hi", "size": 20}
CASES = {f"text.{key}.{effect}": {"text_overlays": [{**TEXT, "text_effect": effect, key: "@@"}]}
         for key in ("text", "x", "y", "size", "size_percent", "alignment", "color", "text_effect",
                     "effect_color", "effect_strength", "font_family", "text_opacity")
         for effect in ("none", "shadow", "outline", "glow")}
for key in ("filename", "x", "y", "width", "height", "opacity"):
    CASES[f"image.{key}"] = {"image_overlays": [{"filename": "OTHER", key: "@@"}]}
    if key != "width":
        CASES[f"image.{key}.sized"] = {"image_overlays": [{"filename": "OTHER", "width": 20,
                                                           key: "@@"}]}
for kind, keys in (("color", ["color"]), ("gradient", ["start_color", "end_color", "direction"]),
                   ("pattern", ["pattern", "color1", "color2"])):
    for key in keys + ["type"]:
        CASES[f"background.{kind}.{key}"] = {"background": {"type": kind, key: "@@"}}
for key in ("type", "text", "position", "size", "size_percent", "color", "opacity"):
    CASES[f"watermark.{key}"] = {"watermark": {"type": "text", "text": "W", key: "@@"}}
for key in ("filename", "background", "watermark", "text_overlays", "image_overlays",
            "output_format", "preview", "previous_filename", "opacity", "saturation",
            "brightness", "contrast", "blur_sharpen", "rotation", "resize", "wallpaper_mode"):
    CASES[key] = {key: "@@"}
CASES["wallpaper_preset"] = {"wallpaper_mode": True, "wallpaper_preset": "@@"}
CASES["fit_mode"] = {"wallpaper_mode": True, "wallpaper_preset": "Optimized", "fit_mode": "@@"}


def send(client, base, other, settings, junk="null"):
    body = json.dumps({"filename": base, **settings}).replace("OTHER", other)
    return client.post("/api/process", data=body.replace(HOLE, junk),
                       content_type="application/json")


@pytest.mark.parametrize("name", CASES)
def test_no_wrongly_typed_setting_is_a_500(client, name):
    base, other = upload(client, 200, 150), upload(client, 200, 150)
    for junk in JUNK:
        reply = send(client, base, other, CASES[name], junk)
        assert reply.status_code < 500, (junk, reply.get_json())
        body = reply.get_json()
        if reply.status_code == 200:
            for warning in body["warnings"]:
                assert any(words in warning for words in PLAIN), (junk, warning)
        else:
            assert body["error"], (junk, body)


@pytest.mark.parametrize("settings, words", [
    ({"text_overlays": [{**TEXT, "text_opacity": "50"}]}, "Text opacity must be a number."),
    ({"text_overlays": [{**TEXT, "color": "nope"}]}, "Text color must be a color like #FF0000."),
    ({"text_overlays": [{**TEXT, "text_effect": "glow", "effect_color": "red"}]},
     "Effect color must be a color like #FF0000."),
    ({"text_overlays": [{**TEXT, "font_family": [1]}]}, "Font must be a font name."),
    ({"watermark": {"type": "text", "text": "W", "color": "red"}},
     "Watermark color must be a color like #FF0000."),
    ({"watermark": {"type": "text", "text": "W", "opacity": "x"}},
     "Watermark opacity must be a number."),
    ({"watermark": "x"}, "The watermark must be a set of settings."),
    ({"background": "x"}, "The background must be a set of settings."),
    ({"image_overlays": [{"filename": "a.png", "opacity": "50"}]},
     "Image overlay opacity must be a number."),
    ({"filename": 1}, "The filename must be text."),
])
def test_the_refusal_says_what_is_wrong(client, settings, words):
    base = upload(client)
    reply = client.post("/api/process", json={"filename": base, **settings})
    assert reply.status_code == 400
    assert reply.get_json() == {"error": words}


@pytest.mark.parametrize("settings", [
    {"watermark": {"type": "text", "text": "W", "opacity": None, "color": None}},
    {"watermark": {"type": "text", "text": None}},
    {"text_overlays": [{**TEXT, "color": None, "effect_color": None, "text_opacity": None}]},
    {"text_overlays": [{**TEXT, "color": "red", "text_effect": "outline",
                        "effect_color": "#000"}]},
    {"output_format": 1},
    {"wallpaper_mode": True, "wallpaper_preset": [1]},
    {"background": {"type": "color", "color": None}},
])
def test_drawn_with_the_default(client, settings):
    reply = send(client, upload(client), "", settings)
    assert reply.status_code == 200
    assert reply.get_json()["warnings"] == []


@pytest.mark.parametrize("size", [{"width": -5}, {"height": -1}, {"width": 1.5}])
def test_an_overlay_that_cannot_be_drawn_is_named_in_plain_words(client, size):
    base, other = upload(client), upload(client, 200, 150)
    reply = client.post("/api/process", json={
        "filename": base, "image_overlays": [{"filename": other, **size}]})
    assert reply.status_code == 200
    assert reply.get_json()["warnings"] == [
        f"Image overlay {other} was skipped: it could not be drawn. "
        "Check its width and height, or upload it again."]
