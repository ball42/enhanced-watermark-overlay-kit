"""The shelf's storage (utils/shelf.py): every template on disk, with versions.

Time is passed in (ms), so no test sleeps.
"""

import json
import os

import pytest

from utils import shelf

HOUR = 3600 * 1000
DAY = 24 * HOUR
T0 = 1_800_000_000_000


def body(name="Front desk", color="#0B2545", layers=1):
    return {"template": {"schema_version": 1, "name": name, "canvas": {"width": 1290, "height": 2796},
                         "background": {"color": color},
                         "layers": [{"type": "text", "text": "{{device_name}}",
                                     "box": {"x": 0.1, "y": 0.5, "w": 0.8, "h": 0.05}, "size": 0.03,
                                     "color": "#FFFFFF"}] * layers},
            "roleLabels": {}, "canvases": None, "active": 0}


@pytest.fixture()
def folder(tmp_path):
    return str(tmp_path / "shelf")


def files(folder):
    return sorted(os.path.relpath(os.path.join(root, name), folder)
                  for root, _dirs, names in os.walk(folder) for name in names)


def test_a_save_makes_a_card_and_reads_back(folder):
    out = shelf.save(folder, "a1-x", body(), "r1", [], T0)
    assert out["rev"] == "r1" and out["created"]
    doc = shelf.read(folder, "a1-x")
    assert doc["body"] == body() and doc["name"] == "Front desk" and doc["at"] == T0
    [card] = shelf.cards(folder)
    assert card["id"] == "a1-x" and card["layers"] == 1 and card["canvas"] == {"width": 1290, "height": 2796}
    assert card["versions"] == 0 and card["download"] is None


def test_cards_are_listed_by_last_edit(folder):
    shelf.save(folder, "old", body("Old"), "r1", [], T0)
    shelf.save(folder, "new", body("New"), "r1", [], T0 + 5)
    shelf.save(folder, "old", body("Old", "#111111"), "r2", ["r1"], T0 + 9)
    assert [c["id"] for c in shelf.cards(folder)] == ["old", "new"]


@pytest.mark.parametrize("name", ["../../etc/passwd", "a/b\\c", "..", "nul\x00name", "x" * 5000, ".trash", ""])
def test_a_typed_name_never_becomes_a_path(folder, name):
    shelf.save(folder, "a1", body(name), "r1", [], T0)
    assert files(folder) == [os.path.join("a1", "current.json")]
    assert shelf.read(folder, "a1")["body"]["template"]["name"] == name
    assert shelf.cards(folder)[0]["name"] == name[:shelf.MAX_NAME]


@pytest.mark.parametrize("tid", ["../x", "a/b", "", ".trash", "A1", "a.b", "a" * 41, "a--b", "-a", None, 5])
def test_an_id_outside_the_pattern_is_refused_everywhere(folder, tid):
    with pytest.raises(shelf.Refused):
        shelf.save(folder, tid, body(), "r1", [], T0)
    assert shelf.read(folder, tid) is None
    assert shelf.versions(folder, tid) == []
    assert not os.path.exists(folder) or files(folder) == []


@pytest.mark.parametrize("bad", [None, [], {"template": []}, {"template": {"layers": {}}},
                                 {"template": {"layers": []}, "canvases": "x"}])
def test_a_body_that_is_not_a_design_is_refused(folder, bad):
    with pytest.raises(shelf.Refused):
        shelf.save(folder, "a1", bad, "r1", [], T0)


def test_a_failed_write_leaves_the_old_copy_readable(folder, monkeypatch):
    shelf.save(folder, "a1", body("First"), "r1", [], T0)

    def broken(_part, _path):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(shelf.os, "replace", broken)
        with pytest.raises(OSError):
            shelf.save(folder, "a1", body("Second"), "r2", ["r1"], T0 + 10)
    assert shelf.read(folder, "a1")["body"]["template"]["name"] == "First"
    assert files(folder) == [os.path.join("a1", "current.json")]  # no .part left behind


