"""Upper limits on the photo editor's overlays (EWOK-124, EWOK-158): a typo or
a hand-made request can't pin a worker or exhaust memory."""

import time

import pytest
from PIL import Image

from tests.conftest import make_test_image


def upload(client, width=400, height=300, name="base.png"):
    data = {"file": (make_test_image(width, height), name)}
    return client.post("/api/upload", data=data,
                       content_type="multipart/form-data").get_json()["filename"]


def process(client, filename, **settings):
    return client.post("/api/process", json={"filename": filename, **settings})


def text(**settings):
    return {"text": "Hello", "size": 24, "text_effect": "outline", **settings}


@pytest.mark.parametrize("overlay, words", [
    (text(effect_strength=10000), "Effect strength"),
    (text(effect_strength=31, text_effect="glow"), "Effect strength"),
    (text(effect_strength="10000"), "Effect strength"),
    (text(size=1001), "Text size"),
    (text(size="huge"), "Text size"),
    (text(size_percent=101), "Text size"),
    (text(size_percent=1e308), "Text size"),
])
def test_text_overlay_over_the_limit_is_refused(client, overlay, words):
    filename = upload(client)
    started = time.thread_time()
    reply = process(client, filename, text_overlays=[overlay])
    assert time.thread_time() - started < 1
    assert reply.status_code == 400
    assert reply.get_json()["error"].startswith(words)


@pytest.mark.parametrize("overlay", [
    text(effect_strength=30), text(size=1000), text(size_percent=100, text_effect="none"),
])
def test_text_overlay_at_the_limit_is_drawn(client, overlay):
    reply = process(client, upload(client, 100, 100), text_overlays=[{**overlay, "text": "H"}])
    assert reply.status_code == 200


@pytest.mark.parametrize("key, words", [
    ("text_overlays", "text overlays"), ("image_overlays", "image overlays"),
])
def test_too_many_overlays_are_refused(client, key, words):
    filename = upload(client)
    reply = process(client, filename, **{key: [{}] * 51})
    assert reply.status_code == 400
    assert words in reply.get_json()["error"]
    assert process(client, filename, **{key: [{}] * 50}).status_code == 200


@pytest.mark.parametrize("key", ["text_overlays", "image_overlays"])
@pytest.mark.parametrize("value", ["words", [1], {"a": {}}])
def test_overlays_that_are_not_a_list_of_objects_are_refused(client, key, value):
    reply = process(client, upload(client), **{key: value})
    assert reply.status_code == 400


@pytest.mark.parametrize("size", [
    {"width": "800%"}, {"height": "900%"}, {"width": 100000, "height": 100000},
    {"width": "1e999%"}, {"height": "1e999"},
])
def test_oversized_image_overlay_is_skipped_and_named(client, size):
    base = upload(client, 1200, 900)
    logo = upload(client, 1200, 900, name="logo.png")
    reply = process(client, base, image_overlays=[{"filename": logo, **size}])
    assert reply.status_code == 200
    [warning] = reply.get_json()["warnings"]
    assert "logo.png" in warning and "40 megapixels" in warning


def test_image_overlay_under_the_limit_is_drawn(client):
    base = upload(client, 400, 300)
    logo = upload(client, 10, 10, name="logo.png")
    reply = process(client, base, image_overlays=[{"filename": logo, "width": "200%"}])
    assert reply.get_json()["warnings"] == []
