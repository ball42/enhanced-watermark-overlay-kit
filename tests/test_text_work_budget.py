"""One request's text drawing has a budget (EWOK-199): the per-overlay ceilings
alone allow minutes of drawing, so the work is estimated before any is drawn."""

import time

import pytest

from tests.test_photo_limits import process, text, upload

WORDS = "too long to draw"


def worst(**settings):
    return text(**{"text": "W" * 1000, "size": 1000, "effect_strength": 30, **settings})


@pytest.mark.parametrize("overlays", [
    [worst()] * 50,
    [worst(text_effect="glow", text_opacity=50)] * 50,
    [text(size=1000, effect_strength=30, text="Hello world")],
    [text(size_percent=100, effect_strength=30, text="Hello world")] * 2,
    [text(size=200, effect_strength=20, text="Hello world")] * 50,
    [worst(text_effect="none", text="W\n" * 500)] * 50,
])
def test_text_that_would_draw_for_too_long_is_refused_before_drawing(client, overlays):
    filename = upload(client)
    started = time.thread_time()
    reply = process(client, filename, text_overlays=overlays)
    assert time.thread_time() - started < 2
    assert reply.status_code == 400
    assert WORDS in reply.get_json()["error"]


def test_the_budget_counts_the_size_the_photo_ends_up(client):
    """A share of the width is cheap on a small photo and dear on a 6K one."""
    filename = upload(client, 200, 150)
    overlay = text(size_percent=50, effect_strength=10, text="Hello world")
    assert process(client, filename, text_overlays=[overlay]).status_code == 200
    reply = process(client, filename, text_overlays=[overlay], wallpaper_mode=True,
                    wallpaper_preset="Pro Display XDR")
    assert reply.status_code == 400
    assert WORDS in reply.get_json()["error"]


@pytest.mark.parametrize("effect", ["none", "shadow", "outline", "glow"])
def test_ordinary_text_is_drawn(client, effect):
    """The sliders' far ends on a phone photo, with a few lines of text."""
    filename = upload(client, 3024, 4032)
    overlay = {"text": "Property of Example School", "size_percent": 6, "text_effect": effect,
               "effect_strength": 10, "text_opacity": 80}
    mark = {"type": "text", "text": "© Example School", "size_percent": 4}
    reply = process(client, filename, text_overlays=[overlay] * 3, watermark=mark, preview=True)
    assert reply.status_code == 200


@pytest.mark.parametrize("settings", [
    {"text_overlays": [{"text": "x" * 1001}]},
    {"watermark": {"type": "text", "text": "x" * 1001}},
    {"text_overlays": [{"text": 12}]},
])
def test_text_that_is_too_long_or_not_text_is_refused(client, settings):
    reply = process(client, upload(client), **settings)
    assert reply.status_code == 400
    assert "1000 characters" in reply.get_json()["error"]


def test_a_watermark_counts_too(client):
    filename = upload(client, 6000, 6000)
    reply = process(client, filename, watermark={"type": "text", "text": "W" * 1000,
                                                 "size_percent": 25})
    assert reply.status_code == 400
    assert WORDS in reply.get_json()["error"]