def test_a_half_written_file_beside_it_is_ignored(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    with open(os.path.join(folder, "a1", "current.json.123.part"), "w") as fh:
        fh.write('{"id": "a1", "bo')
    assert shelf.read(folder, "a1")["rev"] == "r1"
    assert len(shelf.cards(folder)) == 1


def test_an_unreadable_current_is_set_aside_not_written_over(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    path = os.path.join(folder, "a1", "current.json")
    with open(path, "w") as fh:
        fh.write("{not json")
    assert shelf.read(folder, "a1") is None and shelf.cards(folder) == []
    shelf.save(folder, "a1", body("Again"), "r2", [], T0 + 1)
    kept = [n for n in os.listdir(os.path.join(folder, "a1")) if n.startswith("current.json.unreadable")]
    assert len(kept) == 1
    assert open(os.path.join(folder, "a1", kept[0])).read() == "{not json"


# Two editors of one template

def test_a_save_that_does_not_descend_from_the_disk_copy_is_a_conflict(folder):
    shelf.save(folder, "a1", body("Mine"), "r1", [], T0)
    shelf.save(folder, "a1", body("Theirs"), "r2", ["r1"], T0 + 1)
    before = files(folder)
    with pytest.raises(shelf.Conflict) as caught:
        shelf.save(folder, "a1", body("Stale"), "r9", ["r1"], T0 + 2)
    assert caught.value.current["rev"] == "r2"
    assert caught.value.current["body"]["template"]["name"] == "Theirs"
    assert shelf.read(folder, "a1")["body"]["template"]["name"] == "Theirs"
    assert files(folder) == before  # nothing written


def test_the_same_design_from_another_tab_is_no_conflict(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    out = shelf.save(folder, "a1", dict(body(), active=0), "r7", [], T0 + 50)
    assert out["same"] and shelf.read(folder, "a1")["at"] == T0  # not an edit


def test_a_save_again_with_the_same_rev_is_fine(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    assert shelf.save(folder, "a1", body(), "r1", [], T0 + 1)["rev"] == "r1"


# Versions

def test_one_version_for_each_hour_of_editing(folder):
    shelf.save(folder, "a1", body("v0"), "r0", [], T0)
    for i in range(1, 8):  # an edit every 20 minutes
        shelf.save(folder, "a1", body(f"v{i}"), f"r{i}", [f"r{i - 1}"], T0 + i * 20 * 60 * 1000)
    kept = shelf.versions(folder, "a1")
    assert [v["why"] for v in kept] == ["hour", "hour"]
    # each holds the design that was about to be replaced
    assert [shelf.version(folder, "a1", v["id"])["body"]["template"]["name"] for v in kept] == ["v5", "v2"]


def test_a_download_is_a_numbered_version(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    one = shelf.add_version(folder, "a1", body(), "download", T0 + 1, file="front.brander.json", sha256="ab" * 32)
    two = shelf.add_version(folder, "a1", body("Later"), "download", T0 + 2, file="front.zip")
    assert (one["n"], two["n"]) == (1, 2)
    [card] = shelf.cards(folder)
    assert card["download"] == {"n": 2, "at": T0 + 2} and card["versions"] == 2
    newest = shelf.versions(folder, "a1")[0]
    assert newest["why"] == "download" and newest["file"] == "front.zip" and newest["n"] == 2


def test_restore_keeps_the_present_design_as_a_version(folder):
    shelf.save(folder, "a1", body("Old"), "r1", [], T0)
    old = shelf.add_version(folder, "a1", body("Old"), "download", T0 + 1)
    shelf.save(folder, "a1", body("Present"), "r2", ["r1"], T0 + 2)
    doc = shelf.restore(folder, "a1", old["id"], T0 + 3)
    assert doc["body"]["template"]["name"] == "Old" and doc["rev"] not in ("r1", "r2") and doc["at"] == T0 + 3
    kept = shelf.versions(folder, "a1")
    assert kept[0]["why"] == "before-restore" and kept[0]["id"] == doc["kept"]
    assert shelf.version(folder, "a1", kept[0]["id"])["body"]["template"]["name"] == "Present"
    # and back again: nothing is ever only in one place
    back = shelf.restore(folder, "a1", kept[0]["id"], T0 + 4)
    assert back["body"]["template"]["name"] == "Present"
    assert shelf.versions(folder, "a1")[0]["why"] == "before-restore"


def test_restoring_a_missing_version_changes_nothing(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    assert shelf.restore(folder, "a1", "000001800000000-abcdef", T0 + 1) is None
    assert shelf.restore(folder, "a1", "../current", T0 + 1) is None
    assert shelf.read(folder, "a1")["rev"] == "r1" and shelf.versions(folder, "a1") == []


def test_history_is_capped_and_downloads_go_last(folder):
    shelf.save(folder, "a1", body("v0"), "r0", [], T0)
    for i in range(1, 4):
        shelf.add_version(folder, "a1", body(f"d{i}"), "download", T0 + i)
    for i in range(1, 61):  # sixty edits, an hour apart
        shelf.save(folder, "a1", body(f"v{i}"), f"r{i}", [f"r{i - 1}"], T0 + i * HOUR)
    kept = shelf.versions(folder, "a1")
    assert len(kept) == shelf.MAX_VERSIONS == 40
    assert [v["n"] for v in kept if v["why"] == "download"] == [3, 2, 1]  # the oldest of all, still here
    names = [shelf.version(folder, "a1", v["id"])["body"]["template"]["name"] for v in kept if v["why"] == "hour"]
    assert names[0] == "v59" and len(names) == 37
    for i in range(4, 50):
        shelf.add_version(folder, "a1", body(f"d{i}"), "download", T0 + 100 * HOUR + i)
    kept = shelf.versions(folder, "a1")
    assert len(kept) == 40 and {v["why"] for v in kept} == {"download"}
    assert kept[0]["n"] == 49 and kept[-1]["n"] == 10  # numbers stay what they were


# Remove, and the 30 days

def test_remove_waits_30_days_and_comes_back_whole(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    shelf.add_version(folder, "a1", body(), "download", T0 + 1)
    before = files(folder)
    key = shelf.remove(folder, "a1", T0 + 2)
    assert shelf.cards(folder) == [] and shelf.read(folder, "a1") is None
    [gone] = shelf.removed(folder)
    assert gone["key"] == key and gone["name"] == "Front desk" and gone["goes"] == T0 + 2 + 30 * DAY
    shelf.empty_trash(folder, T0 + 29 * DAY, True)
    assert len(shelf.removed(folder)) == 1
    assert shelf.put_back(folder, key) == "a1"
    assert files(folder) == before


def test_day_31_goes_but_not_while_the_clock_has_jumped(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    shelf.remove(folder, "a1", T0)
    shelf.empty_trash(folder, T0 + 31 * DAY, False)
    assert len(shelf.removed(folder)) == 1
    shelf.empty_trash(folder, T0 + 31 * DAY, True)
    assert shelf.removed(folder) == [] and files(folder) == []


def test_put_back_works_over_a_folder_that_holds_only_pictures(folder):
    """A picture still being drawn while its card was removed left one."""
    shelf.save(folder, "a1", body(), "r1", [], T0)
    key = shelf.remove(folder, "a1", T0 + 1)
    os.makedirs(os.path.join(folder, "a1", shelf.THUMBS))
    assert shelf.put_back(folder, key) == "a1"
    assert shelf.read(folder, "a1")["rev"] == "r1"


def test_put_back_never_lands_on_a_card_made_since(folder):
    shelf.save(folder, "a1", body("First"), "r1", [], T0)
    key = shelf.remove(folder, "a1", T0 + 1)
    shelf.save(folder, "a1", body("Second"), "r2", [], T0 + 2)
    with pytest.raises(shelf.Taken):
        shelf.put_back(folder, key)
    assert shelf.read(folder, "a1")["body"]["template"]["name"] == "Second"
    assert len(shelf.removed(folder)) == 1
    assert shelf.put_back(folder, "a1.123/../../x") is None


def test_match_finds_the_card_with_the_same_design(folder):
    shelf.save(folder, "a1", body("One"), "r1", [], T0)
    shelf.save(folder, "b2", body("Two"), "r1", [], T0)
    assert shelf.match(folder, dict(body("Two"), active=3)) == "b2"
    assert shelf.match(folder, body("Three")) is None


def test_match_reads_a_whole_number_the_way_the_browser_writes_it(folder):
    """A file may say 1.0 where the page, saving the same design, says 1."""
    typed, saved = body("One"), body("One")
    typed["template"]["layers"][0]["box"] = {"x": 0.0, "y": 0.5, "w": 1.0, "h": 0.25}
    saved["template"]["layers"][0]["box"] = {"x": 0, "y": 0.5, "w": 1, "h": 0.25}
    shelf.save(folder, "a1", saved, "r1", [], T0)
    assert shelf.match(folder, typed) == "a1"


def test_adopt_makes_a_card_once(folder):
    first = shelf.adopt(folder, body("One"), T0)
    assert first["there"] is False and first["at"] == T0
    assert shelf.read(folder, first["id"])["rev"] == first["rev"]
    again = shelf.adopt(folder, body("One"), T0 + 5)
    assert again == dict(first, there=True)
    assert len(shelf.cards(folder)) == 1
    with pytest.raises(shelf.Refused):
        shelf.adopt(folder, 3, T0)


def test_a_current_whose_rev_is_not_a_rev_is_not_read(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    path = os.path.join(folder, "a1", "current.json")
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    doc["rev"] = "../../x"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    assert shelf.read(folder, "a1") is None and shelf.cards(folder) == []


def test_stored_files_are_plain_json(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    with open(os.path.join(folder, "a1", "current.json"), encoding="utf-8") as fh:
        assert json.load(fh)["id"] == "a1"


# ── A version and its pictures (EWOK-185) ──────────────

def test_a_version_notes_the_digest_of_each_picture_and_says_what_changed(folder):
    library = {"logo": "d1", "photo": "d2", "crest": "d3"}
    shelf.save(folder, "a1", body(), "r1", [], T0, art=lambda b: dict(library))
    vid = shelf.add_version(folder, "a1", body(), "download", T0 + 1, art=lambda b: dict(library))["id"]
    assert shelf.version(folder, "a1", vid)["assets"] == library
    same = shelf.versions(folder, "a1", art=lambda b: dict(library))[0]
    assert same["art"] is None
    now = {"logo": "d9", "photo": None, "crest": "d3"}
    [v] = shelf.versions(folder, "a1", art=lambda b: now)
    assert v["art"] == {"changed": ["logo"], "missing": ["photo"], "unknown": []}


def test_a_version_from_before_pictures_were_noted_says_it_does_not_know(folder):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    shelf.add_version(folder, "a1", body(), "download", T0 + 1)
    [v] = shelf.versions(folder, "a1", art=lambda b: {"logo": "d1", "photo": None})
    assert v["art"] == {"changed": [], "missing": ["photo"], "unknown": ["logo"]}


def test_every_kind_of_version_notes_its_pictures(folder):
    def art(_body):
        return {"logo": "d1"}
    shelf.save(folder, "a1", body(), "r1", [], T0, art=art)
    shelf.save(folder, "a1", body("Later"), "r2", ["r1"], T0 + HOUR, art=art)
    shelf.add_version(folder, "a1", body("Aside"), "set-aside", T0 + HOUR + 1, art=art)
    old = shelf.versions(folder, "a1")[-1]["id"]
    shelf.restore(folder, "a1", old, T0 + HOUR + 2, art=art)
    kept = [shelf.version(folder, "a1", v["id"]) for v in shelf.versions(folder, "a1")]
    assert {v["why"]: v["assets"] for v in kept} == {w: {"logo": "d1"} for w in ("before-restore", "set-aside", "hour")}


# ── Delete forever (EWOK-186) ──────────────────────────

def test_delete_forever_takes_that_one_key_only(folder):
    for n, tid in enumerate(("a1", "a1", "b2")):
        shelf.save(folder, tid, body(f"Design {n}"), "r1", [], T0)
        shelf.remove(folder, tid, T0 + n)
    shelf.save(folder, "a1", body("On the shelf"), "r1", [], T0)
    assert shelf.delete_forever(folder, f"a1.{T0}") is True
    assert [r["key"] for r in shelf.removed(folder)] == [f"b2.{T0 + 2}", f"a1.{T0 + 1}"]
    assert shelf.read(folder, "a1")["name"] == "On the shelf"
    assert shelf.delete_forever(folder, f"a1.{T0}") is False


@pytest.mark.parametrize("key", ["../a1", "../a1.5", "a1.5/../../a1", "a1", ".", "..", "", None, "a1.5/", "/tmp"])
def test_a_key_that_leads_elsewhere_deletes_nothing(folder, key):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    shelf.save(folder, "gone", body(), "r1", [], T0)
    shelf.remove(folder, "gone", T0)
    before = files(folder)
    assert shelf.delete_forever(folder, key) is False
    assert files(folder) == before


def test_delete_forever_never_follows_a_link(folder, tmp_path):
    shelf.save(folder, "a1", body(), "r1", [], T0)
    os.makedirs(os.path.join(folder, shelf.TRASH))
    os.symlink(os.path.join(folder, "a1"), os.path.join(folder, shelf.TRASH, "x1.5"))
    assert shelf.delete_forever(folder, "x1.5") is False
    assert shelf.read(folder, "a1")


# ── Changes only: what a closing tab sends of a large design ──

def test_changes_make_the_same_design_as_a_whole_save(folder):
    was = body(layers=3)
    shelf.save(folder, "a1-x", was, "r1", [], T0)
    changes = [{"path": ["template", "name"], "value": "Lobby"},
               {"path": ["template", "layers", 1, "box", "x"], "value": 0.2},
               {"path": ["template", "layers"], "of": 3, "at": 2, "cut": 1, "put": [{"type": "panel"}, {"type": "qr"}]},
               {"path": ["roleLabels", "nurse"], "value": "Nurse"},
               {"path": ["template", "background"], "gone": True}]
    out = shelf.save_changes(folder, "a1-x", "r2", [{"rev": "r1", "changes": changes}], T0 + 1)
    assert out["rev"] == "r2" and not out["same"]
    doc = shelf.read(folder, "a1-x")
    want = json.loads(json.dumps(was))
    want["template"]["name"] = "Lobby"
    want["template"]["layers"][1]["box"]["x"] = 0.2
    want["template"]["layers"][2:] = [{"type": "panel"}, {"type": "qr"}]
    want["roleLabels"] = {"nurse": "Nurse"}
    del want["template"]["background"]
    assert doc["body"] == want and doc["name"] == "Lobby" and doc["at"] == T0 + 1


def test_changes_are_applied_only_to_the_save_they_were_made_from(folder):
    shelf.save(folder, "a1-x", body(), "r1", [], T0)
    shelf.save(folder, "a1-x", body("Newer"), "r2", ["r1"], T0 + 1)
    rename = [{"path": ["template", "name"], "value": "Older tab"}]
    with pytest.raises(shelf.Conflict):
        shelf.save_changes(folder, "a1-x", "r3", [{"rev": "r1", "changes": rename}], T0 + 2)
    assert shelf.read(folder, "a1-x")["name"] == "Newer"
    # with one list for each save the disk may hold, the matching one is used
    shelf.save_changes(folder, "a1-x", "r3", [{"rev": "r1", "changes": []}, {"rev": "r2", "changes": rename}], T0 + 3)
    assert shelf.read(folder, "a1-x")["name"] == "Older tab"


def test_changes_for_a_card_that_is_gone_do_not_bring_it_back(folder):
    assert shelf.save_changes(folder, "a1-x", "r2", [{"rev": "r1", "changes": []}], T0) is None
    assert not os.path.exists(os.path.join(folder, "a1-x"))


def test_changes_already_on_disk_are_not_applied_twice(folder):
    shelf.save(folder, "a1-x", body(), "r2", [], T0)
    out = shelf.save_changes(folder, "a1-x", "r2", [{"rev": "r1", "changes": []}], T0 + 1)
    assert out["same"] and shelf.read(folder, "a1-x")["at"] == T0


@pytest.mark.parametrize("changes", [
    "x", [None], [{}], [{"path": []}], [{"path": [], "value": 1}], [{"path": ["template"], "value": 1}],
    [{"path": ["nope", "name"], "value": 1}], [{"path": ["template", "nope"], "gone": True}],
    [{"path": ["template", "layers", 9, "text"], "value": "x"}],
    [{"path": ["template", "layers"], "of": 2, "at": 0, "cut": 0, "put": []}],
    [{"path": ["template", "layers"], "of": 1, "at": -1, "cut": 0, "put": []}],
    [{"path": ["template", "layers"], "of": 1, "at": 0, "cut": 2, "put": []}],
    [{"path": ["template", "layers"], "of": 1, "at": "0", "cut": 0, "put": []}],
    [{"path": ["template", "name"], "of": 1, "at": 0, "cut": 0, "put": []}],
])
def test_changes_that_do_not_fit_are_refused_and_nothing_is_written(folder, changes):
    shelf.save(folder, "a1-x", body(), "r1", [], T0)
    before = files(folder), shelf.read(folder, "a1-x")
    with pytest.raises(shelf.Refused):
        shelf.save_changes(folder, "a1-x", "r2", [{"rev": "r1", "changes": changes}], T0 + 1)
    assert (files(folder), shelf.read(folder, "a1-x")) == before
