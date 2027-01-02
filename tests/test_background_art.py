"""Background art made in the designer: a photo of the library cropped to the
canvas, darkened, blurred and tinted, drawn behind the layers while it is
worked on, and kept as an ordinary asset that can be worked on again."""

import base64
import io
import json
import os
import zipfile

import pytest
from PIL import Image

import config
from utils import background_art, photo_details
from views import template_api

CANVAS = {"width": 300, "height": 600}
PLAIN = {"x": 0.5, "y": 0.5, "zoom": 1, "darken": 0, "blur": 0, "tint": {"color": "#0B2545", "strength": 0}}


def settings(**changes):
    return {**PLAIN, **changes}


def halves(width=1200, height=600, left=(250, 250, 250), right=(10, 10, 10)):
    """A picture with a light left half and a dark right half."""
    image = Image.new("RGB", (width, height), left)
    image.paste(right, (width // 2, 0, width, height))
    return image


def upload(client, name="lobby", image=None, fmt="PNG"):
    buffer = io.BytesIO()
    (image or halves()).save(buffer, fmt)
    buffer.seek(0)
    response = client.post("/api/template/assets", data={"file": (buffer, f"{name}.{fmt.lower()}")})
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def template(background=None, **more):
    return {"schema_version": 1, "name": "Lobby", "canvas": dict(CANVAS),
            "background": background or {"color": "#808080"},
            "layers": [{"type": "text", "text": "{{device_name}}", "box": {"x": 0.1, "y": 0.4, "w": 0.8, "h": 0.1},
                        "size": 0.05, "color": "#FFFFFF"}], **more}


def preview(client, adjust=None, t=None, **more):
    return client.post("/api/template/preview", json={
        "template": t or template(), "values": {"device_name": "Kiosk"}, "adjust": adjust, **more})


def drawn(answer):
    url = answer.get_json()["renders"][0]["image"]
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")


def save(client, source="lobby", canvas=None, over=None, **changes):
    return client.post("/api/template/backgrounds", json={
        "source": source, "canvas": canvas or CANVAS, "settings": settings(**changes), "over": over})


def library(client):
    return {a["id"]: a for a in client.get("/api/template/assets").get_json()["assets"]}


def near(pixel, want, by=4):
    return all(abs(a - b) <= by for a, b in zip(pixel, want))


# --- The picture itself ---------------------------------------------------

def test_the_crop_keeps_the_canvas_shape_and_follows_x():
    source = halves()
    left = background_art.draw(source, (300, 600), settings(x=0))
    right = background_art.draw(source, (300, 600), settings(x=1))
    assert left.size == right.size == (300, 600)
    assert near(left.getpixel((150, 300)), (250, 250, 250))
    assert near(right.getpixel((150, 300)), (10, 10, 10))


def test_zoom_takes_a_smaller_part():
    assert background_art.crop_box((1200, 600), (300, 600), settings()) == (450, 0, 750, 600)
    assert background_art.crop_box((1200, 600), (300, 600), settings(zoom=2)) == (525, 150, 675, 450)
    assert background_art.crop_box((1200, 600), (300, 600), settings(x=1, y=0, zoom=2)) == (1050, 0, 1200, 300)


def test_darken_30_leaves_70_percent_and_tint_moves_toward_its_colour():
    grey = Image.new("RGB", (300, 600), (200, 200, 200))
    assert near(background_art.draw(grey, (300, 600), settings(darken=30)).getpixel((9, 9)), (140, 140, 140), 1)
    tinted = background_art.draw(grey, (300, 600), settings(tint={"color": "#FF0000", "strength": 50}))
    assert near(tinted.getpixel((9, 9)), (228, 100, 100), 1)


@pytest.mark.parametrize("blur", [5, 40, 100])
def test_blur_softens_an_edge_the_same_share_on_any_canvas(blur):
    def width_of_edge(size):
        row = background_art.draw(halves(1200, 1200), size, settings(blur=blur)).convert("L")
        line = [row.getpixel((x, size[1] // 2)) for x in range(size[0])]
        return sum(30 < v < 230 for v in line) / size[0]

    small, large = width_of_edge((400, 400)), width_of_edge((1600, 1600))
    assert small > 0
    assert abs(small - large) < 0.02


def test_a_plain_blur_changes_no_flat_colour_up_to_the_edges():
    flat = background_art.draw(Image.new("RGB", (900, 900), (90, 120, 30)), (300, 600), settings(blur=100))
    assert near(flat.getpixel((0, 0)), (90, 120, 30), 1)
    assert near(flat.getpixel((299, 599)), (90, 120, 30), 1)


# --- The preview while it is worked on ------------------------------------

def test_the_preview_draws_the_picture_behind_the_layers(client):
    upload(client)
    answer = preview(client, {"source": "lobby", "settings": settings(x=1)})
    assert answer.status_code == 200, answer.get_json()
    assert near(drawn(answer).getpixel((5, 5)), (10, 10, 10), 6)
    assert answer.get_json()["adjust"] == {"shown": True}
    assert list(library(client)) == ["lobby"]  # nothing was kept


def test_the_contrast_warning_goes_as_the_picture_darkens(client):
    upload(client, image=Image.new("RGB", (900, 900), (170, 170, 170)))
    kinds = [preview(client, {"source": "lobby", "settings": settings(darken=d)}).get_json()["renders"][0]["kinds"]
             for d in (0, 60)]
    assert "contrast" in kinds[0]
    assert "contrast" not in kinds[1]


def test_darken_and_tint_cost_no_new_crop_or_blur(client, monkeypatch):
    upload(client)
    drawn_again = []
    real = background_art.soften
    monkeypatch.setattr(background_art, "soften", lambda *a: drawn_again.append(a) or real(*a))
    for darken in (0, 10, 20):
        preview(client, {"source": "lobby", "settings": settings(blur=20, darken=darken)})
    assert len(drawn_again) == 1
    preview(client, {"source": "lobby", "settings": settings(blur=21, darken=20)})
    assert len(drawn_again) == 2


def test_a_photo_replaced_under_the_same_name_is_never_drawn_stale(client):
    upload(client)
    adjust = {"source": "lobby", "settings": settings(x=0)}
    preview(client, adjust)
    upload(client, image=Image.new("RGB", (1200, 600), (0, 90, 0)))
    assert near(drawn(preview(client, adjust)).getpixel((5, 5)), (0, 90, 0), 6)


def test_a_backdrop_is_worked_out_over_the_picture_on_screen(client):
    upload(client, image=Image.new("RGB", (900, 900), (255, 255, 255)))
    answer = client.post("/api/template/backdrop", json={
        "template": template({"color": "#000000"}), "values": {"device_name": "Kiosk"}, "index": 0,
        "adjust": {"source": "lobby", "settings": settings()}})
    assert answer.status_code == 200
    assert answer.get_json()["panel"]


def test_download_preview_gives_the_same_picture(client):
    upload(client)
    answer = client.post("/api/template/preview.png", json={
        "template": template(), "values": {"device_name": "Kiosk"},
        "adjust": {"source": "lobby", "settings": settings(x=1)}})
    assert near(Image.open(io.BytesIO(answer.data)).convert("RGB").getpixel((5, 5)), (10, 10, 10), 1)


def check(client, adjust=None, **body):
    return client.post("/api/template/preview-batch", json={
        "devices": [{"device_name": "Kiosk"}], **({"adjust": adjust} if adjust is not None else {}),
        **(body or {"template": template()})})


def thumb(answer, n=0):
    assert answer.status_code == 200, answer.get_json()
    url = answer.get_json()["results"][n]["thumb"]
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")


def test_a_device_check_draws_the_picture_on_screen(client):
    upload(client)
    light = {"source": "lobby", "settings": settings(x=0)}
    answer = check(client, light)
    assert near(thumb(answer).getpixel((3, 3)), (250, 250, 250), 6)
    assert "contrast" in answer.get_json()["results"][0]["kinds"]
    dark = check(client, {"source": "lobby", "settings": settings(x=0, darken=80)})
    assert near(thumb(dark).getpixel((3, 3)), (50, 50, 50), 6)
    assert dark.get_json()["results"][0]["kinds"] == []


def two_canvases(**second):
    first = template({"color": "#102030"})
    return {"kind": "wallrender-set", "set_version": 1, "name": "Lobby", "template": first,
            "canvases": [{"id": "iphone", "label": "iPhone", "canvas": dict(CANVAS), "layers": {}},
                         {"id": "ipad", "label": "iPad", "canvas": {"width": 600, "height": 600}, "layers": {}, **second}]}


def warned(answer):
    assert answer.status_code == 200, answer.get_json()
    return ["contrast" in c["kinds"] for c in answer.get_json()["results"][0]["canvases"]]


def test_a_set_is_checked_with_it_on_the_canvases_that_show_it(client):
    upload(client, image=halves(left=(250, 250, 250), right=(250, 250, 250)))
    light = {"source": "lobby", "settings": settings()}
    own = {"background": {"color": "#102030"}}
    assert warned(check(client, set=two_canvases())) == [False, False]
    assert warned(check(client, light, set=two_canvases())) == [True, True]
    assert warned(check(client, light, set=two_canvases(**own))) == [True, False]
    assert warned(check(client, light, set=two_canvases(**own), adjust_canvas=1)) == [False, True]


@pytest.mark.parametrize("canvas", [-1, 1, "0", True, 1.0])
def test_a_check_for_a_canvas_that_is_not_there_is_refused(client, canvas):
    upload(client)
    answer = check(client, {"source": "lobby", "settings": settings()}, template=template(), adjust_canvas=canvas)
    assert answer.status_code == 400 and "adjust_canvas" in answer.get_json()["error"]


def test_a_device_check_of_a_gone_picture_says_so(client):
    answer = check(client, {"source": "lobby", "settings": settings()})
    assert answer.status_code == 404 and "no longer" in answer.get_json()["error"]


def test_a_role_with_its_own_background_is_said_to_hide_it(client):
    upload(client)
    t = template(roles={"attribute": "Role", "variants": {"desk": {"background": {"color": "#112233"}}}})
    answer = preview(client, {"source": "lobby", "settings": settings()}, t)
    assert answer.status_code == 200, answer.get_json()
    assert answer.get_json()["adjust"] == {"shown": True}
    answer = client.post("/api/template/preview", json={
        "template": t, "values": {"device_name": "Kiosk", "role": "desk"},
        "adjust": {"source": "lobby", "settings": settings()}})
    assert answer.get_json()["adjust"] == {"shown": False}


BAD = [
    None, [], "dark", {}, settings(darken="30"), settings(darken=-1), settings(darken=91), settings(blur=101),
    settings(zoom=0.5), settings(zoom=9), settings(x=1.5), settings(y=True), settings(x=float("nan")),
    settings(tint=None), settings(tint={"color": "red", "strength": 5}), settings(tint={"color": "#112233"}),
    settings(tint={"color": "#112233", "strength": 101}), settings(extra=1), settings(zoom=10 ** 400),
]


@pytest.mark.parametrize("bad", BAD, ids=range(len(BAD)))
def test_settings_that_are_not_ours_are_refused_in_words(client, bad):
    upload(client)
    for answer in (
        preview(client, {"source": "lobby", "settings": bad}),
        client.post("/api/template/backgrounds", json={"source": "lobby", "canvas": CANVAS, "settings": bad}),
    ):
        assert answer.status_code == 400
        said = answer.get_json()
        assert (said.get("error") or said["problems"][0]).endswith(".")


@pytest.mark.parametrize("adjust", ["x", 5, [], {"source": 3}, {"source": "../x", "settings": PLAIN}])
def test_an_adjustment_of_the_wrong_shape_is_refused(client, adjust):
    assert preview(client, adjust).status_code in (400, 404)


def test_a_source_that_is_gone_says_so(client):
    assert preview(client, {"source": "lobby", "settings": settings()}).status_code == 404
    answer = save(client)
    assert answer.status_code == 404
    assert answer.get_json()["error"] == template_api.GONE


@pytest.mark.parametrize("canvas", [{}, None, {"width": 0, "height": 5}, {"width": 9000, "height": 9000},
                                    {"width": "300", "height": 600}, {"width": True, "height": 600}])
def test_a_canvas_out_of_reach_is_refused(client, canvas):
    upload(client)
    answer = client.post("/api/template/backgrounds", json={"source": "lobby", "canvas": canvas, "settings": PLAIN})
    assert answer.status_code == 400


def test_a_template_with_no_canvas_cannot_be_cropped_to(client):
    upload(client)
    t = template({"asset": "lobby"})
    del t["canvas"]
    answer = preview(client, {"source": "lobby", "settings": settings()}, t)
    assert answer.status_code == 400
    assert "canvas" in answer.get_json()["problems"][0]


# --- Kept in the library, to work on again --------------------------------

def test_saved_as_an_ordinary_asset_of_the_canvas_size_with_its_settings(client):
    upload(client)
    answer = save(client, x=1, darken=30, blur=10)
    assert answer.status_code == 201, answer.get_json()
    assert answer.get_json()["id"] == "lobby-bg"
    made = library(client)["lobby-bg"]
    assert (made["width"], made["height"]) == (300, 600)
    assert made["made"] == {"source": "lobby", "original": "there", "canvas": CANVAS,
                            "settings": settings(x=1, darken=30, blur=10)}
    assert "made" not in library(client)["lobby"]
    assert os.path.isfile(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "lobby-bg.jpg"))
    # wallrender needs nothing new to draw it, and draws what the preview showed.
    shown = drawn(preview(client, {"source": "lobby", "settings": settings(x=1, darken=30, blur=10)}))
    kept = drawn(preview(client, t=template({"asset": "lobby-bg"})))
    for at in ((5, 5), (290, 590), (20, 300)):
        assert near(shown.getpixel(at), kept.getpixel(at))


def test_the_next_one_gets_a_free_name_and_the_photo_is_never_written_over(client):
    upload(client)
    before = open(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "lobby.png"), "rb").read()
    assert [save(client).get_json()["id"] for _ in range(3)] == ["lobby-bg", "lobby-bg-2", "lobby-bg-3"]
    assert save(client, over="lobby").get_json()["id"] == "lobby-bg-4"
    assert open(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "lobby.png"), "rb").read() == before


def test_a_long_name_still_makes_a_usable_id(client):
    upload(client, "l" * 64)
    ids = [save(client, source="l" * 64).get_json()["id"] for _ in range(2)]
    assert len(set(ids)) == 2
    assert all(len(i) <= 64 for i in ids)


def test_a_deleted_name_waiting_in_the_trash_is_not_taken(client):
    upload(client)
    save(client)
    client.delete("/api/template/assets/lobby-bg")
    assert save(client, darken=50).get_json()["id"] == "lobby-bg-2"


def test_saving_over_keeps_the_old_one_with_its_own_settings(client):
    upload(client)
    save(client, darken=10)
    answer = save(client, over="lobby-bg", darken=60)
    assert answer.status_code == 201
    assert answer.get_json() == {**answer.get_json(), "id": "lobby-bg", "replaced": True}
    assert library(client)["lobby-bg"]["made"]["settings"]["darken"] == 60
    client.delete("/api/template/assets/lobby-bg")
    assert client.post("/api/template/assets/lobby-bg/restore?from=replaced").status_code == 200
    assert library(client)["lobby-bg"]["made"]["settings"]["darken"] == 10


def test_the_same_again_replaces_nothing(client):
    upload(client)
    save(client)
    assert save(client, over="lobby-bg").get_json()["replaced"] is False


def test_over_one_that_is_gone_makes_a_new_one(client):
    upload(client)
    save(client)
    client.delete("/api/template/assets/lobby-bg")
    answer = save(client, over="lobby-bg", darken=20)
    assert answer.status_code == 201
    assert answer.get_json()["id"] == "lobby-bg-2"


def test_an_original_replaced_or_deleted_is_said(client):
    upload(client)
    save(client)
    upload(client, image=halves(left=(0, 90, 0)))
    assert library(client)["lobby-bg"]["made"]["original"] == "changed"
    client.delete("/api/template/assets/lobby")
    assert library(client)["lobby-bg"]["made"]["original"] == "gone"


def test_a_picture_uploaded_under_its_name_has_no_settings(client):
    upload(client)
    save(client)
    upload(client, "lobby-bg")
    assert "made" not in library(client)["lobby-bg"]


def test_a_damaged_record_loses_the_settings_not_the_library(client):
    upload(client)
    save(client)
    path = os.path.join(config.TEMPLATE_ASSETS_FOLDER, template_api.MADE)
    for junk in ("{", "[]", json.dumps({k: 5 for k in json.load(open(path))}),
                 json.dumps({k: {**v, "settings": {"zoom": "x"}} for k, v in json.load(open(path)).items()})):
        open(path, "w").write(junk)
        assert {"lobby", "lobby-bg"} <= set(library(client))
        assert "made" not in library(client)["lobby-bg"]
        if junk == "{":
            save(client, over="lobby-bg", darken=5)  # and it is written afresh
            assert library(client)["lobby-bg-2"]["made"]["settings"]["darken"] == 5


def test_a_sideways_photo_is_cropped_upright(client):
    image = halves()
    exif = Image.Exif()
    exif[0x0112] = 6  # a quarter turn clockwise to show: the left half is on top
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=exif, quality=95)
    buffer.seek(0)
    client.post("/api/template/assets", data={"file": (buffer, "phone.jpg")})
    top = drawn(preview(client, {"source": "phone", "settings": settings(y=0)}))
    assert near(top.getpixel((5, 5)), (250, 250, 250), 8)
    assert near(top.getpixel((5, 595)), (10, 10, 10), 8)


def test_see_through_parts_come_out_black(client):
    upload(client, "logo", Image.new("RGBA", (600, 600), (255, 255, 255, 0)))
    save(client, source="logo")
    assert near(drawn(preview(client, t=template({"asset": "logo-bg"}))).getpixel((5, 5)), (0, 0, 0))


def test_the_crop_picture_is_small_and_upright(client):
    upload(client, image=halves(3000, 1500), fmt="JPEG")
    answer = client.get("/api/template/assets/lobby/view")
    assert answer.status_code == 200
    with Image.open(io.BytesIO(answer.data)) as image:
        assert image.size == (800, 400)
    assert client.get("/api/template/assets/nope/view").status_code == 404


# --- From the photo editor ------------------------------------------------

def edited_photo(client, fmt="png", image=None):
    buffer = io.BytesIO()
    (image or halves()).save(buffer, "PNG")
    buffer.seek(0)
    name = client.post("/api/upload", data={"file": (buffer, "Front Désk.png")}).get_json()["filename"]
    answer = client.post("/api/process", json={"filename": name, "brightness": 50, "output_format": fmt})
    return answer.get_json()["processed_filename"]


def test_an_edited_photo_goes_to_the_library_as_a_background(client):
    answer = client.post("/api/template/backgrounds/photo", json={
        "filename": edited_photo(client), "name": "Front Désk.png"})
    assert answer.status_code == 201, answer.get_json()
    assert answer.get_json()["id"] == "front-desk-bg"
    assert os.path.isfile(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "front-desk-bg.jpg"))
    assert near(drawn(preview(client, t=template({"asset": "front-desk-bg"}))).getpixel((5, 5)), (125, 125, 125), 6)
    again = client.post("/api/template/backgrounds/photo", json={"filename": edited_photo(client), "name": "Front Désk.png"})
    assert again.get_json()["id"] == "front-desk-bg-2"


