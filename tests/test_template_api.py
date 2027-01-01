"""Template mode T1: preview renders and the template asset library."""

import base64
import os
import io
import re

import pytest
from PIL import Image

import config
import wallrender
from tests.conftest import make_test_image

TEMPLATE = {
    "schema_version": 1,
    "canvas": {"width": 300, "height": 600},
    "background": {"color": "#0B2545"},
    "layers": [
        {"type": "text", "text": "{{device_name}}", "box": {"x": 0.1, "y": 0.4, "w": 0.8, "h": 0.1},
         "size": 0.04, "color": "#FFFFFF"},
    ],
}


def decode(data_url):
    # A render over a photo (an asset background) previews as a JPEG.
    assert data_url.startswith(("data:image/png;base64,", "data:image/jpeg;base64,"))
    return Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1])))


# --- preview -----------------------------------------------------------------


def test_preview_returns_a_png_and_warnings(client):
    resp = client.post("/api/template/preview", json={"template": TEMPLATE, "values": {}})
    assert resp.status_code == 200
    renders = resp.get_json()["renders"]
    assert [r["label"] for r in renders] == ["sample"]
    with decode(renders[0]["image"]) as img:
        assert img.size == (300, 600)
    assert any("device_name" in w for w in renders[0]["warnings"])


def test_preview_stress_adds_long_and_empty(client):
    resp = client.post("/api/template/preview",
                       json={"template": TEMPLATE, "values": {"device_name": "iPad"}, "stress": True})
    labels = [r["label"] for r in resp.get_json()["renders"]]
    assert labels == ["sample", "long", "empty"]


def test_invalid_template_returns_its_problems(client):
    resp = client.post("/api/template/preview", json={"template": {"schema_version": 9}, "values": {}})
    assert resp.status_code == 400
    assert any("schema_version" in p for p in resp.get_json()["problems"])


@pytest.mark.parametrize("body", [None, [], {"template": TEMPLATE}, {"template": TEMPLATE, "values": []}])
def test_malformed_request_is_400(client, body):
    resp = client.post("/api/template/preview", json=body)
    assert resp.status_code == 400


def test_missing_asset_is_422_with_the_id(client):
    template = dict(TEMPLATE, background={"asset": "nope"})
    template.pop("canvas")
    resp = client.post("/api/template/preview", json={"template": template, "values": {}})
    assert resp.status_code == 422
    assert any("nope" in p for p in resp.get_json()["problems"])


# --- asset library -----------------------------------------------------------


def image_bytes(size, fmt):
    if fmt == "PNG":
        return make_test_image(*size, fmt=fmt)
    buffer = io.BytesIO()
    Image.new("RGB", size, (255, 0, 0)).save(buffer, fmt)  # JPEG and GIF need no alpha
    buffer.seek(0)
    return buffer


def upload(client, name="logo.png", fmt="PNG", asset_id=None, size=(40, 30)):
    data = {"file": (image_bytes(size, fmt), name)}
    if asset_id is not None:
        data["id"] = asset_id
    return client.post("/api/template/assets", data=data, content_type="multipart/form-data")


def test_upload_lists_and_serves_an_asset(client):
    resp = upload(client, "Company Logo.PNG")
    assert resp.status_code == 201
    assert resp.get_json() == {"id": "company-logo", "width": 40, "height": 30}
    assert client.get("/api/template/assets").get_json()["assets"] == [
        {"id": "company-logo", "width": 40, "height": 30}
    ]
    served = client.get("/api/template/assets/company-logo")
    assert served.status_code == 200
    assert served.mimetype == "image/png"


def test_uploaded_asset_is_used_by_preview(client):
    upload(client, "bg.png", size=(60, 120))
    template = dict(TEMPLATE, background={"asset": "bg"})
    template.pop("canvas")
    resp = client.post("/api/template/preview", json={"template": template, "values": {}})
    assert resp.status_code == 200
    with decode(resp.get_json()["renders"][0]["image"]) as img:
        assert img.size == (60, 120)


def test_jpeg_is_accepted_and_replaces_a_png_of_the_same_id(client):
    upload(client, "logo.png")
    resp = upload(client, "logo.jpg", fmt="JPEG")
    assert resp.status_code == 201
    assert [a["id"] for a in client.get("/api/template/assets").get_json()["assets"]] == ["logo"]
    assert client.get("/api/template/assets/logo").mimetype == "image/jpeg"


