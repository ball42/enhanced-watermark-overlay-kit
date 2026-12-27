"""-o that can't be written says why in one line (EWOK-159)."""

import json

import pytest

from wallrender.cli import main


@pytest.fixture()
def inputs(tmp_path):
    template = tmp_path / "t.json"
    template.write_text(json.dumps({"schema_version": 1, "canvas": {"width": 100, "height": 100},
                                    "background": {"color": "#000000"}, "layers": []}))
    values = tmp_path / "v.json"
    values.write_text("{}")
    return str(template), str(values)


def one_error_line(capsys):
    lines = capsys.readouterr().err.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("error: ")
    return lines[0]


@pytest.mark.parametrize("name", ["o", "o.txt"])
def test_wrong_ending(tmp_path, inputs, capsys, name):
    out = str(tmp_path / name)
    assert main(["preview", *inputs, "-o", out]) == 1
    line = one_error_line(capsys)
    assert out in line and ".png" in line


def test_missing_folder(tmp_path, inputs, capsys):
    out = str(tmp_path / "nowhere" / "o.png")
    assert main(["preview", *inputs, "-o", out]) == 1
    line = one_error_line(capsys)
    assert out in line and "create the folder" in line


def test_output_is_a_folder(tmp_path, inputs, capsys):
    out = tmp_path / "d.png"
    out.mkdir()
    assert main(["preview", *inputs, "-o", str(out)]) == 1
    assert str(out) in one_error_line(capsys)


@pytest.mark.parametrize("name", ["o.png", "o.jpg", "o.JPEG"])
def test_endings_that_work(tmp_path, inputs, name):
    assert main(["preview", *inputs, "-o", str(tmp_path / name)]) == 0


def test_set_preview_says_it_too(tmp_path, inputs, capsys):
    tset = str(tmp_path / "s.json")
    assert main(["set", "add", inputs[0], "ipad-square", "-o", tset]) == 0
    capsys.readouterr()
    out = str(tmp_path / "nowhere" / "o.png")
    assert main(["set", "preview", tset, inputs[1], "-o", out]) == 1
    assert "create the folder" in one_error_line(capsys)
