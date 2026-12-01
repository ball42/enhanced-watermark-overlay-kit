"""Template sets: one design on several canvases (iPhone and iPad), with
shared layers and per-canvas positions."""

import io
import json
import zipfile

import pytest
from PIL import Image

from wallrender import validate
from wallrender.cli import main
from wallrender.sets import (CANVASES, SetError, add_canvas, expand, own_positions, set_text, validate_set)

IPHONE = {
    "schema_version": 1,
    "name": "Kiosk",
    "canvas": {"width": 1290, "height": 2796},
    "background": {"color": "#0B2545"},
    "layers": [
        {"type": "text", "text": "{{device_name}}", "box": {"x": 0.08, "y": 0.54, "w": 0.84, "h": 0.05},
         "size": 0.028, "color": "#FFFFFF", "align": "center"},
        {"type": "qr", "data": "jamf-device:{{jss_id}}", "box": {"x": 0.35, "y": 0.68, "w": 0.3, "h": 0.14}},
    ],
}
VALUES = {"device_name": "Front Desk iPhone", "jss_id": 42}


def px(box, canvas):
    return (box["w"] * canvas["width"], box["h"] * canvas["height"])


def test_adding_ipad_square_to_an_iphone_template_lays_out_a_second_canvas():
    tset = add_canvas(IPHONE, "ipad-square")
    assert [c["id"] for c in tset["canvases"]] == ["iphone", "ipad-square"]
    assert validate_set(tset) == []
    iphone, ipad = expand(tset)
    assert iphone["template"]["canvas"] == {"width": 1290, "height": 2796}
    assert ipad["template"]["canvas"] == {"width": 2732, "height": 2732}
    assert ipad["label"] == "iPad (square)"
    for template in (iphone["template"], ipad["template"]):
        assert validate(template) == []
    # The QR keeps its pixel shape (still square) and its place, scaled to fit.
    qr_phone = px(IPHONE["layers"][1]["box"], IPHONE["canvas"])
    qr_pad = px(ipad["template"]["layers"][1]["box"], ipad["template"]["canvas"])
    assert qr_pad[0] / qr_pad[1] == pytest.approx(qr_phone[0] / qr_phone[1], rel=0.01)
    box = ipad["template"]["layers"][1]["box"]
    assert box["x"] + box["w"] / 2 == pytest.approx(0.5, abs=0.001)
    assert box["y"] + box["h"] / 2 == pytest.approx(0.68 + 0.07, abs=0.001)
    # Text keeps its printed size in pixels relative to the shorter fit.
    assert ipad["template"]["layers"][0]["size"] == pytest.approx(0.028 * 2796 * (2732 / 2796) / 2732)


def test_every_preset_fits_inside_its_canvas():
    for canvas_id in CANVASES:
        if canvas_id == "iphone":
            continue
        tset = add_canvas(IPHONE, canvas_id)
        for canvas in expand(tset):
            assert validate(canvas["template"]) == [], canvas_id


def test_a_linked_layer_follows_a_move_on_the_first_canvas():
    tset = add_canvas(IPHONE, "ipad-square")
    tset["template"]["layers"][0]["box"] = {"x": 0.08, "y": 0.2, "w": 0.84, "h": 0.05}
    ipad = expand(tset)[1]["template"]["layers"][0]["box"]
    assert ipad["y"] + ipad["h"] / 2 == pytest.approx(0.225, abs=0.001)


def test_editing_shared_text_once_changes_every_canvas():
    tset = set_text(add_canvas(IPHONE, "ipad-square"), 0, "{{device_name}} · Ward 3")
    assert [c["template"]["layers"][0]["text"] for c in expand(tset)] == ["{{device_name}} · Ward 3"] * 2


def test_a_position_set_on_the_ipad_only_stays_on_the_ipad():
    tset = add_canvas(IPHONE, "ipad-square")
    assert own_positions(tset, "ipad-square") == []
    tset["canvases"][1]["layers"]["1"] = {"box": {"x": 0.8, "y": 0.8, "w": 0.15, "h": 0.15}}
    iphone, ipad = expand(tset)
    assert iphone["template"]["layers"][1]["box"] == IPHONE["layers"][1]["box"]
    assert ipad["template"]["layers"][1]["box"] == {"x": 0.8, "y": 0.8, "w": 0.15, "h": 0.15}
    assert own_positions(tset, "ipad-square") == [1]
    assert own_positions(tset, "iphone") == []


def test_the_set_is_checked_before_anything_is_rendered():
    tset = add_canvas(IPHONE, "ipad-square")
    tset["canvases"][1]["layers"]["7"] = {"box": {"x": 0, "y": 0, "w": 1, "h": 1}}
    tset["canvases"][1]["layers"]["0"] = {"text": "not a layout field"}
    tset["canvases"].append(dict(tset["canvases"][0]))
    problems = validate_set(tset)
    assert "iPad (square): layer 8 does not exist" in problems
    assert "iPad (square): layer 1 may only change ['box', 'min_size', 'size'], not ['text']" in problems
    assert "canvas id 'iphone' is used twice" in problems
    with pytest.raises(SetError):
        expand(tset)