def test_explicit_id_wins_over_the_filename(client):
    assert upload(client, "whatever.png", asset_id="brand").get_json()["id"] == "brand"


@pytest.mark.parametrize("asset_id", ["../x", "UPPER", "a" * 65, "with space"])
def test_bad_explicit_ids_are_rejected(client, asset_id):
    assert upload(client, asset_id=asset_id).status_code == 400


def test_non_png_or_jpeg_is_rejected(client):
    resp = upload(client, "pic.gif", fmt="GIF")
    assert resp.status_code == 400
    assert "PNG or JPEG" in resp.get_json()["error"]


def test_a_lying_extension_is_judged_by_content(client):
    assert upload(client, "fake.png", fmt="GIF").status_code == 400


def test_not_an_image_is_rejected(client):
    data = {"file": (io.BytesIO(b"hello"), "x.png")}
    resp = client.post("/api/template/assets", data=data, content_type="multipart/form-data")
    assert resp.status_code == 400


def test_delete_asset(client):
    upload(client, "logo.png")
    assert client.delete("/api/template/assets/logo").status_code == 204
    assert client.get("/api/template/assets").get_json()["assets"] == []
    assert client.delete("/api/template/assets/logo").status_code == 404


@pytest.mark.parametrize("asset_id", ["..", "%2e%2e%2fconfig", "UPPER"])
def test_serving_rejects_odd_ids(client, asset_id):
    assert client.get(f"/api/template/assets/{asset_id}").status_code == 404


# --- T5: export and import ---------------------------------------------------

import json  # noqa: E402
import zipfile  # noqa: E402


def logo_template(**extra):
    template = json.loads(json.dumps(TEMPLATE))
    template["name"] = "Ward iPads"
    template["layers"].append({"type": "image", "asset": "logo",
                               "box": {"x": 0.3, "y": 0.1, "w": 0.4, "h": 0.2}})
    template.update(extra)
    return template


def export(client, template):
    return client.post("/api/template/export", json={"template": template})


def test_export_zips_the_template_and_its_assets(client):
    upload(client, "logo.png")
    upload(client, "unused.png")
    resp = export(client, logo_template())
    assert resp.status_code == 200
    assert resp.mimetype == "application/zip"
    assert "ward-ipads.zip" in resp.headers["Content-Disposition"]
    with zipfile.ZipFile(io.BytesIO(resp.data)) as z:
        names = sorted(z.namelist())
        assert names == ["README.txt", "logo.png", "ward-ipads.json"]
        assert json.loads(z.read("ward-ipads.json")) == logo_template()
        assert "ward-ipads.json" in z.read("README.txt").decode()


def test_export_includes_a_background_asset(client):
    upload(client, "bg.png", size=(60, 120))
    template = logo_template(background={"asset": "bg"})
    template.pop("canvas")
    upload(client, "logo.png")
    with zipfile.ZipFile(io.BytesIO(export(client, template).data)) as z:
        assert {"bg.png", "logo.png"} <= set(z.namelist())


def test_export_of_a_missing_asset_is_422(client):
    resp = export(client, logo_template())
    assert resp.status_code == 422
    assert "logo" in json.dumps(resp.get_json())


def test_export_of_an_invalid_template_is_400(client):
    assert export(client, {"schema_version": 7}).status_code == 400


def import_file(client, data, name):
    return client.post("/api/template/import", data={"file": (io.BytesIO(data), name)},
                       content_type="multipart/form-data")


def test_export_then_import_round_trips(client, app, tmp_path):
    upload(client, "logo.png")
    bundle = export(client, logo_template()).data
    client.delete("/api/template/assets/logo")
    resp = import_file(client, bundle, "ward-ipads.zip")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["template"] == logo_template()
    assert body["assets"] == ["logo"]
    assert client.get("/api/template/assets/logo").status_code == 200


def test_import_a_plain_json_template(client):
    resp = import_file(client, json.dumps(TEMPLATE).encode(), "t.json")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["template"] == TEMPLATE and body["assets"] == []


@pytest.mark.parametrize("data", [b"{not json", b"[1, 2]", json.dumps({"schema_version": 3}).encode()])
def test_import_rejects_bad_json(client, data):
    resp = import_file(client, data, "t.json")
    assert resp.status_code == 400


def make_zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buffer.getvalue()


def png_bytes():
    return make_test_image(10, 10).getvalue()


