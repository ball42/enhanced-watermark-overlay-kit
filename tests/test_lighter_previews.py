"""Lighter previews: what the page shows small is sent small, and what is
exported stays full size."""

import base64
import io

from PIL import Image, ImageChops, ImageStat

from tests.test_preview_weight import PHOTO_TEMPLATE, VALUES, add_photo
from tests.test_render_cache import opened  # noqa: F401  (fixture)
from views import template_api
from wallrender.render import _render
from wallrender.cli import folder_assets

import config


def decode(data_url):
    return Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1])))


def mean_diff(a, b):
    return max(ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB"))).mean)


# ── Stress renders ──────────────────────────────

STRESS_MAX_WIDTH = 480  # two columns of about 240 CSS px, at 2x


def test_stress_renders_over_a_photo_come_back_small_and_light(client):
    add_photo(client)
    resp = client.post("/api/template/preview", json={"template": PHOTO_TEMPLATE, "values": VALUES, "stress": True})
    assert resp.status_code == 200
    assert len(resp.get_data()) < 3_000_000
    sample, *stress = resp.get_json()["renders"]
    with decode(sample["image"]) as img:
        assert img.size == (1290, 2796)  # the stage still shows the full render
    assert [r["label"] for r in stress] == ["long", "empty"]
    for render in stress:
        assert render["image"].startswith("data:image/jpeg;base64,")
        with decode(render["image"]) as img:
            assert img.width <= STRESS_MAX_WIDTH
            assert abs(img.height / img.width - 2796 / 1290) < 0.01


def test_a_stress_thumbnail_looks_like_the_full_render_made_small(client):
    add_photo(client)
    renders = client.post("/api/template/preview", json={
        "template": PHOTO_TEMPLATE, "values": VALUES, "stress": True}).get_json()["renders"]
    full = _render(PHOTO_TEMPLATE, renders[1]["values"], folder_assets(config.TEMPLATE_ASSETS_FOLDER))[0]
    # At the size the grid shows it (about 240 CSS px), it matches the full
    # render; the film grain of the fixture is all JPEG loses.
    shown = (240, round(240 * 2796 / 1290))
    with decode(renders[1]["image"]) as small:
        assert mean_diff(small.resize(shown, Image.LANCZOS), full.resize(shown, Image.LANCZOS)) < 3


def test_stress_renders_on_a_colour_stay_png_and_small(client):
    template = dict(PHOTO_TEMPLATE, background={"color": "#0B2545"},
                    roles={"variants": {"staff": {"background": {"color": "#7A3E00"}}}})
    renders = client.post("/api/template/preview", json={
        "template": template, "values": VALUES, "stress": True}).get_json()["renders"]
    assert [r["label"] for r in renders] == ["sample", "long", "empty", "role staff"]
    for render in renders[1:]:
        assert render["image"].startswith("data:image/png;base64,")
        with decode(render["image"]) as img:
            assert img.width <= STRESS_MAX_WIDTH


# ── Device check ────────────────────────────────

DEVICES = [{"device_name": f"Room {n} iPad", "serial_number": f"SER{n:05d}"} for n in range(10)]


def test_a_device_check_of_10_over_a_photo_is_under_300_kb(client):
    add_photo(client)
    resp = client.post("/api/template/preview-batch", json={"template": PHOTO_TEMPLATE, "devices": DEVICES})
    assert resp.status_code == 200
    assert len(resp.get_data()) < 300_000
    for result in resp.get_json()["results"]:
        assert result["thumb"].startswith("data:image/jpeg;base64,")
        with decode(result["thumb"]) as img:
            assert img.width <= template_api.THUMB_WIDTH


def test_a_device_thumbnail_over_a_photo_still_shows_the_photo_and_text(client):
    add_photo(client)
    result = client.post("/api/template/preview-batch", json={
        "template": PHOTO_TEMPLATE, "devices": DEVICES[:1]}).get_json()["results"][0]
    full = _render(PHOTO_TEMPLATE, DEVICES[0], folder_assets(config.TEMPLATE_ASSETS_FOLDER))[0]
    with decode(result["thumb"]) as thumb:
        assert mean_diff(thumb, template_api._thumb(full)) < 4


def test_a_device_thumbnail_on_a_colour_stays_png(client):
    template = dict(PHOTO_TEMPLATE, background={"color": "#0B2545"})
    result = client.post("/api/template/preview-batch", json={
        "template": template, "devices": DEVICES[:1]}).get_json()["results"][0]
    assert result["thumb"].startswith("data:image/png;base64,")


def test_a_device_check_decodes_the_photo_background_once(client, opened):  # noqa: F811
    add_photo(client)
    template_api.ASSET_CACHE.clear()
    for first in (1, 11):
        resp = client.post("/api/template/preview-batch",
                           json={"template": PHOTO_TEMPLATE, "devices": DEVICES, "first": first})
        assert resp.status_code == 200
    assert opened == ["photo"]
