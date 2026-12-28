"""Hand-made text overlays with a number that can't be drawn (EWOK-203): a plain
400 or the default, never a 500."""

import pytest
from PIL import Image

from tests.test_photo_limits import process, text, upload


@pytest.mark.parametrize("settings, words", [
    ({"size": 0}, "Text size"),
    ({"size": -4}, "Text size"),
    ({"size": 0.5}, "Text size"),
    ({"size_percent": -10}, "Text size"),
    ({"effect_strength": float("-inf")}, "Effect strength"),
    ({"effect_strength": -31}, "Effect strength"),
])
def test_a_number_that_cannot_be_drawn_is_refused_in_words(client, settings, words):
    reply = process(client, upload(client), text_overlays=[text(**settings)])
    assert reply.status_code == 400
    assert reply.get_json()["error"].startswith(words)


def pixels(client, app, filename, overlay):
    reply = process(client, filename, text_overlays=[overlay])
    assert reply.status_code == 200, reply.get_json()
    with Image.open(f"{app.config['TEMP_FOLDER']}/{reply.get_json()['processed_filename']}") as img:
        return img.tobytes()


@pytest.mark.parametrize("effect", ["shadow", "outline", "glow"])
@pytest.mark.parametrize("key", ["effect_strength", "size", "size_percent", "text_opacity"])
def test_a_null_setting_draws_with_the_default(client, app, effect, key):
    filename = upload(client)
    overlay = {"text": "Hello", "text_effect": effect}
    assert pixels(client, app, filename, {**overlay, key: None}) == \
        pixels(client, app, filename, overlay)


@pytest.mark.parametrize("effect", ["outline", "glow"])
def test_a_fractional_strength_is_drawn_as_its_whole_part(client, app, effect):
    filename = upload(client)
    overlay = {"text": "Hello", "text_effect": effect}
    assert pixels(client, app, filename, {**overlay, "effect_strength": 2.5}) == \
        pixels(client, app, filename, {**overlay, "effect_strength": 2})


def test_a_share_too_small_for_one_pixel_is_drawn_at_one(client):
    reply = process(client, upload(client, 50, 50), text_overlays=[text(size_percent=1)])
    assert reply.status_code == 200
