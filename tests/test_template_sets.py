"""Template sets in the designer's API: the frames beside the stage, one
.zip for the whole set, and opening that .zip (or the set file) again."""

import base64
import io
import json
import zipfile

from PIL import Image

from wallrender import sets as wsets
from tests.conftest import make_test_image

TEMPLATE = {
    "schema_version": 1,
    "name": "Kiosk",
    "canvas": {"width": 1290, "height": 2796},
    "background": {"color": "#0B2545"},
    "layers": [
        {"type": "image", "asset": "logo", "box": {"x": 0.4, "y": 0.12, "w": 0.2, "h": 0.09}},
        {"type": "text", "text": "{{device_name}}", "box": {"x": 0.08, "y": 0.54, "w": 0.84, "h": 0.05},
         "size": 0.028, "color": "#FFFFFF"},
        {"type": "qr", "data": "jamf-device:{{jss_id}}", "box": {"x": 0.35, "y": 0.68, "w": 0.3, "h": 0.14}},
    ],
}
VALUES = {"device_name": "Front Desk iPhone", "jss_id": 42}


def kiosk_set(qr_on_ipad=None):
    tset = wsets.add_canvas(json.loads(json.dumps(TEMPLATE)), "ipad-square")
    if qr_on_ipad:
        tset["canvases"][1]["layers"]["2"] = {"box": qr_on_ipad}
    return tset


def upload_logo(client):
    data = make_test_image(40, 20).getvalue()
    resp = client.post("/api/template/assets", data={"file": (io.BytesIO(data), "logo.png")},
                       content_type="multipart/form-data")
    assert resp.status_code == 201, resp.get_json()


def import_file(client, data, name, **form):
    return client.post("/api/template/import", data={"file": (io.BytesIO(data), name), **form},
                       content_type="multipart/form-data")


# --- the frames beside the stage ---------------------------------------------


def test_set_preview_renders_every_canvas_small(client):
    upload_logo(client)
    resp = client.post("/api/template/set-preview", json={"set": kiosk_set(), "values": VALUES})
    assert resp.status_code == 200, resp.get_json()
    canvases = resp.get_json()["canvases"]
    assert [c["id"] for c in canvases] == ["iphone", "ipad-square"]
    for c, full in zip(canvases, [(1290, 2796), (2732, 2732)]):
        with Image.open(io.BytesIO(base64.b64decode(c["image"].split(",", 1)[1]))) as img:
            assert max(img.size) <= 1000  # not the 7 MB full-size render
            assert abs(img.width / img.height - full[0] / full[1]) < 0.01
        assert c["description"].startswith(f"{full[0]}×{full[1]} wallpaper")
        assert "Front Desk iPhone" in c["description"]


def test_set_preview_names_own_positions_and_every_box(client):
    upload_logo(client)
    own = {"x": 0.78, "y": 0.76, "w": 0.17, "h": 0.17}
    resp = client.post("/api/template/set-preview", json={"set": kiosk_set(own), "values": VALUES})
    ipad = resp.get_json()["canvases"][1]
    assert ipad["own"] == [2]
    expanded = wsets.expand(kiosk_set(own))[1]["template"]
    assert ipad["boxes"] == [layer["box"] for layer in expanded["layers"]]
    assert ipad["boxes"][2] == own


def test_set_preview_lints_each_canvas_with_the_kind_of_each_warning(client):
    """A name squeezed on the iPad only warns on the iPad, so the page can
    show it while the iPhone is being edited."""
    upload_logo(client)
    tset = kiosk_set()
    tset["canvases"][1]["layers"]["1"] = {"box": {"x": 0.45, "y": 0.54, "w": 0.06, "h": 0.05}}
    resp = client.post("/api/template/set-preview", json={"set": tset, "values": VALUES})
    iphone, ipad = resp.get_json()["canvases"]
    assert iphone["warnings"] == [] and iphone["kinds"] == []
    assert any(w.startswith("layer 1:") for w in ipad["warnings"]), ipad["warnings"]
    assert len(ipad["kinds"]) == len(ipad["warnings"])
    assert set(ipad["kinds"]) <= {"shrank", "cut_off", "too_small"}


