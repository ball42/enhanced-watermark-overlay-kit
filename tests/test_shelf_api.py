"""The shelf's API (views/shelf_api.py), under /api/template/shelf."""

import io
import os

import pytest
from PIL import Image

import config
from utils import shelf
from utils.asset_home import default_shelf_folder
from views import shelf_api

URL = "/api/template/shelf"


def body(name="Front desk", color="#0B2545"):
    return {"template": {"schema_version": 1, "name": name, "canvas": {"width": 1290, "height": 2796},
                         "background": {"color": color},
                         "layers": [{"type": "text", "text": "{{device_name}}",
                                     "box": {"x": 0.1, "y": 0.5, "w": 0.8, "h": 0.05}, "size": 0.03,
                                     "color": "#FFFFFF"}]},
            "roleLabels": {}, "canvases": None, "active": 0}


def put(client, tid="a1-x", rev="r1", seen=(), **kw):
    return client.put(f"{URL}/{tid}", json={"body": body(**kw), "rev": rev, "seen": list(seen)})


def test_the_default_shelf_is_beside_the_library_not_in_the_repo(tmp_path):
    assert default_shelf_folder(environ={}, home="/Users/someone", platform="darwin") \
        == "/Users/someone/Library/Application Support/EWOK/template_shelf"
    assert default_shelf_folder(environ={"EWOK_SHELF_DIR": str(tmp_path / "s")}) == str(tmp_path / "s")
    real = default_shelf_folder(environ={})
    assert not os.path.realpath(real).startswith(os.path.realpath(config.BASE_DIR) + os.sep)


def test_no_test_uses_a_real_shelf(tmp_path):
    assert config.TEMPLATE_SHELF_FOLDER == str(tmp_path / "template_shelf")


def test_save_list_and_open(client):
    saved = put(client)
    assert saved.status_code == 200 and saved.get_json()["created"]
    listed = client.get(URL).get_json()
    assert [c["name"] for c in listed["templates"]] == ["Front desk"] and listed["removed"] == []
    doc = client.get(f"{URL}/a1-x").get_json()
    assert doc["rev"] == "r1" and doc["body"] == body()
    assert os.path.isfile(os.path.join(config.TEMPLATE_SHELF_FOLDER, "a1-x", "current.json"))


def test_a_stale_save_is_409_with_the_disk_copy_and_writes_nothing(client):
    put(client)
    assert put(client, rev="r2", seen=["r1"], name="Theirs").status_code == 200
    stale = put(client, rev="r9", seen=["r1"], name="Mine")
    assert stale.status_code == 409
    answer = stale.get_json()
    assert answer["current"]["rev"] == "r2" and answer["current"]["body"]["template"]["name"] == "Theirs"
    assert "another" in answer["error"]
    assert client.get(f"{URL}/a1-x").get_json()["body"]["template"]["name"] == "Theirs"


@pytest.mark.parametrize("tid", ["A1", "a.b", "a--b", "x" * 41, ".trash"])
def test_an_id_that_is_not_one_is_404_on_every_route(client, tid):
    assert put(client, tid=tid).status_code == 404
    assert client.get(f"{URL}/{tid}").status_code == 404
    assert client.get(f"{URL}/{tid}/versions").status_code == 404
    assert client.get(f"{URL}/{tid}/thumb").status_code == 404
    assert client.delete(f"{URL}/{tid}").status_code == 404
    assert client.post(f"{URL}/{tid}/versions", json={"body": body(), "why": "download"}).status_code == 404
    assert not os.path.exists(config.TEMPLATE_SHELF_FOLDER) or os.listdir(config.TEMPLATE_SHELF_FOLDER) == []


@pytest.mark.parametrize("sent", [None, [], {"body": body()}, {"body": {"template": 3}, "rev": "r1"},
                                  {"body": body(), "rev": "../r"}])
def test_a_save_that_is_not_a_design_is_400_in_words(client, sent):
    answer = client.put(f"{URL}/a1", json=sent)
    assert answer.status_code == 400 and answer.get_json()["error"]


def test_download_versions_and_restore(client):
    put(client, name="Old")
    kept = client.post(f"{URL}/a1-x/versions", json={"body": body("Old"), "why": "download",
                                                     "file": "old.brander.json", "sha256": "ab" * 32})
    assert kept.status_code == 200 and kept.get_json()["n"] == 1
    put(client, rev="r2", seen=["r1"], name="Present")
    listed = client.get(f"{URL}/a1-x/versions").get_json()
    assert listed["current"]["name"] == "Present" and listed["current"]["rev"] == "r2"
    [v] = listed["versions"]
    assert v["why"] == "download" and v["n"] == 1 and v["file"] == "old.brander.json" and "body" not in v
    assert client.get(URL).get_json()["templates"][0]["download"]["n"] == 1
    back = client.post(f"{URL}/a1-x/versions/{v['id']}/restore")
    assert back.status_code == 200
    doc = back.get_json()
    assert doc["body"]["template"]["name"] == "Old" and doc["kept"]
    whys = [x["why"] for x in client.get(f"{URL}/a1-x/versions").get_json()["versions"]]
    assert whys == ["before-restore", "download"]
    assert client.post(f"{URL}/a1-x/versions/000000000000000-abcdef/restore").status_code == 404


def test_a_version_of_a_template_not_on_the_shelf_is_404(client):
    assert client.post(f"{URL}/nope/versions", json={"body": body(), "why": "download"}).status_code == 404
    put(client)
    assert client.post(f"{URL}/a1-x/versions", json={"body": body(), "why": "hour"}).status_code == 400