def test_import_zip_needs_exactly_one_template(client):
    assert import_file(client, make_zip({"a.png": png_bytes()}), "x.zip").status_code == 400
    two = make_zip({"a.json": json.dumps(TEMPLATE), "b.json": json.dumps(TEMPLATE)})
    assert import_file(client, two, "x.zip").status_code == 400


def test_import_zip_never_writes_outside_the_library(client, app, tmp_path):
    """Zip-slip: entry paths are ignored; only the file name, as an asset id."""
    template = json.loads(json.dumps(TEMPLATE))
    for asset in ("evil", "ok"):  # the template uses both, so both are imported
        template["layers"].append({"type": "image", "asset": asset,
                                   "box": {"x": 0, "y": 0, "w": 0.5, "h": 0.5}})
    bundle = make_zip({"t.json": json.dumps(template), "../../evil.png": png_bytes(),
                       "nested/dir/ok.png": png_bytes()})
    resp = import_file(client, bundle, "x.zip")
    assert resp.status_code == 200
    assert sorted(resp.get_json()["assets"]) == ["evil", "ok"]
    import config
    assert sorted(os.listdir(config.TEMPLATE_ASSETS_FOLDER)) == ["evil.png", "ok.png"]
    assert not (tmp_path / "evil.png").exists()


def test_import_zip_skips_files_that_are_not_assets(client):
    bundle = make_zip({"t.json": json.dumps(TEMPLATE), "README.txt": "hi",
                       "Bad Name.png": png_bytes(), "fake.png": b"not an image"})
    resp = import_file(client, bundle, "x.zip")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["assets"] == []
    assert any("fake.png" in s for s in body["skipped"])


def test_import_zip_bomb_is_refused(client):
    huge = make_zip({"t.json": json.dumps(TEMPLATE), "big.png": b"\0" * (70 * 1024 * 1024)})
    resp = import_file(client, huge, "x.zip")
    assert resp.status_code == 400
    assert "too large" in resp.get_json()["error"]


def test_import_rejects_other_file_types(client):
    assert import_file(client, png_bytes(), "x.png").status_code == 400


# --- T6: device fit ------------------------------------------------------------


def test_preview_reports_device_fit(client):
    template = json.loads(json.dumps(TEMPLATE))
    template["canvas"] = {"width": 1290, "height": 2796}
    template["layers"].append({"type": "qr", "data": "x",
                               "box": {"x": 0.35, "y": 0.76, "w": 0.3, "h": 0.14}})
    resp = client.post("/api/template/preview", json={
        "template": template, "values": {"device_name": "iPad"},
        "devices": ["ipad-12.9", "iphone-6.7"], "screen": "lock"})
    fit = resp.get_json()["renders"][0]["device_warnings"]
    assert any("layer 1: cut off on iPad Pro 12.9-inch" in w for w in fit), fit


def test_preview_without_devices_has_no_device_warnings(client):
    resp = client.post("/api/template/preview", json={"template": TEMPLATE, "values": {}})
    assert resp.get_json()["renders"][0]["device_warnings"] == []


def test_bad_screen_kind_is_400(client):
    resp = client.post("/api/template/preview", json={
        "template": TEMPLATE, "values": {}, "devices": ["ipad-12.9"], "screen": "wat"})
    assert resp.status_code == 400


def test_export_includes_role_variant_backgrounds(client):
    upload(client, "logo.png")
    upload(client, "nursing.png")
    template = logo_template(roles={"variants": {"nursing": {"background": {"asset": "nursing"}}}})
    with zipfile.ZipFile(io.BytesIO(export(client, template).data)) as z:
        assert "nursing.png" in z.namelist()


def test_preview_as_a_role(client):
    template = json.loads(json.dumps(TEMPLATE))
    template["layers"][0]["text"] = "{{role.title}}"
    template["roles"] = {"variants": {"nursing": {"values": {"title": "Nursing"}}},
                         "default": {"values": {"title": "General"}}}
    nursing = client.post("/api/template/preview", json={"template": template, "values": {"role": "Nursing"}})
    other = client.post("/api/template/preview", json={"template": template, "values": {"role": "Other"}})
    assert nursing.status_code == other.status_code == 200
    assert nursing.get_json()["renders"][0]["image"] != other.get_json()["renders"][0]["image"]
    assert any("default" in w for w in other.get_json()["renders"][0]["warnings"])



# --- M3-3: the .brander.json package for JAWA's template store -------------------