def test_set_preview_skips_the_canvas_the_page_renders(client):
    upload_logo(client)
    resp = client.post("/api/template/set-preview",
                       json={"set": kiosk_set(), "values": VALUES, "skip": ["iphone"]})
    iphone, ipad = resp.get_json()["canvases"]
    assert "image" not in iphone and iphone["boxes"]  # boxes still come back
    assert ipad["image"]


def test_set_preview_draws_the_background_being_worked_on_where_it_is_shared(client):
    upload_logo(client)
    picture = io.BytesIO()
    Image.new("RGB", (1200, 900), (200, 200, 200)).save(picture, "PNG")
    picture.seek(0)
    assert client.post("/api/template/assets", data={"file": (picture, "lobby.png")}).status_code == 201
    tset = kiosk_set()
    tset["template"]["background"] = {"asset": "lobby"}
    tset = wsets.add_canvas(tset, "ipad-portrait")
    tset["canvases"][2]["background"] = {"color": "#204060"}  # its own: not the one being worked on
    art = {"source": "lobby", "settings": {"x": 0.5, "y": 0.5, "zoom": 1, "darken": 50, "blur": 0,
                                           "tint": {"color": "#0B2545", "strength": 0}}}

    def corners(**more):
        resp = client.post("/api/template/set-preview", json={"set": tset, "values": VALUES, **more})
        assert resp.status_code == 200, resp.get_json()
        images = [Image.open(io.BytesIO(base64.b64decode(c["image"].split(",", 1)[1]))).convert("RGB")
                  for c in resp.get_json()["canvases"]]
        return [image.getpixel((2, 2)) for image in images]

    def near(got, want):
        return all(abs(a - b) <= 4 for a, b in zip(got, want))

    saved, working = corners(), corners(adjust=art)
    assert near(saved[1], (200, 200, 200)) and near(saved[2], (32, 64, 96))
    assert near(working[0], (100, 100, 100)) and near(working[1], (100, 100, 100))
    assert near(working[2], (32, 64, 96))


def test_set_preview_says_why_a_background_can_not_be_drawn(client):
    art = {"source": "nowhere", "settings": {}}
    resp = client.post("/api/template/set-preview", json={"set": kiosk_set(), "values": VALUES, "adjust": art})
    assert resp.status_code == 400 and resp.get_json()["problems"]


def test_set_preview_refuses_a_broken_set(client):
    tset = kiosk_set()
    tset["canvases"][1]["layers"]["9"] = {"box": {"x": 0, "y": 0, "w": 0.1, "h": 0.1}}
    resp = client.post("/api/template/set-preview", json={"set": tset, "values": VALUES})
    assert resp.status_code == 400
    assert any("layer 10 does not exist" in p for p in resp.get_json()["problems"])
    assert client.post("/api/template/set-preview", json={"set": TEMPLATE, "values": {}}).status_code == 400


# --- one download for the set ------------------------------------------------


def test_set_export_is_one_zip_with_a_template_per_canvas(client):
    upload_logo(client)
    tset = kiosk_set({"x": 0.78, "y": 0.76, "w": 0.17, "h": 0.17})
    resp = client.post("/api/template/set-export", json={"set": tset})
    assert resp.status_code == 200, resp.get_json()
    assert "kiosk-set.zip" in resp.headers["Content-Disposition"]
    with zipfile.ZipFile(io.BytesIO(resp.data)) as z:
        assert sorted(z.namelist()) == ["README.txt", "kiosk-ipad-square.json", "kiosk-iphone.json",
                                        "kiosk.set.json", "logo.png"]
        expanded = {c["id"]: c["template"] for c in wsets.expand(tset)}
        assert json.loads(z.read("kiosk-iphone.json")) == expanded["iphone"]
        assert json.loads(z.read("kiosk-ipad-square.json")) == expanded["ipad-square"]
        assert json.loads(z.read("kiosk.set.json")) == tset
        readme = z.read("README.txt").decode()
        assert "kiosk-ipad-square.json: iPad (square)" in readme