@pytest.mark.parametrize("body", [None, {}, {"filename": 5}, {"filename": "../config.py"}, {"filename": "processed_x.png"}])
def test_a_photo_that_is_not_there_says_so(client, body):
    answer = client.post("/api/template/backgrounds/photo", json=body)
    assert answer.status_code in (400, 404)
    assert answer.get_json()["error"]


def test_a_photo_too_large_for_a_template_says_so(client, monkeypatch):
    monkeypatch.setattr(template_api, "MAX_SIDE", 500)
    answer = client.post("/api/template/backgrounds/photo", json={"filename": edited_photo(client)})
    assert answer.status_code == 400
    assert "500px" in answer.get_json()["error"]
    assert not library(client)



# --- The library's .zip carries the settings (EWOK-219) ------------------------

def zipped(client):
    resp = client.get("/api/template/assets.zip")
    assert resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(resp.data)) as packed:
        return {name: packed.read(name) for name in packed.namelist()}


def put_back(client, name, data):
    resp = client.post("/api/template/assets", data={"file": (io.BytesIO(data), name)})
    assert resp.status_code == 201, resp.get_json()


def empty_library(monkeypatch, tmp_path, name="another_mac"):
    (tmp_path / name).mkdir()
    monkeypatch.setattr(config, "TEMPLATE_ASSETS_FOLDER", str(tmp_path / name))


