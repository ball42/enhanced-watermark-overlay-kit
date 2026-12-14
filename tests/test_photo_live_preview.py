"""The photo editor's live preview is sized for the screen, and Download is
the full-size result."""

import io

import pytest
from PIL import Image, ImageChops, ImageStat

from views.api import PREVIEW_SIDE

W, H = 4032, 3024  # a 12 MP phone photo


def phone_photo():
    """A 4032x3024 JPEG: a gradient with a block of colour, quick to make."""
    img = Image.linear_gradient("L").resize((W, H)).convert("RGB")
    img.paste((200, 80, 20), (1000, 800, 2000, 1600))
    buffer = io.BytesIO()
    img.save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


@pytest.fixture()
def photo(client):
    resp = client.post("/api/upload", content_type="multipart/form-data",
                       data={"file": (io.BytesIO(phone_photo()), "phone.jpg")})
    assert resp.status_code == 200
    return resp.get_json()["filename"]


@pytest.fixture()
def saved(monkeypatch):
    """The size of every image Pillow encodes."""
    sizes = []
    original = Image.Image.save
    monkeypatch.setattr(Image.Image, "save", lambda self, *a, **k: sizes.append(self.size) or original(self, *a, **k))
    return sizes


def process(client, filename, **settings):
    resp = client.post("/api/process", json={"filename": filename, "brightness": 110, **settings})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def fetch(client, route, name):
    resp = client.get(f"/api/{route}/{name}")
    assert resp.status_code == 200
    return Image.open(io.BytesIO(resp.get_data()))


def test_a_live_preview_never_encodes_the_full_size_image(client, photo, saved):
    result = process(client, photo, preview=True)
    assert result["dimensions"] == {"width": W, "height": H}  # the page still says the real size
    assert saved and all(max(size) <= PREVIEW_SIDE for size in saved)
    with fetch(client, "preview", result["processed_filename"]) as img:
        assert max(img.size) == PREVIEW_SIDE
        assert abs(img.width / img.height - W / H) < 0.01


def test_the_live_preview_shows_the_full_result_made_small(client, photo):
    shown = fetch(client, "preview", process(client, photo, preview=True)["processed_filename"])
    full = fetch(client, "download", process(client, photo)["processed_filename"])
    assert full.size == (W, H)
    small = full.convert("RGB").resize(shown.size, Image.LANCZOS)
    assert max(ImageStat.Stat(ImageChops.difference(shown.convert("RGB"), small)).mean) < 2


@pytest.mark.parametrize("fmt", ["png", "jpeg", "webp"])
def test_download_is_still_the_full_result_in_its_format(client, photo, fmt):
    result = process(client, photo, output_format=fmt)
    with fetch(client, "download", result["processed_filename"]) as img:
        assert img.size == (W, H)
        assert img.format == {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}[fmt]


def test_a_see_through_preview_keeps_its_transparency(client, photo):
    with fetch(client, "preview", process(client, photo, opacity=50, preview=True)["processed_filename"]) as img:
        assert img.format == "PNG" and img.mode == "RGBA"
        assert img.getextrema()[3][1] < 255


def test_an_opaque_preview_is_a_small_jpeg(client, photo):
    result = process(client, photo, preview=True)
    resp = client.get(f"/api/preview/{result['processed_filename']}")
    assert len(resp.get_data()) < 500_000
    with Image.open(io.BytesIO(resp.get_data())) as img:
        assert img.format == "JPEG"


def test_a_jpeg_result_previews_on_white_as_it_downloads(client, photo):
    with fetch(client, "preview", process(client, photo, opacity=50, output_format="jpeg",
                                           preview=True)["processed_filename"]) as img:
        assert img.format == "JPEG" and img.mode == "RGB"


def test_a_small_photo_is_not_enlarged(client):
    buffer = io.BytesIO()
    Image.new("RGB", (120, 80), (40, 120, 200)).save(buffer, "PNG")
    name = client.post("/api/upload", content_type="multipart/form-data",
                       data={"file": (io.BytesIO(buffer.getvalue()), "small.png")}).get_json()["filename"]
    with fetch(client, "preview", process(client, name, preview=True)["processed_filename"]) as img:
        assert img.size == (120, 80)