def test_set_export_of_a_missing_asset_is_422(client):
    resp = client.post("/api/template/set-export", json={"set": kiosk_set()})
    assert resp.status_code == 422
    assert "logo" in json.dumps(resp.get_json())


# --- opening a set again -----------------------------------------------------


def test_a_set_zip_opens_again_as_the_set(client):
    upload_logo(client)
    tset = kiosk_set({"x": 0.78, "y": 0.76, "w": 0.17, "h": 0.17})
    bundle = client.post("/api/template/set-export", json={"set": tset}).data
    client.delete("/api/template/assets/logo")
    resp = import_file(client, bundle, "kiosk-set.zip")
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["set"] == tset
    assert body["template"] == tset["template"]
    assert body["assets"] == ["logo"]
    assert client.get("/api/template/assets/logo").status_code == 200


def test_a_set_zip_takes_a_background_only_one_canvas_uses(client):
    upload_logo(client)
    data = make_test_image(60, 60).getvalue()
    client.post("/api/template/assets", data={"file": (io.BytesIO(data), "square-bg.png")},
                content_type="multipart/form-data")
    tset = kiosk_set()
    tset["canvases"][1]["background"] = {"asset": "square-bg"}
    bundle = client.post("/api/template/set-export", json={"set": tset}).data
    for asset in ("logo", "square-bg"):
        client.delete(f"/api/template/assets/{asset}")
    body = import_file(client, bundle, "kiosk-set.zip").get_json()
    assert sorted(body["assets"]) == ["logo", "square-bg"]


def test_a_set_zip_open_would_refuse_is_refused_by_its_largest_asset(client, monkeypatch):
    import views.template_api as template_api
    upload_logo(client)
    monkeypatch.setattr(template_api, "MAX_BUNDLE_BYTES", 2048)
    resp = client.post("/api/template/set-export", json={"set": kiosk_set()})
    assert resp.status_code == 413
    problem = " ".join(resp.get_json()["problems"])
    assert "'logo'" in problem and "Open takes at most" in problem


def test_a_bare_set_file_opens_as_the_set(client):
    tset = kiosk_set()
    resp = import_file(client, json.dumps(tset).encode(), "kiosk.set.json")
    assert resp.status_code == 200
    assert resp.get_json()["set"] == tset


def test_a_broken_set_file_says_why(client):
    tset = kiosk_set()
    tset["canvases"][1]["layers"]["0"] = {"text": "not a layout field"}
    resp = import_file(client, json.dumps(tset).encode(), "kiosk.set.json")
    assert resp.status_code == 400
    body = resp.get_json()
    assert body["error"] == "That template set cannot be used."
    assert any("may only change" in p for p in body["problems"])


def test_a_set_zip_asks_before_replacing_a_library_asset(client):
    upload_logo(client)
    bundle = client.post("/api/template/set-export", json={"set": kiosk_set()}).data
    client.delete("/api/template/assets/logo")
    other = make_test_image(40, 20, color=(0, 0, 255)).getvalue()
    client.post("/api/template/assets", data={"file": (io.BytesIO(other), "logo.png")},
                content_type="multipart/form-data")
    resp = import_file(client, bundle, "kiosk-set.zip")
    assert resp.status_code == 409
    assert resp.get_json()["conflicts"] == ["logo"]
    kept = import_file(client, bundle, "kiosk-set.zip", replace="no").get_json()
    assert kept["kept"] == ["logo"] and kept["set"]["canvases"][1]["id"] == "ipad-square"


