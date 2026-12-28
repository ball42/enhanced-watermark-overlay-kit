"""One request's image overlays have a work budget (EWOK-202): each is held to 40
megapixels, but fifty of them took about 17 s, so the work is estimated from the
file headers before any picture is decoded."""

import time

import pytest
from PIL import Image, ImageFile

from tests.test_photo_limits import process, upload
from utils.image_processing import images_too_slow

WORDS = "picture overlays would take too long"


def copies(name, count=50, **settings):
    return [{"filename": name, **settings}] * count


@pytest.mark.parametrize("size, settings", [
    ((100, 100), {"width": 6000, "height": 6000}),
    ((100, 100), {"width": 6000, "height": 6000, "opacity": 50}),
    # No resize at all: decoding a large picture fifty times is work too.
    ((6000, 6000), {}),
    # Few output pixels, but Pillow widens every source row first.
    ((100, 3000), {"width": 400000, "height": 1}),
    # A width too large to divide is skipped, but only after the decode.
    ((6000, 6000), {"width": 10 ** 400}),
])
def test_fifty_large_overlays_are_refused_before_drawing(client, size, settings):
    base = upload(client)
    logo = upload(client, *size, name="logo.png")
    started = time.thread_time()
    reply = process(client, base, image_overlays=copies(logo, **settings))
    assert time.thread_time() - started < 2
    assert reply.status_code == 400
    assert WORDS in reply.get_json()["error"]


def test_the_estimate_decodes_no_picture(tmp_path, monkeypatch):
    """Pillow's getexif() loads a whole PNG to look for a late EXIF chunk."""
    for kind in ("png", "jpg", "webp"):
        Image.new("RGB", (600, 400)).save(tmp_path / f"logo.{kind}")

    decoded = []  # counted, not raised: the EXIF reader swallows errors
    load = ImageFile.ImageFile.load

    def counted(self):
        decoded.append(self.format)
        return load(self)

    monkeypatch.setattr(ImageFile.ImageFile, "load", counted)
    base = Image.new("RGBA", (400, 300))
    overlays = [{"filename": f"logo.{kind}", "width": 5000, "height": 5000}
                for kind in ("png", "jpg", "webp")] * 16
    assert images_too_slow(base, overlays, str(tmp_path), 5)
    assert not images_too_slow(base, overlays[:3], str(tmp_path), 5)
    assert decoded == []


def test_the_overlays_share_the_budget(client):
    base = upload(client)
    logo = upload(client, 100, 100, name="logo.png")
    one = {"filename": logo, "width": 6000, "height": 6000}
    assert process(client, base, image_overlays=[one] * 2, preview=True).status_code == 200
    assert process(client, base, image_overlays=[one] * 50, preview=True).status_code == 400


def test_the_budget_counts_shares_of_the_size_the_photo_ends_up(client):
    base = upload(client, 200, 150)
    logo = upload(client, 100, 100, name="logo.png")
    overlays = copies(logo, width="100%")
    assert process(client, base, image_overlays=overlays).status_code == 200
    reply = process(client, base, image_overlays=overlays, wallpaper_mode=True,
                    wallpaper_preset="Pro Display XDR")
    assert reply.status_code == 400
    assert WORDS in reply.get_json()["error"]


def test_ordinary_overlays_are_drawn_as_before(client, app):
    base = upload(client, 3024, 4032)
    logo = upload(client, 500, 300, name="logo.png")
    overlays = copies(logo, width="10%", x="5%", y="5%", opacity=80)
    reply = process(client, base, image_overlays=overlays)
    assert reply.status_code == 200
    assert reply.get_json()["warnings"] == []
    # Exactly the pixels of a plain resize, fade and paste.
    with Image.open(f"{app.config['UPLOAD_FOLDER']}/{base}") as img:
        expected = img.convert("RGBA")
    with Image.open(f"{app.config['UPLOAD_FOLDER']}/{logo}") as img:
        mark = img.convert("RGBA").resize((302, 181), Image.Resampling.LANCZOS)
    mark.putalpha(mark.split()[-1].point(lambda p: int(p * 0.8)))
    for _ in range(50):
        expected.paste(mark, (151, 201), mark)
    result = f"{app.config['TEMP_FOLDER']}/{reply.get_json()['processed_filename']}"
    with Image.open(result) as img:
        assert img.convert("RGBA").tobytes() == expected.tobytes()


def test_a_file_that_cannot_be_measured_is_still_named(client):
    base = upload(client)
    logo = upload(client, 100, 100, name="logo.png")
    reply = process(client, base, image_overlays=[
        {"filename": "gone.png"}, {"filename": logo, "width": -5}])
    assert reply.status_code == 200
    first, second = reply.get_json()["warnings"]
    assert "gone.png" in first and "logo.png" in second
