"""A phone writes where a photo was taken, and with what, into the file. The
asset library keeps the picture without them, the downloads never carry them,
and a library from before is cleaned only when asked (EWOK-195).

Every photo here is made up, and so is its place."""

import base64
import hashlib
import io
import json
import os
import struct
import time
import zipfile
import zlib

import pytest
from PIL import Image, ImageCms, ImageOps, PngImagePlugin

import config
from utils import photo_details, shelf
from tests.test_template_sets import kiosk_set
from views import template_api

MAKER = "SecretMake"
XMP = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
       b'<rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/" exif:GPSLatitude="12,34.5N" '
       b'exif:GPSLongitude="98,7.6W"/></rdf:RDF></x:xmpmeta>')
POSITIONS = "/api/template/positions"


def exif(orientation=6, gps=True):
    tags = Image.Exif()
    tags[0x010F] = MAKER
    if orientation:
        tags[0x0112] = orientation
    if gps:
        tags[0x8825] = {1: "N", 2: (12.0, 34.0, 30.0), 3: "W", 4: (98.0, 7.0, 36.0)}
    return tags


def picture(mode="RGB"):
    grey = Image.linear_gradient("L").resize((64, 48))
    img = Image.merge("RGB", (grey, grey.transpose(Image.Transpose.FLIP_LEFT_RIGHT), grey.point(lambda v: 255 - v)))
    img.paste((230, 20, 20), (0, 0, 64, 12))
    return img.convert(mode)


def photo(fmt="JPEG", orientation=6, gps=True, mode="RGB", **how):
    buf = io.BytesIO()
    if fmt == "PNG":
        text = PngImagePlugin.PngInfo()
        text.add_text("Comment", MAKER)
        text.add_itxt("XML:com.adobe.xmp", XMP.decode(), zip=True)
        how = {"pnginfo": text, **how}
    else:
        how = {"xmp": XMP, "comment": MAKER, "quality": 90, **how}
    picture(mode).save(buf, fmt, exif=exif(orientation, gps), **how)
    return buf.getvalue()


def plain(color=(1, 2, 3), fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), color).save(buf, fmt)
    return buf.getvalue()


def shown(data):
    """The pixels as wallrender draws them."""
    with Image.open(io.BytesIO(data)) as img:
        up = ImageOps.exif_transpose(img).convert("RGBA")
    return up.size, up.tobytes()


def says_nothing(data):
    assert MAKER.encode() not in data and b"GPS" not in data and not photo_details.holds_position(data)
    with Image.open(io.BytesIO(data)) as img:
        img.load()
        tags = img.getexif()
        assert set(tags) <= {0x0112} and not tags.get_ifd(0x8825)
        assert not {"xmp", "comment", "photoshop", "Comment", "XML:com.adobe.xmp"} & set(img.info)
    return True


def upload(client, data, name="ward.jpg"):
    return client.post("/api/template/assets", data={"file": (io.BytesIO(data), name)},
                       content_type="multipart/form-data")


def keep_as_before(data, name="ward.jpg", slot=""):
    """A file an older EWOK put in the library, byte for byte."""
    folder = os.path.join(config.TEMPLATE_ASSETS_FOLDER, slot)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def stored(name="ward.jpg"):
    with open(os.path.join(config.TEMPLATE_ASSETS_FOLDER, name), "rb") as handle:
        return handle.read()


def template(asset="ward"):
    return {"schema_version": 1, "name": "Ward", "canvas": {"width": 1290, "height": 2796},
            "background": {"asset": asset}, "layers": []}


