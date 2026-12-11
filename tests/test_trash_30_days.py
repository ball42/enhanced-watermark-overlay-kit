"""A deleted or replaced asset waits 30 days in the trash, in a list that says
when it goes, and then goes for good with its thumbnail."""

import io
import os
import time
from unittest import mock

import pytest
from PIL import Image

import config
from tests.test_template_api import upload
from views import template_api

DAY = 24 * 3600
TRASH = "/api/template/trash"


def trash_dir(slot=""):
    return os.path.join(config.TEMPLATE_ASSETS_FOLDER, ".trash", slot)


def age(days, slot=""):
    """Date every copy in a trash slot this many days ago."""
    folder = trash_dir(slot)
    for n, name in enumerate(sorted(os.listdir(folder))):
        if os.path.isfile(os.path.join(folder, name)):
            asset_id, _stamp, ext = name.split(".")
            stamp = time.time_ns() - int(days * DAY * 1e9) + n
            os.rename(os.path.join(folder, name), os.path.join(folder, f"{asset_id}.{stamp}.{ext}"))


def items(client):
    return client.get(TRASH).get_json()["items"]


def library(client):
    return [a["id"] for a in client.get("/api/template/assets").get_json()["assets"]]


def served(client, asset_id="logo"):
    return client.get(f"/api/template/assets/{asset_id}").data


def thumbs():
    folder = os.path.join(config.TEMPLATE_ASSETS_FOLDER, ".thumbs")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def test_a_deleted_asset_is_listed_with_the_day_it_goes(client):
    upload(client, "logo.png", size=(40, 30))
    before = time.time() * 1000
    client.delete("/api/template/assets/logo")
    (item,) = items(client)
    assert (item["id"], item["slot"], item["width"], item["height"]) == ("logo", "deleted", 40, 30)
    assert item["bytes"] > 0
    assert before - 1 <= item["at"] <= time.time() * 1000 + 1
    assert item["goes"] - item["at"] == 30 * DAY * 1000


def test_a_deleted_asset_comes_back_on_day_29_and_is_gone_on_day_31(client):
    for name in ("early.png", "late.png"):
        upload(client, name)
    client.delete("/api/template/assets/early")
    age(31)
    client.delete("/api/template/assets/late")
    (late,) = items(client)
    assert late["id"] == "late"
    assert client.post("/api/template/assets/early/restore").status_code == 404
    age(29)
    assert [i["id"] for i in items(client)] == ["late"]
    assert client.post("/api/template/assets/late/restore").status_code == 200
    assert library(client) == ["late"]


def test_a_copy_with_no_date_is_kept_and_says_so(client):
    upload(client, "logo.png")
    os.makedirs(trash_dir())
    os.rename(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "logo.png"), os.path.join(trash_dir(), "logo.png"))
    old = time.time() - 400 * DAY
    os.utime(os.path.join(trash_dir(), "logo.png"), (old, old))
    (item,) = items(client)
    assert item["at"] is None and item["goes"] is None
    assert client.post("/api/template/assets/logo/restore").status_code == 200


def test_a_clock_that_jumped_ahead_deletes_nothing(client):
    upload(client, "logo.png")
    client.delete("/api/template/assets/logo")
    real = time.time
    with mock.patch.object(time, "time", lambda: real() + 400 * DAY):
        library(client)  # sweeps the trash
    assert [i["id"] for i in items(client)] == ["logo"]


def test_a_clock_that_went_back_deletes_nothing(client):
    upload(client, "logo.png")
    client.delete("/api/template/assets/logo")
    age(-400)  # deleted while the clock was over a year ahead
    assert [i["id"] for i in items(client)] == ["logo"]
    assert client.post("/api/template/assets/logo/restore").status_code == 200


def test_restore_brings_back_the_same_file_with_its_own_date(client):
    upload(client, "logo.png")
    path = os.path.join(config.TEMPLATE_ASSETS_FOLDER, "logo.png")
    then = time.time() - 90 * DAY
    os.utime(path, (then, then))
    data, mtime = served(client), os.stat(path).st_mtime_ns
    listed = client.get("/api/template/assets").get_json()
    client.delete("/api/template/assets/logo")
    assert client.post("/api/template/assets/logo/restore").status_code == 200
    assert (served(client), os.stat(path).st_mtime_ns) == (data, mtime)
    assert client.get("/api/template/assets").get_json() == listed
    assert items(client) == []


def test_each_copy_in_the_list_restores_on_its_own(client):
    upload(client, "logo.png", size=(10, 10))
    first = served(client)
    client.delete("/api/template/assets/logo")
    upload(client, "logo.png", size=(20, 20))
    client.delete("/api/template/assets/logo")
    newest, oldest = items(client)
    assert (newest["width"], oldest["width"]) == (20, 10)
    assert client.post(f"{TRASH}/{oldest['key']}/restore").status_code == 200
    assert served(client) == first
    again = client.post(f"{TRASH}/{oldest['key']}/restore")  # twice is harmless
    assert again.status_code == 404 and "no longer" in again.get_json()["error"]
    assert served(client) == first


