"""An iPhone photo (HEIC) opens in the photo editor and the asset library:
macOS's sips converts it on the way in. The photo is untrusted, so the
conversion has a time and a size limit and no shell; its location and other
details stay behind, and it comes out the right way up.

tests/fixtures/phone-portrait.heic is made up: a blue 300x400 portrait with a
red tip at the top, stored sideways (400x300, orientation 6) as an iPhone does,
with a maker's name and a GPS position in it."""

import io
import json
import os
import pathlib
import stat
import subprocess
import tempfile

import pytest
from PIL import Image

from tests.conftest import make_test_image
from utils import heic
from views import template_api

PHOTO = (pathlib.Path(__file__).parent / "fixtures" / "phone-portrait.heic").read_bytes()
SRC = pathlib.Path(__file__).resolve().parent.parent
needs_sips = pytest.mark.skipif(not os.path.exists("/usr/bin/sips"), reason="sips is part of macOS")


def upload(client, data=PHOTO, name="IMG_0042.HEIC"):
    return client.post("/api/upload", data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")


def add_asset(client, data=PHOTO, name="IMG_0042.HEIC"):
    return client.post("/api/template/assets", data={"file": (io.BytesIO(data), name)},
                       content_type="multipart/form-data")


def is_upright(img):
    img = img.convert("RGB")
    tip, foot, left = img.getpixel((150, 20)), img.getpixel((150, 380)), img.getpixel((20, 200))
    return img.size == (300, 400) and tip[0] > 200 > 60 > tip[2] and foot[2] > 200 > 60 > foot[0] and left[2] > 200


def fake_sips(tmp_path, monkeypatch, body):
    """A stand-in for sips: a Python script that sees the same arguments."""
    import sys
    script = tmp_path / "sips"
    script.write_text(f"#!{sys.executable}\nimport sys, time, os\nargs = sys.argv[1:]\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(heic, "SIPS", str(script))


SIZE = "if '-g' in args: print('x\\n  pixelWidth: 400\\n  pixelHeight: 300\\n  hasAlpha: no'); sys.exit()"


@pytest.fixture()
def work(tmp_path, monkeypatch):
    """Where the converter's temp folders go, to see that none stay."""
    folder = tmp_path / "work"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


# ── Without sips, as on Linux ──

def test_without_sips_the_photo_editor_says_so_in_words(app, client, monkeypatch):
    monkeypatch.setattr(heic, "SIPS", "/nowhere/sips")
    resp = upload(client)
    assert resp.status_code == 400
    error = resp.get_json()["error"]
    assert "iPhone photo (HEIC)" in error and "Mac" in error and "JPEG" in error
    assert os.listdir(app.config["UPLOAD_FOLDER"]) == []


def test_without_sips_the_library_says_so_in_words(client, monkeypatch):
    monkeypatch.setattr(heic, "SIPS", "/nowhere/sips")
    resp = add_asset(client)
    assert resp.status_code == 400
    assert "iPhone photo (HEIC)" in resp.get_json()["error"]
    assert client.get("/api/template/assets").get_json()["assets"] == []


# ── What counts as HEIC is read from the bytes ──

def test_heic_is_known_by_its_content():
    assert heic.is_heic(PHOTO)
    assert not heic.is_heic(make_test_image().getvalue())
    assert not heic.is_heic(b"")
    def box(major, *others):
        body = major + b"\0\0\0\0" + b"".join(others)
        return (len(body) + 8).to_bytes(4, "big") + b"ftyp" + body
    assert heic.is_heic(box(b"mif1", b"mif1", b"heic"))
    assert not heic.is_heic(box(b"avif", b"mif1", b"miaf"))
    assert not heic.is_heic(box(b"mp42", b"isom"))
    # A brand past the box's end is not one of its brands.
    assert not heic.is_heic(box(b"mif1", b"miaf") + b"heic")


def test_a_jpeg_named_heic_opens_without_sips(app, client, monkeypatch):
    monkeypatch.setattr(heic, "SIPS", "/nowhere/sips")
    body = upload(client, make_test_image(40, 30, fmt="PNG").getvalue()).get_json()
    assert body["dimensions"] == {"width": 40, "height": 30}
    assert not body["filename"].lower().endswith(".heic")  # it is served by its name's type


# ── The limits, with a stand-in for sips ──

def test_a_conversion_that_hangs_is_stopped(client, tmp_path, monkeypatch, work):
    fake_sips(tmp_path, monkeypatch, "time.sleep(30)")
    monkeypatch.setattr(heic, "TIMEOUT", 0.5)
    resp = upload(client)
    assert resp.status_code == 400 and "too long" in resp.get_json()["error"]
    assert os.listdir(work) == []


def test_too_many_pixels_are_refused_before_converting(client, tmp_path, monkeypatch, work):
    mark = tmp_path / "converted"
    fake_sips(tmp_path, monkeypatch, "if '-g' in args: print('  pixelWidth: 9000\\n  pixelHeight: 9000'); sys.exit()\n"
              f"open({str(mark)!r}, 'w')")
    resp = upload(client)
    assert resp.status_code == 400 and "40 megapixels" in resp.get_json()["error"]
    assert not mark.exists() and os.listdir(work) == []


@pytest.mark.parametrize("body", [
    "sys.exit(13)", "print('  pixelWidth: <nil>')", SIZE, SIZE + "\nsys.exit(13)",
    SIZE + "\nopen(args[args.index('--out') + 1], 'wb').write(b'not a picture')",
], ids=["no-size", "nil-size", "no-output", "fails", "junk"])
def test_a_broken_photo_is_refused_in_words(app, client, tmp_path, monkeypatch, work, body):
    fake_sips(tmp_path, monkeypatch, body)
    for resp in (upload(client), add_asset(client)):
        assert resp.status_code == 400
        assert resp.get_json()["error"] == "That iPhone photo (HEIC) could not be read."
    assert os.listdir(work) == [] and os.listdir(app.config["UPLOAD_FOLDER"]) == []


def test_sips_gets_a_plain_name_and_no_shell(client, monkeypatch):
    calls = []
    def run(args, **kwargs):
        calls.append((args, kwargs))
        raise subprocess.TimeoutExpired(args, 1)
    monkeypatch.setattr(heic, "SIPS", __file__)  # any file that exists
    monkeypatch.setattr(heic.os, "access", lambda *a: True)
    monkeypatch.setattr(heic.subprocess, "run", run)
    upload(client, name="$(touch x); --out .heic")
    args, kwargs = calls[0]
    assert isinstance(args, list) and not kwargs.get("shell") and kwargs["timeout"] > 0
    assert os.path.basename(args[-1]) == "photo.heic" and "touch" not in " ".join(args)


# ── With sips, on a Mac ──

@needs_sips
def test_the_photo_editor_opens_one_the_right_way_up(app, client, work):
    resp = upload(client)
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["dimensions"] == {"width": 300, "height": 400}
    assert body["filename"].endswith("_IMG_0042.jpg")
    shown = client.get(f"/api/original/{body['filename']}")
    assert shown.mimetype == "image/jpeg" and is_upright(Image.open(io.BytesIO(shown.data)))
    done = client.post("/api/process", data=json.dumps({"filename": body["filename"], "brightness": 101}),
                       content_type="application/json").get_json()
    assert is_upright(Image.open(io.BytesIO(client.get(f"/api/preview/{done['processed_filename']}").data)))
    assert os.listdir(work) == []


@needs_sips
def test_the_library_keeps_one_as_an_upright_jpeg(client):
    resp = add_asset(client)
    assert resp.status_code == 201, resp.get_json()
    assert resp.get_json() == {"id": "img_0042", "width": 300, "height": 400}
    stored = client.get("/api/template/assets/img_0042")
    assert stored.mimetype == "image/jpeg" and is_upright(Image.open(io.BytesIO(stored.data)))
    assert client.get("/api/template/assets/img_0042/thumb").status_code == 200
    # The renderer reads it like any other photo.
    template = {"schema_version": 1, "name": "Photo", "canvas": {"width": 300, "height": 400},
                "background": {"asset": "img_0042"}, "layers": []}
    shown = client.post("/api/template/preview.png", json={"template": template, "values": {}})
    assert shown.status_code == 200 and is_upright(Image.open(io.BytesIO(shown.data)))


@needs_sips
def test_where_and_with_what_it_was_taken_stay_behind(client):
    assert b"SecretMake" in PHOTO
    data, ext = heic.convert(PHOTO)
    assert ext == "jpg" and b"SecretMake" not in data and b"Exif" not in data and b"xmp" not in data.lower()
    with Image.open(io.BytesIO(data)) as img:
        assert not img.getexif() and not {"exif", "xmp", "comment", "icc_profile", "photoshop"} & set(img.info)


@needs_sips
def test_every_way_up_comes_out_upright(tmp_path):
    upright = Image.new("RGB", (300, 400), (0, 0, 255))
    upright.paste((255, 0, 0), (100, 0, 200, 60))
    turns = {1: None, 3: Image.Transpose.ROTATE_180, 6: Image.Transpose.ROTATE_90, 8: Image.Transpose.ROTATE_270}
    for orientation, turn in turns.items():
        exif = Image.Exif()
        exif[0x0112] = orientation
        (upright.transpose(turn) if turn else upright).save(tmp_path / "in.jpg", exif=exif, quality=95)
        subprocess.run(["/usr/bin/sips", "-s", "format", "heic", tmp_path / "in.jpg", "--out", tmp_path / "in.heic"],
                       check=True, capture_output=True)
        data, _ = heic.convert((tmp_path / "in.heic").read_bytes())
        assert is_upright(Image.open(io.BytesIO(data))), orientation


@needs_sips
def test_wide_colours_become_srgb_not_dull(tmp_path):
    """An iPhone photo is in Display P3; read as sRGB unconverted, its reds go dull."""
    p3 = pathlib.Path("/System/Library/ColorSync/Profiles/Display P3.icc").read_bytes()
    Image.new("RGB", (64, 64), (200, 60, 60)).save(tmp_path / "in.jpg", icc_profile=p3, quality=95)
    subprocess.run(["/usr/bin/sips", "-s", "format", "heic", tmp_path / "in.jpg", "--out", tmp_path / "in.heic"],
                   check=True, capture_output=True)
    data, _ = heic.convert((tmp_path / "in.heic").read_bytes())
    r, g, b = Image.open(io.BytesIO(data)).getpixel((30, 30))
    assert r > 210 and g < 52  # P3 (200, 60, 60) is about sRGB (217, 43, 52)


@needs_sips
def test_a_see_through_one_stays_see_through(tmp_path):
    logo = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
    logo.paste((255, 0, 0, 255), (20, 20, 60, 60))
    logo.save(tmp_path / "in.png")
    subprocess.run(["/usr/bin/sips", "-s", "format", "heic", tmp_path / "in.png", "--out", tmp_path / "in.heic"],
                   check=True, capture_output=True)
    data, ext = heic.convert((tmp_path / "in.heic").read_bytes())
    img = Image.open(io.BytesIO(data))
    assert ext == "png" and img.convert("RGBA").getpixel((2, 2))[3] == 0


@needs_sips
def test_a_cut_short_photo_is_refused_in_words(client):
    resp = add_asset(client, PHOTO[:600])
    assert resp.status_code == 400 and resp.get_json()["error"] == "That iPhone photo (HEIC) could not be read."


@needs_sips
def test_data_a_phone_adds_at_the_end_is_no_problem(client):
    assert add_asset(client, PHOTO + b"\x00\x00\xff\xffSEFT trailer of its own").status_code == 201


# ── The two formats wallrender reads stay two ──

def test_no_new_decoder_was_added():
    assert set(template_api.FORMATS) == {"PNG", "JPEG"}
    assert "HEIF" not in (SRC / "config.py").read_text().split("PHOTO_FORMATS =")[1].split(")")[0]
