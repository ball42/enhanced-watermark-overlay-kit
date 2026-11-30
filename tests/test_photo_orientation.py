"""Photo editor: a phone photo's EXIF orientation is applied on upload and
process, so a portrait shot stays upright (dimensions, pixels and presets)."""

import io
import json

from PIL import Image

from tests.conftest import make_test_image

TIP = (255, 0, 0)       # the arrow's tip, at the top of the upright photo
BODY = (0, 0, 255)


def upright_photo():
    """A 300x400 portrait photo: an arrow pointing up, its red tip at the top."""
    img = Image.new("RGB", (300, 400), BODY)
    img.paste(TIP, (100, 0, 200, 60))
    return img


def orientation6_jpeg():
    """The photo as an iPhone stores it: 400x300 pixels, EXIF Orientation 6
    (turn 90 degrees clockwise to show)."""
    stored = upright_photo().transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    stored.save(buf, "JPEG", quality=95, exif=exif)
    buf.seek(0)
    return buf


def upload(client, buf, name="phone.jpg"):
    resp = client.post("/api/upload", data={"file": (buf, name)},
                       content_type="multipart/form-data")
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def process(client, app, **settings):
    resp = client.post("/api/process", data=json.dumps(settings),
                       content_type="application/json")
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    path = f"{app.config['TEMP_FOLDER']}/{body['processed_filename']}"
    return body, Image.open(path).convert("RGB")


def near(pixel, colour, slack=40):
    return all(abs(a - b) <= slack for a, b in zip(pixel, colour))


def test_the_fixture_really_is_sideways():
    with Image.open(orientation6_jpeg()) as img:
        assert img.size == (400, 300)
        assert img.getexif()[0x0112] == 6


def test_upload_reports_the_upright_size(client):
    body = upload(client, orientation6_jpeg())
    assert body["dimensions"] == {"width": 300, "height": 400}


def test_process_draws_the_photo_upright(app, client):
    filename = upload(client, orientation6_jpeg())["filename"]
    body, result = process(client, app, filename=filename, brightness=110)
    assert body["dimensions"] == {"width": 300, "height": 400}
    assert result.size == (300, 400)
    assert near(result.getpixel((150, 20)), TIP)       # tip at the top
    assert near(result.getpixel((150, 380)), BODY)
    assert near(result.getpixel((20, 20)), BODY)


def test_a_portrait_preset_crops_the_upright_photo(app, client):
    filename = upload(client, orientation6_jpeg())["filename"]
    body, result = process(client, app, filename=filename, wallpaper_mode=True,
                           wallpaper_preset="Template canvas: iPhone (portrait)",
                           fit_mode="crop")
    assert result.size == (1290, 2796)
    # Crop scales the 300x400 photo to 2796 tall; the tip stays at the top centre.
    assert near(result.getpixel((645, 40)), TIP)
    assert near(result.getpixel((645, 2700)), BODY)


def test_a_sideways_image_overlay_is_drawn_upright(app, client):
    base = upload(client, make_test_image(600, 600, (255, 255, 255)))["filename"]
    overlay = upload(client, orientation6_jpeg(), "overlay.jpg")["filename"]
    body, result = process(client, app, filename=base, image_overlays=[
        {"filename": overlay, "x": 0, "y": 0, "width": 300, "height": 400}])
    assert near(result.getpixel((150, 20)), TIP)
    assert near(result.getpixel((150, 380)), BODY)


def test_a_photo_without_exif_is_unchanged(app, client):
    filename = upload(client, make_test_image(120, 80))["filename"]
    body, result = process(client, app, filename=filename, brightness=110)
    assert body["dimensions"] == {"width": 120, "height": 80}