def test_an_opened_set_is_one_design_on_the_shelf(client):
    """What the file places on its first canvas becomes the design itself, so
    the first canvas has no boxes of its own."""
    tset = kiosk_set({"x": 0.78, "y": 0.76, "w": 0.17, "h": 0.17})
    moved = {"x": 0.2, "y": 0.2, "w": 0.6, "h": 0.05}
    tset["canvases"][0]["layers"] = {"1": {"box": moved}}
    tset["canvases"][0]["background"] = {"color": "#112233"}
    answer = import_file(client, json.dumps(tset).encode(), "kiosk.set.json").get_json()
    design = answer["design"]
    first, ipad = design["canvases"]
    assert first["layers"] == {} and "background" not in first
    assert ipad == tset["canvases"][1]
    assert design["template"]["layers"][1]["box"] == moved
    assert design["template"]["background"] == {"color": "#112233"}
    assert design["template"]["canvas"] == first["canvas"] == tset["canvases"][0]["canvas"]
    assert answer["set"] == tset  # the file's own set is as it was
    assert client.get(f"/api/template/shelf/{answer['card']['id']}").get_json()["body"] == design


def test_the_page_offers_the_set_canvases(client):
    html = client.get("/template").get_data(as_text=True)
    start = html.index('id="setCanvases">') + len('id="setCanvases">')
    offered = json.loads(html[start:html.index("</script>", start)])
    assert [c["id"] for c in offered["canvases"]] == list(wsets.CANVASES)
    assert offered["max"] == wsets.MAX_CANVASES


# --- the device check covers every canvas -----------------------------------


def squeezed_set():
    """The kiosk set with no logo, its name layer narrow on the iPad only."""
    template = json.loads(json.dumps(TEMPLATE))
    template["layers"] = template["layers"][1:]
    tset = wsets.add_canvas(template, "ipad-square")
    tset["canvases"][1]["layers"]["0"] = {"box": {"x": 0.47, "y": 0.54, "w": 0.06, "h": 0.05}}
    return tset


def test_preview_batch_checks_each_device_on_every_canvas_of_a_set(client):
    devices = [{"device_name": "Front Desk iPhone", "jss_id": 1}, {"device_name": "Lab", "jss_id": 2}]
    resp = client.post("/api/template/preview-batch", json={"set": squeezed_set(), "devices": devices})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert [c["id"] for c in body["canvases"]] == ["iphone", "ipad-square"]
    assert [c["label"] for c in body["canvases"]] == ["iPhone (portrait)", "iPad (square)"]
    first = body["results"][0]
    assert first["label"] == "Front Desk iPhone"
    iphone, ipad = first["canvases"]
    assert iphone["warnings"] == [] and iphone["kinds"] == []
    assert ipad["warnings"] and set(ipad["kinds"]) & {"shrank", "cut_off", "too_small"}
    assert all(w.startswith("layer 0:") for w in ipad["warnings"])
    # The thumbnail is of a canvas that warns, and says which.
    assert first["thumb_canvas"] == 1
    with Image.open(io.BytesIO(base64.b64decode(first["thumb"].split(",", 1)[1]))) as img:
        assert img.width == img.height  # the square iPad, not the tall iPhone
    # The smallest text is named by its canvas, against that canvas's readable size.
    small = first["smallest_text"]
    assert small["canvas"] == 1 and small["layer"] == 0
    assert small["readable_px"] == body["canvases"][1]["readable_px"]
    smaller = [t for t in first["smaller_text"] if t["canvas"] == 1]
    assert [(t["layer"], t["px"]) for t in smaller] == [(0, small["px"])]
    assert smaller[0]["set_px"] > small["px"]


def test_preview_batch_refuses_a_set_and_a_template_together_or_a_bad_set(client):
    tset = squeezed_set()
    both = client.post("/api/template/preview-batch",
                       json={"set": tset, "template": tset["template"], "devices": [{}]})
    assert both.status_code == 400
    bad = client.post("/api/template/preview-batch", json={"set": {"kind": "nope"}, "devices": [{}]})
    assert bad.status_code == 400
    assert bad.get_json()["problems"]
