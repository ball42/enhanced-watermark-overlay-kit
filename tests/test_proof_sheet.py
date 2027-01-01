"""The proof sheet's PDF: what the page sends is what the file shows, page by page."""

import base64
import io
import re
import time

import pytest
from PIL import Image

from utils import proof_sheet
from views.template_api import PROOF_MAX

URL = "/api/template/proof-sheet.pdf"
BLUE = (20, 60, 160)


def thumb(color=BLUE, size=(215, 466), fmt="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, fmt)
    return f"data:image/{fmt.lower()};base64," + base64.b64encode(buffer.getvalue()).decode()


def device(name="Front Desk 01", ok=True, **more):
    return {"name": name, "ok": ok, "state": "Fits" if ok else "Text cut off", "thumb": thumb(), **more}


def sheet(groups=None, **more):
    groups = groups or [{"name": "North Hall", "ok": True, "count": "1 device", "summary": "all fit", "devices": [device()]}]
    return {"title": "Kiosk wallpaper v4", "count": "1 device", "ok": True, "summary": "all fit",
            "facts": "Checked January 1, 2027", "notes": [], "groups": groups, **more}


def pages(pdf):
    """Each page's picture, taken back out of the file."""
    found = re.findall(rb"/Subtype /Image.*?stream\r?\n(.*?)\r?\nendstream", pdf, re.S)
    return [Image.open(io.BytesIO(data), formats=("JPEG",)).convert("RGB") for data in found]


def near(image, color, by=24):
    """How many pixels are about this colour."""
    data = image.tobytes()
    return sum(all(abs(data[i + c] - color[c]) < by for c in range(3)) for i in range(0, len(data), 3 * 7))


def test_the_pdf_has_letter_pages_and_the_wallpaper_on_them(client):
    resp = client.post(URL, json=sheet())
    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert resp.data.startswith(b"%PDF-")
    assert resp.headers["X-Proof-Pages"] == "1"
    assert re.search(rb"/MediaBox \[ 0 0 612(\.0)? 792(\.0)? \]", resp.data)
    assert "Kiosk wallpaper v4".encode("utf-16-be") in resp.data or b"Kiosk wallpaper v4" in resp.data
    (page,) = pages(resp.data)
    tile = (page.width // proof_sheet.ACROSS) * 2 * (page.width // proof_sheet.ACROSS)
    assert near(page, BLUE) * 7 > tile * 0.5


def test_every_device_gets_a_place_over_as_many_pages_as_it_takes(client):
    groups = [{"name": name, "ok": True, "count": "40 devices", "summary": "all fit",
               "devices": [device(f"{name} {n}") for n in range(40)]} for name in ("North Hall", "South Hall")]
    resp = client.post(URL, json=sheet(groups))
    out = pages(resp.data)
    assert len(out) == int(resp.headers["X-Proof-Pages"]) > 2
    one = near(pages(client.post(URL, json=sheet()).data)[0], BLUE)
    assert sum(near(p, BLUE) for p in out) == pytest.approx(80 * one, rel=0.03)


def test_a_wide_wallpaper_gets_fewer_across(client):
    def width(size):
        groups = [{"name": "", "ok": True, "count": "", "summary": "", "devices": [device(thumb=thumb(size=size))]}]
        page = pages(client.post(URL, json=sheet(groups)).data)[0]
        return max(sum(abs(page.getpixel((x, y))[2] - 160) < 24 and page.getpixel((x, y))[0] < 60
                       for x in range(page.width)) for y in range(0, page.height, 20))
    assert width((240, 180)) > 1.3 * width((215, 466))


def test_a_long_name_wraps_inside_its_tile_and_says_when_it_is_cut():
    type_ = proof_sheet.Type()
    font = type_(22, "Bold")
    for name in ("North Hall East Entrance Visitor Registration Kiosk iPhone 06 by the stairs", "W" * 90, "", "a\nb"):
        lines = proof_sheet.wrap(name, font, 220, 3)
        assert len(lines) <= 3
        assert all(font.getlength(line) <= 220 for line in lines)
    assert proof_sheet.wrap("W" * 90, font, 220, 3)[-1].endswith("…")
    assert "  " not in " ".join(proof_sheet.wrap("Harbor Clinic Second Floor Waiting Area Check-in Kiosk", font, 220, 3))
    assert proof_sheet.wrap("Front Desk 01", font, 220, 3) == ["Front Desk 01"]


def test_300_devices_make_a_pdf_within_budget(client):
    groups = [{"name": f"Building {b}", "ok": True, "count": "30 devices", "summary": "all fit",
               "devices": [device(f"Building {b} Front Desk {n}") for n in range(30)]} for b in range(10)]
    body = sheet(groups)
    started = time.thread_time()
    resp = client.post(URL, json=body)
    spent = time.thread_time() - started
    assert resp.status_code == 200
    assert len(resp.data) < 12_000_000
    assert spent < 6, f"{spent:.1f} s of CPU for 300 devices"


@pytest.mark.parametrize("change", [
    {"title": 3}, {"groups": []}, {"groups": "x"}, {"groups": [3]}, {"notes": "x"}, {"notes": [1]}, {"ok": "yes"},
    {"groups": [{"name": "A", "ok": True, "count": "", "summary": "", "devices": []}]},
    {"groups": [{"name": "A", "ok": True, "count": "", "summary": "", "devices": ["x"]}]},
    {"groups": [{"name": "A", "ok": True, "count": "", "summary": "", "devices": [{"name": "x"}]}]},
    {"groups": [{"name": "A", "ok": True, "count": "", "summary": "", "devices": [device(thumb="https://example.com/a.png")]}]},
    {"groups": [{"name": "A", "ok": True, "count": "", "summary": "", "devices": [device(thumb="data:image/png;base64,AAAA")]}]},
    {"groups": [{"name": "A", "ok": True, "count": "", "summary": "", "devices": [device(thumb=thumb(size=(3000, 3000)))]}]},
])
def test_a_body_that_is_not_a_sheet_is_refused_in_words(client, change):
    resp = client.post(URL, json={**sheet(), **change})
    assert resp.status_code == 400
    assert resp.get_json()["error"]


def test_a_picture_cut_short_is_refused(client):
    buffer = io.BytesIO()
    Image.effect_noise((215, 466), 90).convert("RGB").save(buffer, "PNG")
    cut = "data:image/png;base64," + base64.b64encode(buffer.getvalue()[:20_000]).decode()
    groups = [{"name": "A", "ok": True, "count": "", "summary": "", "devices": [device(thumb=cut)]}]
    assert client.post(URL, json=sheet(groups)).status_code == 400


def test_more_devices_than_a_check_takes_are_refused(client):
    one = device()
    groups = [{"name": "A", "ok": True, "count": "", "summary": "", "devices": [one] * (PROOF_MAX + 1)}]
    resp = client.post(URL, json=sheet(groups))
    assert resp.status_code == 400
    assert str(PROOF_MAX) in resp.get_json()["error"]


def test_the_page_checks_as_many_devices_as_a_sheet_holds():
    from pathlib import Path
    script = (Path(__file__).resolve().parent.parent / "static/js/template.js").read_text(encoding="utf-8")
    assert f"const FLEET_MAX = {PROOF_MAX};" in script


# --- Names the PDF's font can't print -----------------------------------------

CANT = "/api/template/proof-sheet/unprintable"


def test_the_names_the_pdf_cannot_print_are_told_apart(client):
    texts = ["Front Desk 01", "受付 1", "קבלה", "Café Zoë Ünal", "Приёмная", "a\nb\xa0c", "", "受付 1"]
    resp = client.post(CANT, json={"texts": texts})
    assert resp.status_code == 200
    assert resp.get_json() == {"texts": ["受付 1", "קבלה"]}


@pytest.mark.parametrize("body", [None, [], {}, {"texts": "x"}, {"texts": [1]}, {"texts": ["x" * 501]},
                                  {"texts": ["x"] * 2000}])
def test_a_list_of_names_that_is_not_one_is_refused(client, body):
    resp = client.post(CANT, json=body)
    assert resp.status_code == 400
    assert resp.get_json()["error"]


def test_the_pdf_itself_says_it_shows_boxes(client, monkeypatch):
    seen = []
    make = proof_sheet.make
    monkeypatch.setattr(proof_sheet, "make", lambda made: seen.append(made["notes"]) or make(made))
    for name in ("Front Desk 01", "受付 1"):
        groups = [{"name": "North Hall", "ok": True, "count": "1 device", "summary": "fits", "devices": [device(name)]}]
        assert client.post(URL, json=sheet(groups)).status_code == 200
    assert seen[0] == []
    assert seen[1] == ["This PDF can't print every character in 1 of its names: it shows boxes there. "
                       "Print the sheet from EWOK to get them all."]