def bundle(data, name="ward.jpg"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        out.writestr("ward.json", json.dumps(template()))
        out.writestr(name, data)
    return buf.getvalue()


def open_file(client, data, name="ward.zip", **form):
    return client.post("/api/template/import", data={"file": (io.BytesIO(data), name), **form},
                       content_type="multipart/form-data")


# --- The file itself ------------------------------------------------------


@pytest.mark.parametrize("orientation", [None, 1, 2, 3, 4, 5, 6, 7, 8])
@pytest.mark.parametrize("fmt", ["JPEG", "PNG"])
def test_the_details_go_and_every_pixel_stays(fmt, orientation):
    raw = photo(fmt, orientation)
    assert photo_details.holds_position(raw)
    clean = photo_details.strip(raw)
    assert says_nothing(clean)
    assert shown(clean) == shown(raw)
    assert photo_details.strip(clean) is clean  # nothing more to take: the same bytes


@pytest.mark.parametrize("how", [{"progressive": True}, {"mode": "L"}, {"mode": "CMYK"}, {"restart_marker_blocks": 1}])
def test_other_kinds_of_jpeg(how):
    raw = photo("JPEG", **how)
    clean = photo_details.strip(raw)
    assert says_nothing(clean) and shown(clean) == shown(raw)


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P", "1", "I;16"])
def test_other_kinds_of_png(mode):
    img = picture("L").convert("I;16") if mode == "I;16" else picture(mode)
    buf = io.BytesIO()
    img.save(buf, "PNG", exif=exif(), **({"transparency": 3} if mode == "P" else {}))
    clean = photo_details.strip(buf.getvalue())
    assert says_nothing(clean) and shown(clean) == shown(buf.getvalue())


def test_a_colour_profile_stays():
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for fmt in ("JPEG", "PNG"):
        with Image.open(io.BytesIO(photo_details.strip(photo(fmt, icc_profile=profile)))) as img:
            assert img.info["icc_profile"] == profile


def test_a_file_with_no_details_is_the_same_bytes():
    for fmt in ("JPEG", "PNG"):
        data = plain(fmt=fmt)
        assert photo_details.strip(data) is data
    assert photo_details.strip(b"not a picture") == b"not a picture"


def test_what_a_phone_adds_after_the_picture_goes_too():
    """A second picture (with a place of its own) or a clip after the end."""
    first = plain(fmt="JPEG")
    for extra in (photo(), b"\0\0\0\x10ftypmp42....\xa9xyz+12.5-098.1/"):
        assert photo_details.holds_position(first + extra)
        assert photo_details.strip(first + extra) == first


def test_an_old_png_profile_in_hex_is_read():
    raw = exif().tobytes()
    text = f"\nexif\n{len(raw):8}\n{raw.hex()}\n".encode()
    body = b"Raw profile type exif\0\0" + zlib.compress(text)
    chunk = struct.pack(">I", len(body)) + b"zTXt" + body + struct.pack(">I", zlib.crc32(b"zTXt" + body))
    data = plain()
    data = data[:33] + chunk + data[33:]
    assert photo_details.holds_position(data)
    clean = photo_details.strip(data)
    assert says_nothing(clean) and shown(clean) == shown(data)  # its way up counts, and stays


def test_a_maker_without_a_place_is_not_a_position():
    buf = io.BytesIO()
    picture().save(buf, "JPEG", exif=exif(gps=False))
    assert not photo_details.holds_position(buf.getvalue())
    assert MAKER.encode() not in photo_details.strip(buf.getvalue())


@pytest.mark.filterwarnings("ignore::UserWarning")  # Pillow, on broken EXIF
def test_a_file_cut_short_never_raises():
    for raw in (photo(), photo("PNG")):
        for end in range(0, len(raw), 7):
            photo_details.strip(raw[:end])
            photo_details.holds_position(raw[:end])


# --- In and out of the library --------------------------------------------


@pytest.mark.parametrize("fmt, name", [("JPEG", "ward.jpg"), ("PNG", "ward.png")])
def test_an_upload_and_every_download_are_without_them(client, fmt, name):
    raw = photo(fmt)
    assert upload(client, raw, name).status_code == 201
    kept = stored(name)
    assert says_nothing(kept) and shown(kept) == shown(raw)
    package = client.post("/api/template/package", json={"template": template()}).get_json(force=True)
    assert base64.b64decode(package["assets"]["ward"]) == kept
    for resp in (client.post("/api/template/export", json={"template": template()}),
                 client.get("/api/template/assets.zip")):
        assert zipfile.ZipFile(io.BytesIO(resp.data)).read(name) == kept


def test_the_same_file_again_is_the_same_asset(client):
    raw = photo()
    upload(client, raw)
    path = os.path.join(config.TEMPLATE_ASSETS_FOLDER, "ward.jpg")
    before = os.stat(path).st_mtime_ns
    assert upload(client, raw).status_code == 201
    assert os.stat(path).st_mtime_ns == before  # not written again
    assert client.get("/api/template/trash").get_json()["items"] == []


def test_opened_from_a_bundle_or_a_package(client):
    raw = photo()
    assert open_file(client, bundle(raw)).status_code == 200
    assert says_nothing(stored())
    assert open_file(client, bundle(raw)).status_code == 200  # no question: it is the same picture
    os.remove(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "ward.jpg"))
    package = {"kind": "brander-template", "format": 1, "template": template(),
               "assets": {"ward": base64.b64encode(raw).decode()}}
    assert open_file(client, json.dumps(package).encode(), "ward.brander.json").status_code == 200
    assert says_nothing(stored())