def test_package_export_is_a_single_json_with_base64_assets(client):
    upload(client, "logo.png")
    resp = client.post("/api/template/package", json={"template": logo_template()})
    assert resp.status_code == 200
    assert "ward-ipads.brander.json" in resp.headers["Content-Disposition"]
    package = json.loads(resp.data)
    assert package["kind"] == "brander-template" and package["format"] == 1
    assert package["name"] == "Ward iPads"
    assert package["template"] == logo_template()
    assert set(package["assets"]) == {"logo"}
    assert base64.b64decode(package["assets"]["logo"]).startswith(b"\x89PNG")


def test_package_export_needs_the_assets_and_a_valid_template(client):
    assert client.post("/api/template/package", json={"template": logo_template()}).status_code == 422
    assert client.post("/api/template/package", json={"template": {"schema_version": 3}}).status_code == 400


def test_a_package_opens_back_in_the_designer(client):
    upload(client, "logo.png")
    package = client.post("/api/template/package", json={"template": logo_template()}).data
    client.delete("/api/template/assets/logo")
    resp = import_file(client, package, "ward-ipads.brander.json")
    assert resp.status_code == 200
    assert resp.get_json()["template"] == logo_template()
    assert resp.get_json()["assets"] == ["logo"]


# --- panels: a backdrop behind text -------------------------------------------


def panel_template():
    panel = {"type": "panel", "box": {"x": 0.05, "y": 0.38, "w": 0.9, "h": 0.14},
             "color": "#000000", "opacity": 0.6, "radius": 0.12}
    return dict(TEMPLATE, name="Panel", background={"color": "#F4D35E"},
                layers=[panel, dict(TEMPLATE["layers"][0])])


def test_preview_draws_a_panel_and_its_contrast_counts(client):
    bare = dict(panel_template(), background={"color": "#F4D35E"}, layers=[TEMPLATE["layers"][0]])
    values = {"device_name": "Front Desk iPad"}
    without = client.post("/api/template/preview", json={"template": bare, "values": values}).get_json()
    with_panel = client.post("/api/template/preview", json={"template": panel_template(), "values": values}).get_json()
    assert any("contrast" in w for w in without["renders"][0]["warnings"])
    assert not any("contrast" in w for w in with_panel["renders"][0]["warnings"])
    with decode(with_panel["renders"][0]["image"]) as img:
        assert img.convert("RGB").getpixel((150, 236))[0] < 120  # darkened by the panel


def test_a_panel_exports_in_the_package(client):
    import json

    resp = client.post("/api/template/package", json={"template": panel_template()})
    assert resp.status_code == 200
    package = json.loads(resp.get_data())
    assert package["template"]["layers"][0]["type"] == "panel"
    assert package["assets"] == {}


# --- a blank image layer keeps its place in the preview ----------------------


def test_an_invisible_panel_keeps_layer_numbers_and_draws_nothing(client):
    """The designer previews an image layer with no asset as an opacity-0
    panel, so warnings count the layers the page lists."""
    text = {"type": "text", "text": "{{asset_tag}}", "box": {"x": 0.1, "y": 0.4, "w": 0.8, "h": 0.1},
            "size": 0.04, "color": "#FFFFFF", "hide_if_empty": True}
    blank = {"type": "panel", "box": {"x": 0.35, "y": 0.3, "w": 0.3, "h": 0.14}, "opacity": 0}
    values = {"asset_tag": ""}
    with_blank = client.post("/api/template/preview", json={
        "template": dict(TEMPLATE, layers=[blank, text]), "values": values}).get_json()["renders"][0]
    without = client.post("/api/template/preview", json={
        "template": dict(TEMPLATE, layers=[text]), "values": values}).get_json()["renders"][0]
    assert any(w.startswith("layer 1: hidden") for w in with_blank["warnings"])
    assert without["image"] == with_blank["image"]


def test_preview_stress_renders_each_role_variant(client):
    roles = {"variants": {"reception": {"values": {"title": "Reception"}},
                          "ward3": {"values": {"title": "Ward 3"}}}}
    resp = client.post("/api/template/preview", json={
        "template": dict(TEMPLATE, roles=roles), "values": {"device_name": "iPad"}, "stress": True})
    assert resp.status_code == 200
    labels = [r["label"] for r in resp.get_json()["renders"]]
    assert labels == ["sample", "long", "empty", "role reception", "role ward3"]