@pytest.mark.parametrize("first", ["lobby.png", "lobby-bg.jpg"])
def test_a_library_put_back_from_the_zip_keeps_the_settings(client, monkeypatch, tmp_path, first):
    upload(client)
    save(client, x=1, darken=30, blur=10, tint={"color": "#0B2545", "strength": 20})
    want = library(client)["lobby-bg"]["made"]
    kept = open(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "lobby-bg.jpg"), "rb").read()
    files = zipped(client)
    assert sorted(files) == ["lobby-bg.jpg", "lobby.png"]
    empty_library(monkeypatch, tmp_path)
    assert library(client) == {}
    for name in sorted(files, key=lambda n: n != first):
        put_back(client, name, files[name])
    assert library(client)["lobby-bg"]["made"] == want
    # The note travels in the .zip only: the picture kept here is the same file as before.
    assert open(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "lobby-bg.jpg"), "rb").read() == kept
    assert zipped(client) == files


def test_the_picture_in_the_zip_looks_the_same(client):
    upload(client)
    save(client, darken=30)
    kept = open(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "lobby-bg.jpg"), "rb").read()
    packed = zipped(client)["lobby-bg.jpg"]
    assert packed != kept
    assert photo_details.looks_same(packed, kept)
    assert photo_details.strip(packed) == kept


