"""Pictures with a colour profile, 16-bit greys, templates with no canvas size
and device lists with gaps, through the template API."""

import copy
import importlib.util
import io
import math
from pathlib import Path

import pytest
from PIL import Image

from tests.test_template_api import TEMPLATE, decode
from wallrender.render import READABLE_MIN

PROFILES = Path(__file__).parent.parent / "wallrender" / "tests" / "icc_profiles.py"
spec = importlib.util.spec_from_file_location("icc_profiles", PROFILES)
icc_profiles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(icc_profiles)

NO_CANVAS = {k: v for k, v in dict(TEMPLATE, background={"asset": "photo"}).items() if k != "canvas"}
LONG = {"device_name": "Room-214-Science-Lab-Cart-" + "W" * 10}


def upload(client, img, name="photo.png", fmt="PNG", **save):
    buffer = io.BytesIO()
    img.save(buffer, fmt, **save)
    buffer.seek(0)
    resp = client.post("/api/template/assets", data={"file": (buffer, name)}, content_type="multipart/form-data")
    assert resp.status_code == 201


def near(got, wanted, by=3):
    return all(abs(a - b) <= by for a, b in zip(got, wanted))


def thumb(client, asset_id="photo"):
    return Image.open(io.BytesIO(client.get(f"/api/template/assets/{asset_id}/thumb").data)).convert("RGB")


@pytest.mark.parametrize("fmt,name", [("PNG", "photo.png"), ("JPEG", "photo.jpg")])
def test_a_display_p3_photo_has_one_look_in_the_preview_the_png_and_the_library(client, fmt, name):
    upload(client, Image.new("RGB", (300, 600), (200, 80, 60)), name, fmt, icc_profile=icc_profiles.DISPLAY_P3)
    body = {"template": NO_CANVAS, "values": {}}
    png = Image.open(io.BytesIO(client.post("/api/template/preview.png", json=body).data))
    shown = decode(client.post("/api/template/preview", json=body).get_json()["renders"][0]["image"])
    for img in (png, shown, thumb(client)):
        assert "icc_profile" not in img.info
        assert near(img.getpixel((5, 5)), (216, 69, 50))


def test_a_16_bit_grey_is_drawn_and_listed_at_its_level(client):
    upload(client, Image.new("I;16", (300, 600), 32768))
    png = client.post("/api/template/preview.png", json={"template": NO_CANVAS, "values": {}}).data
    assert Image.open(io.BytesIO(png)).getpixel((5, 5)) == (128, 128, 128)
    assert near(thumb(client).getpixel((5, 5)), (128, 128, 128))


# --- no canvas size --------------------------------------------------------------


@pytest.fixture(params=["left out", "null"])
def no_canvas(request, client):
    upload(client, Image.new("RGB", (1290, 2796), (11, 37, 69)))
    return copy.deepcopy(NO_CANVAS) if request.param == "left out" else dict(copy.deepcopy(NO_CANVAS), canvas=None)


def test_the_device_check_takes_the_size_from_the_picture(client, no_canvas):
    resp = client.post("/api/template/preview-batch", json={"template": no_canvas, "devices": [LONG, {}]})
    assert resp.status_code == 200
    body = resp.get_json()
    sized = client.post("/api/template/preview-batch", json={
        "template": dict(no_canvas, canvas={"width": 1290, "height": 2796}), "devices": [LONG, {}]}).get_json()
    assert body == sized
    assert body["readable_px"] == math.ceil(READABLE_MIN * 2796)
    assert body["results"][0]["warnings"] and any("device_name" in w for w in body["results"][1]["warnings"])


def test_fit_the_longest_name_takes_the_size_from_the_picture(client, no_canvas):
    ask = {"layers": [0], "devices": [LONG]}
    resp = client.post("/api/template/fit-names", json={"template": no_canvas, **ask})
    assert resp.status_code == 200
    sized = dict(no_canvas, canvas={"width": 1290, "height": 2796})
    assert resp.get_json() == client.post("/api/template/fit-names", json={"template": sized, **ask}).get_json()
    assert resp.get_json()["layers"][0]["changed"]


def test_each_roles_own_picture_gives_the_size_its_names_are_fitted_to(client):
    """With no canvas, a role with a picture of its own has a wallpaper of another size."""
    upload(client, Image.new("RGB", (1290, 2796), (11, 37, 69)))
    upload(client, Image.new("RGB", (600, 2796), (11, 37, 69)), "narrow.png")
    template = dict(copy.deepcopy(NO_CANVAS), roles={
        "attribute": "Role", "variants": {"ward": {"background": {"asset": "narrow"}}}, "default": {}})
    name = {"device_name": "Science-Lab-Cart-12"}

    def size(devices):
        (layer,) = client.post("/api/template/fit-names", json={
            "template": template, "layers": [0], "devices": devices}).get_json()["layers"]
        assert layer["fits"]
        return layer["size"]

    assert size([name, dict(name, role="ward")]) == size([dict(name, role="ward")]) < size([name])


# --- the device list's own line numbers --------------------------------------------


def test_an_unnamed_device_is_called_by_its_line_in_the_file(client):
    devices = [{"device_name": "A"}, {"asset_tag": "x"}, {"asset_tag": "y"}]
    body = client.post("/api/template/preview-batch", json={
        "template": TEMPLATE, "devices": devices, "lines": [2, 4, 7]}).get_json()
    assert [r["label"] for r in body["results"]] == ["A", "Device 4", "Device 7"]


@pytest.mark.parametrize("lines", [[2], [2, "3"], [2, 0], [2, True], "23", {}])
def test_lines_must_be_one_whole_number_for_each_device(client, lines):
    resp = client.post("/api/template/preview-batch", json={
        "template": TEMPLATE, "devices": [{}, {}], "lines": lines})
    assert resp.status_code == 400 and "lines" in resp.get_json()["error"]