def test_an_oversized_upload_is_413_json(client):
    big = b"\0" * (17 * 1024 * 1024)
    resp = client.post("/api/template/assets", data={"file": (io.BytesIO(big), "huge.png")},
                       content_type="multipart/form-data")
    assert resp.status_code == 413
    assert resp.is_json
    assert resp.get_json() == {"error": "That file is larger than 16 MB."}


# --- the wallrender release a package needs ---------------------------------------


def test_a_bold_package_asks_for_wallrender_0_12_0(client):
    template = json.loads(json.dumps(TEMPLATE))
    template["layers"][0]["weight"] = "bold"
    package = json.loads(client.post("/api/template/package", json={"template": template}).data)
    assert package["requires_wallrender"] == "0.12.0"
    assert package["wallrender"] == wallrender.__version__


def test_a_regular_package_asks_for_the_first_release(client):
    package = json.loads(client.post("/api/template/package", json={"template": TEMPLATE}).data)
    assert package["requires_wallrender"] == "0.1.0"


def test_the_preview_warns_when_a_feature_is_newer_than_the_target(client, monkeypatch):
    monkeypatch.setattr(config, "WALLRENDER_TARGET", "0.9.0")
    template = json.loads(json.dumps(TEMPLATE))
    template["layers"][0]["weight"] = "semibold"
    warnings = client.post("/api/template/preview", json={"template": template, "values": {}}) \
        .get_json()["renders"][0]["warnings"]
    assert any(w.startswith("layer 0: weight 'semibold' needs wallrender 0.12.0") and "0.9.0" in w
               for w in warnings)


def test_the_preview_does_not_warn_when_the_target_is_new_enough(client, monkeypatch):
    monkeypatch.setattr(config, "WALLRENDER_TARGET", "0.12.0")
    template = json.loads(json.dumps(TEMPLATE))
    template["layers"][0]["weight"] = "bold"
    warnings = client.post("/api/template/preview", json={"template": template, "values": {}}) \
        .get_json()["renders"][0]["warnings"]
    assert not any("needs wallrender" in w for w in warnings)


# --- preview-batch: a contact sheet of many devices ---------------------------


def test_preview_batch_returns_one_result_per_device_in_order(client):
    devices = [{"device_name": "iPad"}, {"device_name": "W" * 30}, {"device_name": "Front Desk"}]
    resp = client.post("/api/template/preview-batch", json={"template": TEMPLATE, "devices": devices})
    assert resp.status_code == 200
    results = resp.get_json()["results"]
    assert [r["label"] for r in results] == ["iPad", "W" * 30, "Front Desk"]
    assert any("shrank" in w for w in results[1]["warnings"])
    assert not any("shrank" in w for w in results[0]["warnings"])
    with decode(results[0]["thumb"]) as img:
        assert img.width <= 240


def test_preview_batch_names_each_warnings_kind_and_the_smallest_text(client):
    template = {**TEMPLATE, "layers": TEMPLATE["layers"] + [
        {"type": "text", "text": "{{asset_tag}}", "box": {"x": 0.1, "y": 0.6, "w": 0.8, "h": 0.1},
         "size": 0.03, "color": "#0C2646"}]}
    devices = [{"device_name": "iPad", "asset_tag": "A1"}, {"device_name": "W" * 30}]
    body = client.post("/api/template/preview-batch", json={"template": template, "devices": devices}).get_json()
    first, second = body["results"]
    assert len(first["kinds"]) == len(first["warnings"])
    assert first["kinds"] == ["contrast"]  # navy text on a navy background
    assert first["smallest_text"] == {"px": 18, "layer": 1}  # 0.03 of 600 px, unshrunk
    assert set(second["kinds"]) == {"missing", "shrank"}  # no asset tag; the long name shrank
    assert second["smallest_text"]["layer"] == 0
    assert second["smallest_text"]["px"] < 24  # shrank from 0.04 of 600 px
    assert body["readable_px"] == 8  # wallrender's READABLE_MIN of 600 px, rounded up
    # Text printed below its set size, whether or not that warns.
    assert first["smaller_text"] == []
    assert second["smaller_text"] == [{"layer": 0, "px": second["smallest_text"]["px"], "set_px": 24}]