def test_restoring_over_a_newer_asset_asks_then_swaps_them(client):
    upload(client, "logo.png", size=(10, 10))
    old = served(client)
    upload(client, "logo.png", size=(20, 20))
    new = served(client)
    (item,) = items(client)
    assert item["slot"] == "replaced"
    refused = client.post(f"{TRASH}/{item['key']}/restore")
    assert refused.status_code == 409 and served(client) == new
    assert client.post(f"{TRASH}/{item['key']}/restore?swap=yes").status_code == 200
    assert served(client) == old
    (item,) = items(client)  # the newer one waits in its place
    assert (item["slot"], item["width"]) == ("replaced", 20)


def test_delete_forever_takes_one_copy_and_twice_is_harmless(client):
    upload(client, "logo.png", size=(10, 10))
    upload(client, "logo.png", size=(20, 20))
    client.delete("/api/template/assets/logo")
    newest, oldest = items(client)
    assert client.delete(f"{TRASH}/{oldest['key']}").status_code == 204
    assert client.delete(f"{TRASH}/{oldest['key']}").status_code == 204
    assert [i["key"] for i in items(client)] == [newest["key"]]


def test_a_trashed_copy_has_a_thumbnail_until_it_goes(client):
    upload(client, "logo.png", size=(400, 200))
    client.delete("/api/template/assets/logo")
    (item,) = items(client)
    resp = client.get(f"{TRASH}/{item['key']}/thumb")
    assert resp.status_code == 200
    assert Image.open(io.BytesIO(resp.data)).size == (96, 48)
    client.delete(f"{TRASH}/{item['key']}")
    assert client.get(f"{TRASH}/{item['key']}/thumb").status_code == 404


@pytest.mark.parametrize("key", ["deleted/..%2F..%2Flogo.png", "other/logo.1.png", "deleted/Bad.1.png",
                                 "deleted/logo.1.gif", "replaced/.DS_Store"])
def test_the_trash_takes_only_its_own_names(client, key):
    upload(client, "logo.png")
    assert client.post(f"{TRASH}/{key}/restore").status_code == 404
    assert client.get(f"{TRASH}/{key}/thumb").status_code == 404
    client.delete(f"{TRASH}/{key}")
    assert library(client) == ["logo"]


# ── Thumbnails go with the last copy ───────────────────

def test_thumbnails_go_when_the_trash_empties(client):
    for n in range(3):
        upload(client, f"photo{n}.png")
        assert client.get(f"/api/template/assets/photo{n}/thumb").status_code == 200
        client.delete(f"/api/template/assets/photo{n}")
    assert len(thumbs()) == 3
    age(31)
    assert library(client) == []
    assert items(client) == []
    assert thumbs() == []
    assert client.post("/api/template/assets/photo0/restore").status_code == 404


def test_a_thumbnail_stays_while_a_copy_of_its_id_is_left(client):
    upload(client, "logo.png", size=(10, 10))
    upload(client, "logo.png", size=(20, 20))  # the first waits in the replaced slot
    upload(client, "spare.png")
    for asset_id in ("logo", "spare"):
        client.get(f"/api/template/assets/{asset_id}/thumb")
    age(31, "replaced")
    assert library(client) == ["logo", "spare"]
    assert [t.split(".")[0] for t in thumbs()] == ["logo", "spare"]


def test_delete_forever_takes_the_thumbnail_too(client):
    upload(client, "logo.png")
    client.get("/api/template/assets/logo/thumb")
    client.delete("/api/template/assets/logo")
    (item,) = items(client)
    client.delete(f"{TRASH}/{item['key']}")
    assert thumbs() == []


def test_a_thumbnail_left_by_an_earlier_version_goes_too(client):
    upload(client, "logo.png")
    client.get("/api/template/assets/logo/thumb")
    os.remove(os.path.join(config.TEMPLATE_ASSETS_FOLDER, "logo.png"))
    half_made = os.path.join(config.TEMPLATE_ASSETS_FOLDER, ".thumbs", "new.1-2.png.9.9.part")
    open(half_made, "wb").close()  # another request is writing this one
    library(client)
    assert thumbs() == [os.path.basename(half_made)]


def test_a_disk_that_fills_during_a_replace_keeps_the_old_asset(client):
    upload(client, "logo.png", size=(10, 10))
    old = served(client)
    with mock.patch.object(template_api.os, "replace", side_effect=OSError("disk full")), \
            mock.patch.object(template_api, "_to_trash", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            upload(client, "logo.png", size=(20, 20))
    assert served(client) == old
    assert library(client) == ["logo"]
    assert [n for n in os.listdir(config.TEMPLATE_ASSETS_FOLDER) if n.endswith(".part")] == []


def test_the_trash_keeps_things_for_30_days():
    assert template_api.TRASH_DAYS == 30