def test_an_original_kept_with_its_details_is_still_the_original_after(client, monkeypatch, tmp_path):
    exif = Image.Exif()
    exif[0x0110] = "Example Phone"
    buffer = io.BytesIO()
    halves().save(buffer, "JPEG", exif=exif)
    path = os.path.join(config.TEMPLATE_ASSETS_FOLDER, "lobby.jpg")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(buffer.getvalue())  # as an older EWOK kept it
    save(client, darken=30)
    files = zipped(client)
    assert b"Example Phone" not in files["lobby.jpg"]
    empty_library(monkeypatch, tmp_path)
    for name, data in files.items():
        put_back(client, name, data)
    assert library(client)["lobby-bg"]["made"]["original"] == "there"


def test_an_original_replaced_since_is_still_called_changed_after(client, monkeypatch, tmp_path):
    upload(client)
    save(client)
    upload(client, image=halves(left=(0, 90, 0)))
    files = zipped(client)
    empty_library(monkeypatch, tmp_path)
    for name, data in files.items():
        put_back(client, name, data)
    assert library(client)["lobby-bg"]["made"]["original"] == "changed"


@pytest.mark.parametrize("note", [b"", b"{", b"[1]", b"[" * 60_000, b'{"source": "lobby"}', b"\xff\xfe",
                                  b'{"source": 3, "sha256": "", "canvas": {}, "settings": {}}'],
                         ids=["empty", "cut short", "a list", "deep", "parts missing", "not text", "wrong types"])
def test_a_note_that_is_not_ours_is_left_out_and_the_picture_kept(client, note):
    buffer = io.BytesIO()
    halves().save(buffer, "JPEG", comment=background_art.NOTE + note)
    put_back(client, "poster.jpg", buffer.getvalue())
    assert "made" not in library(client)["poster"]


def test_settings_noted_here_are_not_changed_by_a_file(client):
    upload(client)
    save(client, darken=30)
    kept = open(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "lobby-bg.jpg"), "rb").read()
    other = {"source": "lobby", "sha256": "0" * 64, "canvas": CANVAS, "settings": settings(darken=90)}
    put_back(client, "lobby-bg.jpg", background_art.with_note(kept, other))
    assert library(client)["lobby-bg"]["made"]["settings"]["darken"] == 30