@pytest.mark.parametrize("warning, kind", [
    ("layer 0: text does not fit its box even at 12px; it is cut off", "cut_off"),
    ("layer 0: text shrank to 9px, too small to read on the device; set a smallest size", "too_small"),
    ("layer 0: text shortened with \u2026 to fit its box", "shrank"),
    ("layer 1: QR colors have low contrast 1.2:1; phones need at least 3:1 to scan it", "qr"),
    ("layer 1: QR modules are only 2 px; phones may not scan it", "qr"),
    ("layer 2: hidden because {{location.building}} has no value", "missing"),
    ("no role value; the empty variant is used", "role"),
    ("role 'lab' has no variant of its own; it uses the default", "role"),
    ("layer 0: the font has no glyph for '\u2603' (\u2603); it will show as a box", "glyph"),
    ("something new", "other"),
])
def test_warning_kind(warning, kind):
    from views.template_api import warning_kind

    assert warning_kind(warning) == kind


def test_preview_batch_numbers_unnamed_devices_from_first(client):
    """The page checks a long list in chunks; an unnamed device keeps its row number."""
    resp = client.post("/api/template/preview-batch",
                       json={"template": TEMPLATE, "devices": [{}, {"device_name": "iPad"}], "first": 11})
    assert [r["label"] for r in resp.get_json()["results"]] == ["Device 11", "iPad"]


def test_preview_batch_reports_its_cpu_time_in_server_timing(client):
    """The device check's budget test reads the server's CPU time from here,
    since wall time on a busy machine says more about the load than the code."""
    resp = client.post("/api/template/preview-batch",
                       json={"template": TEMPLATE, "devices": [{"device_name": "iPad"}] * 3})
    match = re.fullmatch(r'render;dur=(\d+\.\d);desc="CPU"', resp.headers["Server-Timing"])
    assert match and float(match.group(1)) > 0


@pytest.mark.parametrize("first", [0, -1, "3", 1.5, True])
def test_preview_batch_bad_first_is_400(client, first):
    resp = client.post("/api/template/preview-batch",
                       json={"template": TEMPLATE, "devices": [{}], "first": first})
    assert resp.status_code == 400


def test_preview_batch_over_200_devices_is_400(client):
    resp = client.post("/api/template/preview-batch",
                       json={"template": TEMPLATE, "devices": [{"device_name": "x"}] * 201})
    assert resp.status_code == 400


@pytest.mark.parametrize("body", [None, {"template": TEMPLATE}, {"template": TEMPLATE, "devices": {}},
                                  {"template": TEMPLATE, "devices": ["iPad"]}])
def test_preview_batch_malformed_request_is_400(client, body):
    resp = client.post("/api/template/preview-batch", json=body)
    assert resp.status_code == 400


def test_preview_batch_invalid_template_returns_its_problems(client):
    resp = client.post("/api/template/preview-batch",
                       json={"template": {"schema_version": 9}, "devices": [{}]})
    assert resp.status_code == 400
    assert resp.get_json()["problems"]


def test_asset_upload_refuses_a_psd_named_png(client):
    """The PSD plugin never sees the file: it is not a readable PNG or JPEG."""
    from tests.conftest import make_psd_bytes

    resp = client.post("/api/template/assets",
                       data={"file": (io.BytesIO(make_psd_bytes()), "logo.png")},
                       content_type="multipart/form-data")
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "That file is not a readable PNG or JPEG image."
    assert client.get("/api/template/assets").get_json()["assets"] == []


def test_deleting_an_unknown_asset_answers_json(client):
    resp = client.delete("/api/template/assets/nope")
    assert resp.status_code == 404
    assert resp.is_json
    assert resp.get_json() == {"error": "That asset is no longer in the library."}
    served = client.get("/api/template/assets/nope")
    assert served.status_code == 404 and served.is_json


def test_api_403_404_and_405_answer_json(client):
    foreign = client.get("/api/template/assets", headers={"Host": "evil.example"})
    assert foreign.status_code == 403 and "error" in foreign.get_json()
    missing = client.get("/api/no-such-route")
    assert missing.status_code == 404 and "error" in missing.get_json()
    wrong = client.put("/api/template/assets")
    assert wrong.status_code == 405 and "error" in wrong.get_json()
    # Pages outside /api/ keep Flask's HTML answers.
    assert client.get("/no-such-page").mimetype == "text/html"


