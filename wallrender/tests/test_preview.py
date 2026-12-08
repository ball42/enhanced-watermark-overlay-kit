"""Designer feedback: lint warnings and the `wallrender preview` command."""

import json

import pytest
from PIL import Image

from wallrender import lint, render_with_lint
from wallrender.cli import main
from wallrender.render import contrast_ratio

from test_render import no_assets, text_layer, tpl


# --- lint: overflow ----------------------------------------------------------


def test_text_that_fits_gets_no_overflow_warning():
    assert lint(tpl(text_layer("Hi")), {}, no_assets) == []


def test_text_shrunk_a_lot_to_fit_is_reported():
    warnings = lint(tpl(text_layer("{{name}}")), {"name": "W" * 25}, no_assets)
    assert any("layer 0: text shrank from" in w for w in warnings), warnings


def test_text_that_cannot_fit_even_at_the_minimum_is_reported():
    narrow = text_layer("{{name}}", box=(0.45, 0.5, 0.02, 0.01))
    warnings = lint(tpl(narrow), {"name": "W" * 200}, no_assets)
    assert any("layer 0: text does not fit" in w for w in warnings), warnings


# --- lint: contrast ----------------------------------------------------------


def test_contrast_ratio_matches_wcag():
    assert contrast_ratio((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0)
    assert contrast_ratio((119, 119, 119), (255, 255, 255)) == pytest.approx(
        4.48, abs=0.01
    )


def test_low_contrast_text_is_reported():
    dim = text_layer("Hello", color="#222222")
    warnings = lint(tpl(dim), {}, no_assets)
    assert any("layer 0: low contrast" in w for w in warnings), warnings


def test_contrast_is_measured_against_what_is_behind_the_box():
    """White text on a white panel drawn by an earlier layer is unreadable,
    even though the canvas background is black."""
    panel = Image.new("RGB", (40, 40), "white")
    template = tpl(
        {"type": "image", "asset": "panel", "box": {"x": 0, "y": 0.4, "w": 1, "h": 0.3}},
        text_layer("Hello"),
    )
    assets = {"panel": panel}.__getitem__
    warnings = lint(template, {}, assets)
    assert any("layer 1: low contrast" in w for w in warnings), warnings


HALF_WHITE = {"type": "panel", "box": {"x": 0, "y": 0, "w": 0.5, "h": 1}, "color": "#FFFFFF"}


def test_contrast_is_judged_against_the_worst_part_of_a_busy_background():
    """White text over a half-white, half-black background: the mean behind
    it is mid grey, but half of the text is white on white."""
    warnings = lint(tpl(HALF_WHITE, text_layer("Front Desk iPad")), {}, no_assets)
    low = [w for w in warnings if w.startswith("layer 1: low contrast")]
    assert low, warnings
    assert low[0].startswith("layer 1: low contrast 1.0:1"), low


def test_dark_text_over_the_same_split_is_reported_too():
    warnings = lint(tpl(HALF_WHITE, text_layer("Front Desk iPad", color="#111111")), {}, no_assets)
    assert any(w.startswith("layer 1: low contrast") for w in warnings), warnings


def test_a_few_bright_specks_do_not_fail_white_text():
    """One small bright mark in a dark box (a star, a logo corner) is under
    the 5% of the box the check ignores."""
    speck = {"type": "panel", "box": {"x": 0.1, "y": 0.5, "w": 0.02, "h": 0.01}, "color": "#FFFFFF"}
    assert not any("contrast" in w for w in lint(tpl(speck, text_layer("Hi")), {}, no_assets))


def test_good_contrast_is_quiet():
    assert not any("contrast" in w for w in lint(tpl(text_layer("Hi")), {}, no_assets))


# --- lint: QR codes ----------------------------------------------------------

PHONE = {"canvas": {"width": 1290, "height": 2796}}


def qr_layer(box, **kw):
    x, y, w, h = box
    return {"type": "qr", "data": "jamf-device:42", "box": {"x": x, "y": y, "w": w, "h": h}, **kw}


def test_a_qr_box_too_small_to_draw_is_reported():
    img, warnings = render_with_lint(tpl(qr_layer((0.4, 0.5, 0.015, 0.01)), **PHONE), {}, no_assets)
    assert len(img.getcolors()) == 1  # nothing drawn
    assert "layer 0: the QR box is too small to draw the code" in warnings, warnings


def test_qr_modules_of_2px_are_reported():
    # "jamf-device:42" is a version-1 code: 21 modules plus a 2-module quiet
    # zone on each side, so 25. A 55 px box gives 2 px per module.
    warnings = lint(tpl(qr_layer((0.4, 0.5, 55 / 1290, 0.03)), **PHONE), {}, no_assets)
    assert "layer 0: QR modules are only 2 px; phones may not scan it" in warnings, warnings


def test_grey_on_grey_qr_colors_are_reported():
    grey = qr_layer((0.35, 0.7, 0.3, 0.14), color="#777777", background="#888888")
    warnings = lint(tpl(grey, **PHONE), {}, no_assets)
    assert any(w.startswith("layer 0: QR colors have low contrast 1.") for w in warnings), warnings


def test_a_translucent_qr_background_is_judged_against_the_worst_part_behind_it():
    """A quarter-opaque white QR background over a half-white, half-black
    canvas: over the mean grey it passes (about 8:1), but over the black half
    the light modules are dark grey and that half of the code will not scan."""
    qr = qr_layer((0.35, 0.7, 0.3, 0.14), background="#FFFFFF40")
    warnings = lint(tpl(HALF_WHITE, qr, **PHONE), {}, no_assets)
    low = [w for w in warnings if w.startswith("layer 1: QR colors have low contrast")]
    assert low, warnings
    assert low[0].startswith("layer 1: QR colors have low contrast 2."), low


def test_an_opaque_qr_background_over_the_same_split_is_quiet():
    qr = qr_layer((0.35, 0.7, 0.3, 0.14))
    assert lint(tpl(HALF_WHITE, qr, **PHONE), {}, no_assets) == []


def test_a_default_black_on_white_qr_is_quiet():
    assert lint(tpl(qr_layer((0.35, 0.7, 0.3, 0.14)), **PHONE), {}, no_assets) == []


# --- the CLI -----------------------------------------------------------------


@pytest.fixture()
def files(tmp_path):
    def write(template, values=None):
        t = tmp_path / "t.json"
        t.write_text(json.dumps(template))
        v = tmp_path / "v.json"
        v.write_text(json.dumps(values or {}))
        return str(t), str(v), str(tmp_path / "out.png")

    return write


def test_preview_writes_the_png(files, capsys):
    t, v, out = files(tpl(text_layer("{{name}}")), {"name": "iPad"})
    assert main(["preview", t, v, "-o", out]) == 0
    with Image.open(out) as img:
        assert img.size == (400, 800)
    assert "wrote" in capsys.readouterr().out


def test_preview_prints_warnings_but_still_writes(files, capsys):
    t, v, out = files(tpl(text_layer("{{name}}")), {})
    assert main(["preview", t, v, "-o", out]) == 0
    err = capsys.readouterr().err
    assert "no value for {{name}}" in err
    with Image.open(out):
        pass


def test_strict_fails_on_warnings(files):
    t, v, out = files(tpl(text_layer("{{name}}")), {})
    assert main(["preview", t, v, "-o", out, "--strict"]) == 3


def test_invalid_template_exits_1_and_writes_nothing(files, capsys):
    t, v, out = files({"schema_version": 99}, {})
    assert main(["preview", t, v, "-o", out]) == 1
    assert "schema_version" in capsys.readouterr().err
    with pytest.raises(FileNotFoundError):
        open(out)


def test_unreadable_values_file_exits_1(files, tmp_path, capsys):
    t, _, out = files(tpl(text_layer("x")))
    bad = tmp_path / "bad.json"
    bad.write_text("{nope")
    assert main(["preview", t, str(bad), "-o", out]) == 1
    assert "bad.json" in capsys.readouterr().err


def test_assets_load_from_the_template_folder_by_default(files, tmp_path):
    Image.new("RGB", (50, 50), "red").save(tmp_path / "logo.png")
    template = tpl({"type": "image", "asset": "logo", "box": {"x": 0, "y": 0, "w": 1, "h": 1}})
    t, v, out = files(template)
    assert main(["preview", t, v, "-o", out]) == 0
    with Image.open(out) as img:
        assert img.getpixel((200, 400)) == (255, 0, 0)


def test_assets_option_and_containment(files, tmp_path):
    elsewhere = tmp_path / "art"
    elsewhere.mkdir()
    Image.new("RGB", (50, 50), "blue").save(elsewhere / "logo.png")
    template = tpl({"type": "image", "asset": "logo", "box": {"x": 0, "y": 0, "w": 1, "h": 1}})
    t, v, out = files(template)
    assert main(["preview", t, v, "-o", out, "--assets", str(elsewhere)]) == 0
    with Image.open(out) as img:
        assert img.getpixel((200, 400)) == (0, 0, 255)


def test_missing_asset_exits_1(files, capsys):
    template = tpl({"type": "image", "asset": "nope", "box": {"x": 0, "y": 0, "w": 1, "h": 1}})
    t, v, out = files(template)
    assert main(["preview", t, v, "-o", out]) == 1
    assert "nope" in capsys.readouterr().err


def test_shipped_example_previews_cleanly(tmp_path):
    import os

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = str(tmp_path / "ex.png")
    code = main([
        "preview",
        os.path.join(here, "examples", "brander-basic.json"),
        os.path.join(here, "examples", "sample-device.json"),
        "-o", out, "--strict",
    ])
    assert code == 0


def test_cli_numbers_layers_from_1_with_the_designers_label(files, capsys):
    template = tpl(text_layer("Hi"), text_layer("{{device_name}}"))
    t, v, out = files(template, {"device_name": "W" * 25})
    assert main(["preview", t, v, "-o", out]) == 0
    err = capsys.readouterr().err
    assert "warning: layer 2 (text: {{device_name}}): text shrank" in err, err
    assert "layer 1" not in err


def test_shipped_example_stress_names_the_first_layer_from_1(tmp_path, capsys):
    import os

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    main(["preview", os.path.join(here, "examples", "brander-basic.json"),
          os.path.join(here, "examples", "sample-device.json"),
          "-o", str(tmp_path / "x.png"), "--stress"])
    err = capsys.readouterr().err
    assert "layer 1 (text: {{device_name}})" in err, err
    assert "layer 0" not in err


# --- the CLI: device fit -----------------------------------------------------


def _example(name):
    import os

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(here, "examples", name)


def test_devices_option_reports_an_ipad_crop_and_fails_strict(tmp_path, capsys):
    code = main(["preview", _example("brander-basic.json"), _example("sample-device.json"),
                 "-o", str(tmp_path / "x.png"), "--devices", "ipad-12.9", "--strict"])
    captured = capsys.readouterr()
    assert code == 3
    assert "cut off on iPad Pro 12.9-inch" in captured.err, captured.err
    assert "warning: layer " in captured.err  # 1-based, with the layer's label


def test_devices_that_fit_keep_strict_green(files, capsys):
    t, v, out = files(tpl(text_layer("Hi")))
    assert main(["preview", t, v, "-o", out, "--devices", "iphone-6.7", "--strict"]) == 0, \
        capsys.readouterr().err


def test_a_both_screens_template_is_checked_on_each(files, capsys):
    template = tpl(text_layer("Hi", box=(0.1, 0.9, 0.8, 0.08)), screen="both")
    t, v, out = files(template)
    main(["preview", t, v, "-o", out, "--devices", "iphone-6.7"])
    assert ", home screen" in capsys.readouterr().err


def test_devices_all_and_unknown_ids(tmp_path, capsys):
    args = ["preview", _example("brander-basic.json"), _example("sample-device.json"),
            "-o", str(tmp_path / "x.png")]
    assert main(args + ["--devices", "all"]) == 0
    assert "iPad Pro 11-inch" in capsys.readouterr().err
    with pytest.raises(SystemExit) as stop:
        main(args + ["--devices", "ipad-99"])
    assert stop.value.code == 2
    assert "ipad-99" in capsys.readouterr().err


def test_screen_option_checks_the_home_screen(files, capsys):
    # A box at the very bottom of an iPhone canvas: the home screen's dock covers it.
    template = tpl(text_layer("Hi", box=(0.1, 0.9, 0.8, 0.08)))
    t, v, out = files(template)
    main(["preview", t, v, "-o", out, "--devices", "iphone-6.7", "--screen", "home"])
    assert "under the" in capsys.readouterr().err


def test_devices_command_lists_the_profiles(capsys):
    assert main(["devices"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 6
    assert lines[0].startswith("iphone-6.7")


def test_stress_help_names_the_role_renders(capsys):
    with pytest.raises(SystemExit):
        main(["preview", "--help"])
    help_text = " ".join(capsys.readouterr().out.split())
    assert "OUT-role-<key>" in help_text


# --- a .brander.json package (what EWOK exports and JAWA stores) -------------


def write_package(tmp_path, template, assets, name="basic.brander.json", **extra):
    import base64
    package = {"kind": "brander-template", "format": 1, "name": template.get("name", "T"),
               "template": template,
               "assets": {i: base64.b64encode(data).decode("ascii") for i, data in assets.items()},
               **extra}
    path = tmp_path / name
    path.write_text(json.dumps(package))
    return str(path)


def png_bytes(color):
    import io

    buffer = io.BytesIO()
    Image.new("RGB", (50, 50), color).save(buffer, "PNG")
    return buffer.getvalue()


LOGO_FULL = {"type": "image", "asset": "logo", "box": {"x": 0, "y": 0, "w": 1, "h": 1}}


def test_preview_renders_a_package_with_its_embedded_assets(tmp_path, capsys):
    package = write_package(tmp_path, tpl(LOGO_FULL), {"logo": png_bytes("red")})
    values = tmp_path / "v.json"
    values.write_text("{}")
    out = str(tmp_path / "p.png")
    assert main(["preview", package, str(values), "-o", out]) == 0, capsys.readouterr().err
    with Image.open(out) as img:
        assert img.size == (400, 800)
        assert img.getpixel((200, 400)) == (255, 0, 0)


def test_the_shipped_example_previews_from_a_package(tmp_path, capsys):
    """The exact case the package could not open: brander-basic, packaged."""
    import os

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, "examples", "brander-basic.json")) as handle:
        template = json.load(handle)
    package = write_package(tmp_path, template, {})
    out = str(tmp_path / "p.png")
    code = main(["preview", package, os.path.join(here, "examples", "sample-device.json"),
                 "-o", out, "--strict"])
    err = capsys.readouterr().err
    assert code == 0, err
    assert "schema_version" not in err
    with Image.open(out) as img:
        assert img.size == (template["canvas"]["width"], template["canvas"]["height"])


def test_an_assets_folder_overrides_the_packages_copy(tmp_path):
    art = tmp_path / "art"
    art.mkdir()
    Image.new("RGB", (50, 50), "blue").save(art / "logo.png")
    package = write_package(tmp_path, tpl(LOGO_FULL), {"logo": png_bytes("red")})
    values = tmp_path / "v.json"
    values.write_text("{}")
    out = str(tmp_path / "p.png")
    assert main(["preview", package, str(values), "-o", out, "--assets", str(art)]) == 0
    with Image.open(out) as img:
        assert img.getpixel((200, 400)) == (0, 0, 255)


def test_a_package_stress_run_uses_the_embedded_assets(tmp_path, capsys):
    package = write_package(tmp_path, tpl(LOGO_FULL, text_layer("{{device_name}}")),
                            {"logo": png_bytes("red")})
    values = tmp_path / "v.json"
    values.write_text(json.dumps({"device_name": "Front Desk"}))
    out = str(tmp_path / "p.png")
    main(["preview", package, str(values), "-o", out, "--stress"])
    assert "error" not in capsys.readouterr().err
    with Image.open(tmp_path / "p-empty.png") as img:
        assert img.getpixel((200, 250)) == (255, 0, 0)


def test_a_package_asset_that_is_not_base64_exits_1(tmp_path, capsys):
    path = tmp_path / "bad.brander.json"
    path.write_text(json.dumps({"kind": "brander-template", "format": 1, "template": tpl(LOGO_FULL),
                                "assets": {"logo": "not base64!"}}))
    values = tmp_path / "v.json"
    values.write_text("{}")
    out = tmp_path / "p.png"
    assert main(["preview", str(path), str(values), "-o", str(out)]) == 1
    assert "'logo'" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("kind", ["wallrender-set", "something-else", ""])
def test_other_json_with_a_kind_is_not_a_template_or_package(tmp_path, capsys, kind):
    path = tmp_path / "other.json"
    path.write_text(json.dumps({"kind": kind, **tpl(text_layer("Hi"))}))
    values = tmp_path / "v.json"
    values.write_text("{}")
    out = tmp_path / "p.png"
    assert main(["preview", str(path), str(values), "-o", str(out)]) == 1
    err = capsys.readouterr().err
    assert "not a template or package" in err
    assert "schema_version" not in err
    assert not out.exists()


def test_a_package_of_an_unknown_format_is_refused_plainly(tmp_path, capsys):
    path = write_package(tmp_path, tpl(text_layer("Hi")), {}, format=2)
    values = tmp_path / "v.json"
    values.write_text("{}")
    assert main(["preview", path, str(values), "-o", str(tmp_path / "p.png")]) == 1
    assert "format 2" in capsys.readouterr().err