def test_the_thumbnail_is_rendered_once_and_kept(client, monkeypatch):
    put(client)
    first = client.get(f"{URL}/a1-x/thumb")
    assert first.status_code == 200 and first.mimetype == "image/jpeg"
    with Image.open(io.BytesIO(first.data), formats=("JPEG",)) as img:
        assert max(img.size) == shelf_api.SIZES["thumb"] and img.height > img.width
    with monkeypatch.context() as patch:  # not undo(): that would also undo the tmp shelf folder
        patch.setattr(shelf_api, "render_with_lint", lambda *a, **k: pytest.fail("rendered again"))
        assert client.get(f"{URL}/a1-x/thumb").data == first.data
    large = client.get(f"{URL}/a1-x/thumb?size=large")
    with Image.open(io.BytesIO(large.data), formats=("JPEG",)) as img:
        assert max(img.size) == shelf_api.SIZES["large"]
    # an edit is a new picture, and the old one is not kept
    put(client, rev="r2", seen=["r1"], color="#7C2D12")
    assert client.get(f"{URL}/a1-x/thumb").data != first.data
    thumbs = os.listdir(os.path.join(config.TEMPLATE_SHELF_FOLDER, "a1-x", shelf.THUMBS))
    assert len(thumbs) == 1 and thumbs[0].startswith("cr2.")


def test_a_version_has_its_own_thumbnail(client):
    put(client)
    vid = client.post(f"{URL}/a1-x/versions", json={"body": body(color="#14532D"), "why": "download"}).get_json()["id"]
    answer = client.get(f"{URL}/a1-x/versions/{vid}/thumb")
    assert answer.status_code == 200 and answer.data != client.get(f"{URL}/a1-x/thumb").data
    assert client.get(f"{URL}/a1-x/versions/nope/thumb").status_code == 404


def test_a_design_that_does_not_render_has_no_thumbnail_but_is_kept(client):
    broken = body()
    broken["template"]["layers"][0]["box"]["w"] = 7
    assert client.put(f"{URL}/a1", json={"body": broken, "rev": "r1", "seen": []}).status_code == 200
    answer = client.get(f"{URL}/a1/thumb")
    assert answer.status_code == 422 and answer.get_json()["error"]
    assert client.get(f"{URL}/a1").get_json()["body"] == broken


def test_a_picture_drawn_while_its_card_is_removed_leaves_no_folder(client, monkeypatch):
    put(client)
    real = shelf_api.render_with_lint

    def slow(*args, **kwargs):
        shelf.remove(config.TEMPLATE_SHELF_FOLDER, "a1-x", 1)
        return real(*args, **kwargs)
    monkeypatch.setattr(shelf_api, "render_with_lint", slow)
    assert client.get(f"{URL}/a1-x/thumb").status_code == 404
    assert not os.path.exists(os.path.join(config.TEMPLATE_SHELF_FOLDER, "a1-x"))


def test_remove_and_bring_back(client):
    put(client)
    gone = client.delete(f"{URL}/a1-x")
    assert gone.status_code == 200
    key = gone.get_json()["key"]
    listed = client.get(URL).get_json()
    assert listed["templates"] == [] and [r["key"] for r in listed["removed"]] == [key]
    assert client.get(f"{URL}/a1-x").status_code == 404
    assert client.post(f"{URL}/removed/{key}/restore").get_json() == {"id": "a1-x"}
    assert client.get(f"{URL}/a1-x").get_json()["rev"] == "r1"
    assert client.post(f"{URL}/removed/{key}/restore").status_code == 404


def test_bring_back_onto_a_newer_card_is_409(client):
    put(client)
    key = client.delete(f"{URL}/a1-x").get_json()["key"]
    put(client, name="Newer")
    answer = client.post(f"{URL}/removed/{key}/restore")
    assert answer.status_code == 409 and answer.get_json()["error"]
    assert client.get(f"{URL}/a1-x").get_json()["body"]["template"]["name"] == "Newer"


def test_match_names_the_card_with_the_same_design(client):
    put(client)
    found = client.post(f"{URL}/match", json={"body": body()}).get_json()
    assert found["id"] == "a1-x" and found["rev"] == "r1" and found["at"]
    assert client.post(f"{URL}/match", json={"body": body("Other")}).get_json() == {"id": None}
    assert client.post(f"{URL}/match", json={"body": 3}).status_code == 400


def test_another_site_can_not_read_or_write_the_shelf(client):
    put(client)
    cross = {"Sec-Fetch-Site": "cross-site"}
    assert client.get(URL, headers=cross).status_code == 403
    assert client.get(f"{URL}/a1-x/thumb", headers=cross).status_code == 403
    assert client.delete(f"{URL}/a1-x", headers=cross).status_code == 403
    assert client.get(f"{URL}/a1-x").status_code == 200


def test_the_list_empties_the_trash_only_with_a_steady_clock(client, monkeypatch):
    put(client)
    client.delete(f"{URL}/a1-x")
    later = shelf_api._now() + 31 * shelf.DAY
    monkeypatch.setattr(shelf_api, "_now", lambda: later)
    monkeypatch.setattr(shelf_api, "_clock_ok", lambda: False)
    assert len(client.get(URL).get_json()["removed"]) == 1
    monkeypatch.setattr(shelf_api, "_clock_ok", lambda: True)
    assert client.get(URL).get_json()["removed"] == []