def test_import_a_bundle_rezipped_by_finder(client):
    """macOS Finder's Compress adds a folder, __MACOSX/ AppleDouble copies
    and .DS_Store. They are not a second template and not assets."""
    upload(client, "logo.png")
    with zipfile.ZipFile(io.BytesIO(export(client, logo_template()).data)) as z:
        files = {n: z.read(n) for n in z.namelist()}
    client.delete("/api/template/assets/logo")
    entries = {f"ward-ipads/{n}": data for n, data in files.items()}
    entries.update({f"__MACOSX/ward-ipads/._{n}": b"\0\5\26\7AppleDouble" for n in files})
    entries["ward-ipads/.DS_Store"] = b"\0\0\0\1Bud1"
    resp = import_file(client, make_zip(entries), "ward-ipads.zip")
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["template"] == logo_template()
    assert body["assets"] == ["logo"]
    assert body["skipped"] == []


# --- a package must fit what Open and JAWA's store accept ----------------------


def noise_png(width, height):
    """A PNG that barely compresses: about width*height*3 bytes, like a photo."""
    buffer = io.BytesIO()
    Image.frombytes("RGB", (width, height), os.urandom(width * height * 3)).save(buffer, "PNG", compress_level=0)
    return buffer.getvalue()


def photo_template(asset="photo"):
    return dict(TEMPLATE, name="Lobby", canvas={"width": 1600, "height": 2670},
                background={"asset": asset})


def upload_bytes(client, data, name):
    return client.post("/api/template/assets", data={"file": (io.BytesIO(data), name)},
                       content_type="multipart/form-data")


def test_a_12_8_mb_background_is_refused_by_name_instead_of_a_package_open_refuses(client):
    photo = noise_png(1600, 2670)
    assert 12.7e6 < len(photo) < 12.9e6
    assert upload_bytes(client, photo, "photo.png").status_code == 201
    resp = client.post("/api/template/package", json={"template": photo_template()})
    assert resp.status_code == 413
    problem = " ".join(resp.get_json()["problems"])
    assert "'photo'" in problem and "16 MB" in problem
    assert f"{len(photo) / 2**20:.1f} MB" in problem  # 12.2 MB, binary like the 16
    # The .zip still carries it, and opens.
    bundle = export(client, photo_template()).data
    assert import_file(client, bundle, "lobby.zip").status_code == 200


def test_every_package_the_export_lets_through_opens(client, app):
    from views.template_api import MAX_PACKAGE_BYTES
    assert MAX_PACKAGE_BYTES < app.config["MAX_CONTENT_LENGTH"]
    # The largest PNG whose package still fits, give or take a few rows.
    side = 1600
    height = int(MAX_PACKAGE_BYTES * 3 / 4 / (side * 3 + 1)) - 2
    photo = noise_png(side, height)
    assert upload_bytes(client, photo, "photo.png").status_code == 201
    resp = client.post("/api/template/package", json={"template": photo_template()})
    assert resp.status_code == 200
    assert MAX_PACKAGE_BYTES - 64 * 1024 < len(resp.data) <= MAX_PACKAGE_BYTES
    client.delete("/api/template/assets/photo")
    opened = import_file(client, resp.data, "a-long-template-name-for-the-multipart-header.brander.json")
    assert opened.status_code == 200, opened.get_json()
    assert opened.get_json()["assets"] == ["photo"]


def test_the_exported_package_previews_through_wallrender(client, tmp_path):
    """What Download for JAWA writes is what `wallrender preview` reads."""
    from wallrender.cli import main as wallrender_main
    upload(client, "logo.png")
    resp = client.post("/api/template/package", json={"template": logo_template()})
    assert resp.status_code == 200
    package = tmp_path / "ward-ipads.brander.json"
    package.write_bytes(resp.data)
    values = tmp_path / "device.json"
    values.write_text(json.dumps({"device_name": "Front Desk"}))
    out = tmp_path / "check.png"
    assert wallrender_main(["preview", str(package), str(values), "-o", str(out)]) == 0
    with Image.open(out) as img:
        assert img.size == (300, 600)


# --- a .zip must open again ----------------------------------------------------


def two_photo_template():
    return dict(photo_template("photo-a"), layers=[
        {"type": "image", "asset": "photo-b", "box": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.4}}])


def test_a_zip_just_over_16_mb_exports_and_opens_again(client):
    """Two 1500x2000 photos of about 8.6 MB each: the .zip is over 16 MB."""
    for name in ("photo-a.png", "photo-b.png"):
        assert upload_bytes(client, noise_png(1500, 2000), name).status_code == 201
    resp = export(client, two_photo_template())
    assert resp.status_code == 200, resp.get_json()
    assert 16 * 2**20 < len(resp.data) < 18 * 2**20
    for asset_id in ("photo-a", "photo-b"):
        client.delete(f"/api/template/assets/{asset_id}")
    opened = import_file(client, resp.data, "a-long-template-name-for-the-multipart-header.zip")
    assert opened.status_code == 200, opened.get_json()
    assert sorted(opened.get_json()["assets"]) == ["photo-a", "photo-b"]


