"""The photo editor opens every picture as 8-bit sRGB, as the template designer
does: a Display P3 photo looks the same in the live preview and the download
(EWOK-212), and a 16-bit grey keeps its level (EWOK-213). A photo with no
profile, or an sRGB one, gives the same file as before, byte for byte."""

import io
import time

import pytest
from PIL import Image

from tests.test_true_colours import icc_profiles, near
from utils import image_processing
from utils.image_processing import images_too_slow, upright

P3 = icc_profiles.DISPLAY_P3
SEEN = (216, 69, 50)  # (200, 80, 60) in Display P3, as sRGB
BLOCK = chr(0x2588)  # a character that is all ink


def encode(img, fmt="PNG", **save):
    buffer = io.BytesIO()
    img.save(buffer, fmt, **save)
    return buffer.getvalue()


def upload(client, data, name="photo.png"):
    resp = client.post("/api/upload", data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["filename"]


def result(client, filename, **settings):
    """The bytes of the live preview (preview=True) or of the download."""
    resp = client.post("/api/process", json={"filename": filename, **settings})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["warnings"] == []
    route = "preview" if settings.get("preview") else "download"
    return client.get(f"/api/{route}/{resp.get_json()['processed_filename']}").get_data()


def both(client, filename, **settings):
    for preview in (True, False):
        yield Image.open(io.BytesIO(result(client, filename, preview=preview, **settings)))


# --- another colour profile ------------------------------------------------------


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_a_display_p3_photo_has_one_look_in_the_preview_and_the_download(client, fmt):
    data = encode(Image.new("RGB", (60, 40), (200, 80, 60)), fmt, icc_profile=P3)
    photo = upload(client, data, f"photo.{fmt.lower()}")
    for img in both(client, photo):
        assert "icc_profile" not in img.info
        assert near(img.convert("RGB").getpixel((30, 20)), SEEN)


@pytest.mark.parametrize("output", ["png", "jpeg", "webp"])
def test_no_download_format_carries_the_photos_profile(client, output):
    photo = upload(client, encode(Image.new("RGB", (60, 40), (200, 80, 60)), icc_profile=P3))
    for img in both(client, photo, output_format=output):
        assert "icc_profile" not in img.info
        assert near(img.convert("RGB").getpixel((30, 20)), SEEN)


def test_a_see_through_display_p3_photo_keeps_its_alpha(client):
    photo = upload(client, encode(Image.new("RGBA", (60, 40), (200, 80, 60, 128)), icc_profile=P3))
    for img in both(client, photo):
        assert "icc_profile" not in img.info
        assert near(img.getpixel((30, 20)), (*SEEN, 128))


def test_a_colour_drawn_on_a_display_p3_photo_is_the_colour_picked(client):
    """Even on a black photo, whose own numbers the conversion leaves alone."""
    photo = upload(client, encode(Image.new("RGB", (200, 200), (0, 0, 0)), icc_profile=P3))
    words = {"text": BLOCK * 4, "size": 120, "color": "#C8503C", "x": 0, "y": 0}
    for img in both(client, photo, text_overlays=[words]):
        assert "icc_profile" not in img.info
        assert any(near(colour, (200, 80, 60)) for _, colour in img.convert("RGB").getcolors(1 << 16))


def test_a_display_p3_picture_overlay_is_drawn_as_srgb(client):
    base = upload(client, encode(Image.new("RGB", (100, 100), (255, 255, 255))))
    logo = upload(client, encode(Image.new("RGB", (40, 40), (200, 80, 60)), icc_profile=P3), "logo.png")
    for img in both(client, base, image_overlays=[{"filename": logo, "x": 0, "y": 0}]):
        assert near(img.convert("RGB").getpixel((20, 20)), SEEN)
        assert near(img.convert("RGB").getpixel((80, 80)), (255, 255, 255))


# --- 16-bit greys ----------------------------------------------------------------


@pytest.mark.parametrize("level, drawn", [(0, 0), (4000, 15), (32768, 128), (65535, 255)])
def test_a_16_bit_grey_photo_keeps_its_level(client, level, drawn):
    photo = upload(client, encode(Image.new("I;16", (60, 40), level)))
    for img in both(client, photo):
        assert near(img.convert("RGB").getpixel((30, 20)), (drawn,) * 3, by=1)


def test_a_16_bit_grey_picture_overlay_keeps_its_level(client):
    base = upload(client, encode(Image.new("RGB", (100, 100), (255, 0, 0))))
    logo = upload(client, encode(Image.new("I;16", (40, 40), 32768)), "logo.png")
    for img in both(client, base, image_overlays=[{"filename": logo, "x": 0, "y": 0}]):
        assert near(img.convert("RGB").getpixel((20, 20)), (128, 128, 128))


# --- everything else is as it was ------------------------------------------------


def _opened_before(img):
    """How the photo editor opened a picture before EWOK-212."""
    img = upright(img)
    return img if img.mode == "RGBA" else img.convert("RGBA")


def grain(mode):
    img = Image.merge("RGB", [Image.radial_gradient("L").rotate(turn).resize((90, 60)) for turn in (0, 90, 45)])
    if mode == "RGBA":
        img.putalpha(Image.linear_gradient("L").resize((90, 60)))
        return img
    return img.convert(mode)


SRGB = {"icc_profile": icc_profiles.PLAIN_SRGB}
AS_BEFORE = {
    "rgb.png": lambda: encode(grain("RGB")),
    "rgba.png": lambda: encode(grain("RGBA")),
    "grey.png": lambda: encode(grain("L")),
    "palette-with-a-see-through-colour.png": lambda: encode(grain("P"), transparency=3),
    "rgb.jpg": lambda: encode(grain("RGB"), "JPEG"),
    "cmyk.jpg": lambda: encode(grain("CMYK"), "JPEG"),
    "palette.gif": lambda: encode(grain("P"), "GIF"),
    "rgb.bmp": lambda: encode(grain("RGB"), "BMP"),
    "rgba.webp": lambda: encode(grain("RGBA"), "WEBP"),
    "says-srgb.png": lambda: encode(grain("RGB"), **SRGB),
    "rgba-says-srgb.png": lambda: encode(grain("RGBA"), **SRGB),
    "says-srgb.jpg": lambda: encode(grain("RGB"), "JPEG", **SRGB),
    "says-srgb.webp": lambda: encode(grain("RGB"), "WEBP", **SRGB),
}
SETTINGS = [
    {},
    {"preview": True},
    {"output_format": "jpeg"},
    {"output_format": "webp"},
    {"brightness": 120, "saturation": 70, "rotation": 10, "opacity": 80},
    {"watermark": {"type": "text", "text": "EWOK", "size_percent": 10}},
]


@pytest.mark.parametrize("name", AS_BEFORE)
def test_a_photo_with_no_profile_or_an_srgb_one_gives_the_same_file_as_before(client, monkeypatch, name):
    photo = upload(client, AS_BEFORE[name](), name)
    asks = SETTINGS + [{"image_overlays": [{"filename": photo, "x": 5, "y": 5, "width": 40}]}]
    now = [result(client, photo, **ask) for ask in asks]
    monkeypatch.setattr("views.api.as_srgb", _opened_before)
    monkeypatch.setattr(image_processing, "as_srgb", _opened_before)
    assert now == [result(client, photo, **ask) for ask in asks]


# --- the work budget ---------------------------------------------------------------


def test_the_overlay_budget_counts_the_colour_conversion(tmp_path):
    """A conversion takes longer than the decode, so it is estimated too."""
    base, overlay = Image.new("RGBA", (300, 300)), {"filename": "logo.png", "width": 10}

    def refused(**save):
        Image.new("RGB", (2000, 2000)).save(tmp_path / "logo.png", **save)
        return images_too_slow(base, [overlay] * 50, str(tmp_path), 4)

    assert not refused()
    assert not refused(**SRGB)
    assert refused(icc_profile=P3)


def test_many_large_display_p3_overlays_are_refused_before_drawing(client):
    base = upload(client, encode(Image.new("RGB", (300, 300))))
    logo = upload(client, encode(Image.new("RGB", (3000, 3000)), icc_profile=P3), "logo.png")
    started = time.thread_time()
    resp = client.post("/api/process", json={
        "filename": base, "image_overlays": [{"filename": logo, "width": 10}] * 40})
    assert time.thread_time() - started < 2
    assert resp.status_code == 400
