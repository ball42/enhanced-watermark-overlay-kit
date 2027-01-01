"""With Screen set to Home screen, a layer where iOS puts the app icons gets a
note, which is not a warning."""

import pytest

from tests.test_template_api import TEMPLATE
from utils.icon_area import icon_area, icon_notes
from wallrender.devices import device_profiles

PHONE = (1290, 2796)
PROFILES = {p["id"]: p for p in device_profiles()}


def design(*boxes):
    return {"layers": [{"type": "text", "text": "x", "box": dict(zip("xywh", box))} for box in boxes]}


def preview(client, screen, devices=("iphone-6.7",), box=(0.1, 0.5, 0.8, 0.1)):
    template = {**TEMPLATE, "canvas": {"width": 1290, "height": 2796},
                "layers": [{**TEMPLATE["layers"][0], "box": dict(zip("xywh", box))}]}
    resp = client.post("/api/template/preview", json={
        "template": template, "values": {"device_name": "Kiosk 1"}, "devices": list(devices), "screen": screen})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["renders"][0]


def test_a_layer_in_the_icon_area_gets_a_note_and_no_warning(client):
    render = preview(client, "home")
    assert render["icon_notes"] == ["layer 0: may sit under app icons on every selected device"]
    assert render["device_warnings"] == []


def test_the_lock_screen_has_no_icons(client):
    assert preview(client, "lock")["icon_notes"] == []


def test_no_device_selected_says_nothing(client):
    assert preview(client, "home", devices=())["icon_notes"] == []


def test_a_layer_in_the_dock_or_status_bar_alone_gets_no_note():
    zones = {z["label"]: z["box"] for z in PROFILES["iphone-6.7"]["zones"]["portrait"]["home"]}
    dock = zones["Dock"][1]
    bar = zones["Status bar"][3]
    template = design((0.1, dock, 0.8, 0.1), (0.1, 0, 0.8, bar), (0.1, dock - 0.05, 0.8, 0.1))
    assert icon_notes(template, PHONE, ["iphone-6.7"]) == ["layer 2: may sit under app icons on every selected device"]


def test_only_some_devices_are_named_each_once():
    # An iPhone SE crops this canvas, so its icons start lower on it than a 6.7-inch's.
    top = icon_area(PROFILES["iphone-se"], "portrait", PHONE)[1]
    template = design((0.1, top - 0.02, 0.8, 0.015))
    notes = icon_notes(template, PHONE, ["iphone-6.7", "iphone-se", "iphone-se", "nope"])
    assert notes == ["layer 0: may sit under app icons on iPhone 6.7-inch (Plus, Pro Max)"]


@pytest.mark.parametrize("device", PROFILES)
def test_the_area_is_between_the_status_bar_and_the_dock_on_every_device(device):
    profile = PROFILES[device]
    for turn in profile["zones"]:
        w, h = profile["screen"] if turn == "portrait" else profile["screen"][::-1]
        x0, y0, x1, y1 = icon_area(profile, turn, (w, h))
        status, dock = profile["zones"][turn]["home"]
        assert (x0, y0, x1, y1) == pytest.approx((0, status["box"][3], 1, dock["box"][1]))