def test_a_zip_open_would_refuse_is_refused_by_its_largest_asset(client, monkeypatch):
    import views.template_api as template_api
    small, large = noise_png(200, 200), noise_png(300, 300)
    assert upload_bytes(client, small, "photo-a.png").status_code == 201
    assert upload_bytes(client, large, "photo-b.png").status_code == 201
    # Open's limit, scaled down: these two photos are just over it.
    limit = len(small) + len(large) - 1024
    monkeypatch.setattr(template_api, "MAX_BUNDLE_BYTES", limit)
    resp = export(client, two_photo_template())
    assert resp.status_code == 413
    problem = " ".join(resp.get_json()["problems"])
    assert "'photo-b'" in problem and "'photo-a'" not in problem
    assert f"{len(large) / 2**20:.1f} MB" in problem
    assert f"{limit / 2**20:.1f} MB" in problem and "Open" in problem
    # One photo fits, and what the export lets through opens.
    template = photo_template("photo-b")
    resp = export(client, template)
    assert resp.status_code == 200
    client.delete("/api/template/assets/photo-b")
    assert import_file(client, resp.data, "lobby.zip").status_code == 200


def test_a_zip_with_more_files_than_open_reads_is_refused(client, monkeypatch):
    import views.template_api as template_api
    upload(client, "photo-a.png")
    upload(client, "photo-b.png")
    monkeypatch.setattr(template_api, "MAX_BUNDLE_ENTRIES", 3)  # the .json, README and 2 assets is 4
    resp = export(client, two_photo_template())
    assert resp.status_code == 413
    problem = " ".join(resp.get_json()["problems"])
    assert "4 files" in problem and "3" in problem


def test_open_names_its_own_limit_when_a_file_is_too_big(client, monkeypatch):
    import views.template_api as template_api
    monkeypatch.setattr(template_api, "MAX_BUNDLE_BYTES", 2**20)
    resp = import_file(client, b"x" * (2 * 2**20), "big.zip")
    assert resp.status_code == 413
    assert resp.get_json() == {"error": "That file is larger than 1 MB."}


# An upload's id comes from its file name, which the person never sees as a
# field: accented letters fold to their base letter, and a name with no usable
# letters gets the next free asset-N, so the "Asset ids use..." error is only
# ever about an id the person typed.
@pytest.mark.parametrize("name, expected", [
    ("Ñandú.png", "nandu"),
    ("Logo (1).png", "logo-1"),
    ("Café Crème.png", "cafe-creme"),
    ("Straße Ærø.png", "strasse-aero"),
    ("ロゴ.png", "asset-1"),
])
def test_upload_id_from_any_file_name(client, name, expected):
    resp = upload(client, name)
    assert resp.status_code == 201, resp.get_json()
    assert resp.get_json()["id"] == expected


def test_names_with_no_usable_letters_get_the_next_free_generated_id(client):
    assert upload(client, "ロゴ.png").get_json()["id"] == "asset-1"
    assert upload(client, "標誌.png").get_json()["id"] == "asset-2"
    assert upload(client, "🙂.png").get_json()["id"] == "asset-3"
    # A deleted id stays taken while it can still be restored, so Undo never
    # replaces a newer upload.
    assert client.delete("/api/template/assets/asset-2").status_code == 204
    assert upload(client, "логотип.png").get_json()["id"] == "asset-4"
    assert client.post("/api/template/assets/asset-2/restore?from=deleted").status_code == 200
    ids = [a["id"] for a in client.get("/api/template/assets").get_json()["assets"]]
    assert sorted(ids) == ["asset-1", "asset-2", "asset-3", "asset-4"]


def test_an_accented_name_does_not_replace_a_different_logo(client):
    upload(client, "Ñandú.png")
    assert upload(client, "and.png").get_json()["id"] == "and"
    ids = [a["id"] for a in client.get("/api/template/assets").get_json()["assets"]]
    assert sorted(ids) == ["and", "nandu"]


def test_the_asset_id_error_is_only_for_a_typed_id(client):
    resp = upload(client, "logo.png", asset_id="ロゴ")
    assert resp.status_code == 400
    assert resp.get_json()["error"].startswith("Asset ids use")