def test_an_invalid_per_canvas_box_names_the_canvas():
    tset = add_canvas(IPHONE, "ipad-square")
    tset["canvases"][1]["layers"]["1"] = {"box": {"x": 0.9, "y": 0.9, "w": 0.5, "h": 0.5}}
    assert any(p.startswith("iPad (square): layer 2:") and "inside the canvas" in p for p in validate_set(tset))


def test_a_broken_first_canvas_is_reported_not_raised():
    tset = add_canvas(IPHONE, "ipad-square")
    tset["canvases"][0]["layers"] = {"1": {"box": {"x": "left", "y": 0, "w": 1, "h": 1}}}
    problems = validate_set(tset)
    assert len(problems) == 1 and problems[0].startswith("iPhone (portrait): layer 2: box needs numeric")


def test_adding_a_canvas_twice_is_refused():
    with pytest.raises(SetError, match="already has"):
        add_canvas(add_canvas(IPHONE, "ipad-square"), "ipad-square")
    with pytest.raises(SetError, match="unknown canvas"):
        add_canvas(IPHONE, "watch")


def test_a_template_with_no_canvas_cannot_start_a_set():
    no_canvas = {**IPHONE, "background": {"asset": "photo"}}
    del no_canvas["canvas"]
    with pytest.raises(SetError, match="canvas"):
        add_canvas(no_canvas, "ipad-square")


# --- the command line ----------------------------------------------------------


def write(path, data):
    path.write_text(json.dumps(data))
    return str(path)


def test_cli_add_preview_and_export_the_whole_set(tmp_path, capsys):
    template = write(tmp_path / "kiosk.json", IPHONE)
    values = write(tmp_path / "device.json", VALUES)
    set_path = str(tmp_path / "kiosk.set.json")
    assert main(["set", "add", template, "ipad-square", "-o", set_path]) == 0
    assert "iPad (square)" in capsys.readouterr().out

    # Move the QR on the iPad only, as a designer would in the set file.
    tset = json.loads(open(set_path).read())
    tset["canvases"][1]["layers"]["1"] = {"box": {"x": 0.75, "y": 0.75, "w": 0.2, "h": 0.2}}
    write(tmp_path / "kiosk.set.json", tset)

    out = str(tmp_path / "sheet.png")
    assert main(["set", "preview", set_path, values, "-o", out]) == 0
    printed = capsys.readouterr().out
    sheet = Image.open(out)
    assert sheet.width > sheet.height  # side by side
    assert Image.open(tmp_path / "sheet-iphone.png").size == (1290, 2796)
    assert Image.open(tmp_path / "sheet-ipad-square.png").size == (2732, 2732)
    assert "layer 2 (qr: jamf-device:{{jss_id}}): iPad (square) position" in printed
    assert "layer 1 (text: {{device_name}}): linked to iPhone (portrait)" in printed

    bundle = str(tmp_path / "kiosk.zip")
    assert main(["set", "export", set_path, "-o", bundle]) == 0
    with zipfile.ZipFile(bundle) as z:
        names = sorted(z.namelist())
        assert names == ["README.txt", "kiosk-ipad-square.json", "kiosk-iphone.json", "kiosk.set.json"]
        pad = json.loads(z.read("kiosk-ipad-square.json"))
        assert validate(pad) == [] and pad["canvas"]["width"] == 2732
        assert pad["layers"][1]["box"] == {"x": 0.75, "y": 0.75, "w": 0.2, "h": 0.2}
        readme = z.read("README.txt").decode()
        assert "kiosk-iphone.json" in readme and "kiosk-ipad-square.json" in readme


def test_cli_export_carries_the_assets_every_canvas_uses(tmp_path):
    logo = io.BytesIO()
    Image.new("RGB", (8, 8), "#FFFFFF").save(logo, "PNG")
    (tmp_path / "logo.png").write_bytes(logo.getvalue())
    with_logo = {**IPHONE, "layers": IPHONE["layers"] + [
        {"type": "image", "asset": "logo", "box": {"x": 0.4, "y": 0.1, "w": 0.2, "h": 0.1}}]}
    set_path = str(tmp_path / "kiosk.set.json")
    assert main(["set", "add", write(tmp_path / "kiosk.json", with_logo), "ipad-square", "-o", set_path]) == 0
    bundle = str(tmp_path / "kiosk.zip")
    assert main(["set", "export", set_path, "-o", bundle]) == 0
    with zipfile.ZipFile(bundle) as z:
        assert "logo.png" in z.namelist()


def test_cli_refuses_a_broken_set_and_writes_nothing(tmp_path, capsys):
    tset = add_canvas(IPHONE, "ipad-square")
    tset["canvases"][1]["layers"]["9"] = {"box": {"x": 0, "y": 0, "w": 1, "h": 1}}
    set_path = write(tmp_path / "broken.set.json", tset)
    bundle = tmp_path / "out.zip"
    assert main(["set", "export", set_path, "-o", str(bundle)]) == 1
    assert "layer 10 does not exist" in capsys.readouterr().err
    assert not bundle.exists()