def test_a_library_from_before_downloads_without_them_and_is_left_alone(client):
    raw = photo()
    keep_as_before(raw)
    package = client.post("/api/template/package", json={"template": template()}).get_json(force=True)
    assert says_nothing(base64.b64decode(package["assets"]["ward"]))
    for resp in (client.post("/api/template/export", json={"template": template()}),
                 client.get("/api/template/assets.zip")):
        assert says_nothing(zipfile.ZipFile(io.BytesIO(resp.data)).read("ward.jpg"))
    keep_as_before(photo("PNG"), "logo.png")
    resp = client.post("/api/template/set-export", json={"set": kiosk_set()})
    assert says_nothing(zipfile.ZipFile(io.BytesIO(resp.data)).read("logo.png"))
    assert stored() == raw  # reading, listing and downloading change nothing


def test_the_same_file_over_one_from_before_cleans_that_one(client):
    raw = photo()
    keep_as_before(raw)
    assert open_file(client, bundle(raw)).status_code == 200
    assert says_nothing(stored())
    assert client.get("/api/template/trash").get_json()["items"] == []  # not a replace


# --- Cleaning a library from before ---------------------------------------


def test_the_count_says_how_many_and_changes_nothing(client):
    raw = photo()
    keep_as_before(raw)
    keep_as_before(photo("PNG"), "logo.png")
    keep_as_before(plain(), "plain.png")
    keep_as_before(raw, f"old.{time.time_ns()}.jpg", ".trash/replaced")
    assert client.get(POSITIONS).get_json() == {"library": 2, "deleted": 1}
    assert stored() == raw


def test_cleaning_takes_the_position_and_leaves_the_picture(client):
    raw, logo = photo(), plain()
    keep_as_before(raw)
    keep_as_before(logo, "plain.png")
    gone = keep_as_before(raw, f"old.{time.time_ns()}.jpg", ".trash/replaced")
    assert client.post(POSITIONS).get_json() == {"cleaned": 2, "failed": 0}
    assert says_nothing(stored()) and shown(stored()) == shown(raw)
    assert stored("plain.png") == logo
    with open(gone, "rb") as handle:
        assert says_nothing(handle.read())
    assert client.get(POSITIONS).get_json() == {"library": 0, "deleted": 0}
    assert not [n for n in os.listdir(config.TEMPLATE_ASSETS_FOLDER) if n.endswith(".part")]


def test_a_picture_that_would_look_different_is_left_as_it_was(client, monkeypatch):
    raw = photo()
    keep_as_before(raw)
    monkeypatch.setattr(template_api.photo_details, "strip", lambda data: plain(fmt="JPEG"))
    assert client.post(POSITIONS).get_json() == {"cleaned": 0, "failed": 1}
    assert stored() == raw


def test_a_get_never_cleans_and_another_site_cannot(client):
    raw = photo()
    keep_as_before(raw)
    client.get(POSITIONS)
    assert client.post(POSITIONS, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert stored() == raw


def test_a_version_kept_before_does_not_say_its_picture_was_replaced(client):
    raw = photo()
    keep_as_before(raw)
    shelf_url = "/api/template/shelf/a1-x"
    design = {"template": template(), "roleLabels": {}, "canvases": None, "active": 0}
    client.put(shelf_url, json={"body": design, "rev": "r1", "seen": []})
    kept = client.post(f"{shelf_url}/versions", json={"body": design, "why": "download"}).get_json()
    doc = {"assets": {"ward": hashlib.sha256(raw).hexdigest()}}
    assert client.post(POSITIONS).get_json()["cleaned"] == 1
    now = {"ward": hashlib.sha256(stored()).hexdigest()}
    assert now != doc["assets"]
    assert shelf.art_changes(doc, now)["changed"] == ["ward"]
    assert shelf.art_changes(doc, now, template_api.cleaned_digests()) is None
    assert [v["art"] for v in client.get(f"{shelf_url}/versions").get_json()["versions"]] == [None]
    assert client.post(f"{shelf_url}/versions/{kept['id']}/restore").status_code == 200
    other = {"ward": hashlib.sha256(plain()).hexdigest()}
    assert shelf.art_changes(doc, other, template_api.cleaned_digests())["changed"] == ["ward"]
