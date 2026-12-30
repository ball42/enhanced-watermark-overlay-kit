"""The shelf: every template kept on disk, each with its older versions.

One folder per template, named by its id. The name a person types is only a
value inside the JSON; no path is ever made from it.

    <shelf>/<id>/current.json                 the design now
    <shelf>/<id>/versions/<stamp>-<hex>.json  older copies, newest by name
    <shelf>/<id>/.thumbs/                     pictures, made by the API on first use
    <shelf>/.trash/<id>.<stamp>/              a removed template, for TRASH_DAYS

Every file is written to a .part beside it and renamed, so a crash or a full
disk leaves the last good copy. Times are milliseconds and passed in.

A version holds its design, not its pictures: those stay in the asset library,
which every template shares. It notes the digest each one had (assets), so a
later look can say which were replaced or are gone. art, passed in, gives
{asset id: digest, or None when the library has no such file} for a body.

Versions, the rule: one at each download (numbered), one of the copy being
replaced when the newest version (or the card itself) is an hour old or more,
one of the present design before a restore, and one of a design set aside for
another tab's. MAX_VERSIONS are kept: past that the oldest that is not a
download goes first, then the oldest download.
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time

ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_ID = 40
VERSION_ID = re.compile(r"[0-9]{15}-[0-9a-f]{6}")
TRASHED = re.compile(rf"(?P<id>{ID.pattern})\.(?P<stamp>[0-9]{{1,20}})")
CURRENT = "current.json"
VERSIONS = "versions"
THUMBS = ".thumbs"
TRASH = ".trash"
HOUR = 3600 * 1000
DAY = 24 * HOUR
TRASH_DAYS = 30
MAX_VERSIONS = 40
MAX_NAME = 200
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_SEEN = 40
WHYS = ("download", "hour", "before-restore", "set-aside")

# Held for every change, so a save never lands between another's read and write.
LOCK = threading.RLock()


class Refused(ValueError):
    """Not a template id or not a design: nothing was written."""


class Conflict(Exception):
    """The disk copy is not one this save descends from. current is that copy."""

    def __init__(self, current):
        super().__init__("changed elsewhere")
        self.current = current


class Taken(Exception):
    """A removed template can't come back: a card with its id is on the shelf."""


def valid_id(tid):
    return isinstance(tid, str) and len(tid) <= MAX_ID and bool(ID.fullmatch(tid))


def new_rev(now):
    return f"{int(now):x}-{secrets.token_hex(3)}"


def _card_folder(folder, tid):
    """The template's folder, or None for an id that is not one."""
    if not valid_id(tid):
        return None
    path = os.path.join(folder, tid)
    root = os.path.realpath(folder)
    if os.path.commonpath([root, os.path.realpath(path)]) != root:
        return None  # a link planted in the shelf
    return path


def check_body(body):
    """The design in the one shape the shelf keeps. Raises Refused."""
    if not isinstance(body, dict) or not isinstance(body.get("template"), dict) \
            or not isinstance(body["template"].get("layers"), list):
        raise Refused("Send a design: a template with its layers.")
    canvases = body.get("canvases")
    if canvases is not None and not isinstance(canvases, list):
        raise Refused("canvases must be a list or absent.")
    labels = body.get("roleLabels")
    active = body.get("active")
    kept = {"template": body["template"], "roleLabels": labels if isinstance(labels, dict) else {},
            "canvases": canvases or None,
            "active": active if isinstance(active, int) and not isinstance(active, bool) else 0}
    if len(json.dumps(kept)) > MAX_BODY_BYTES:
        raise Refused("That design is larger than 2 MB.")
    return kept


def _as_the_page_writes(value):
    """The same JSON with whole numbers as JavaScript writes them: 1.0 is 1."""
    if isinstance(value, dict):
        return {key: _as_the_page_writes(v) for key, v in value.items()}
    if isinstance(value, list):
        return [_as_the_page_writes(v) for v in value]
    return int(value) if isinstance(value, float) and value.is_integer() else value


def design(body):
    """A digest of what is drawn: the same for one design whichever tab, or file, it came from."""
    drawn = [body["template"], body.get("canvases") or None, body.get("roleLabels") or {}]
    text = json.dumps(_as_the_page_writes(drawn), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _name(body):
    name = body["template"].get("name")
    return name[:MAX_NAME] if isinstance(name, str) else ""


def _write(path, doc):
    """Write JSON to a .part beside path, then rename it over path."""
    part = f"{path}.{os.getpid()}.{time.time_ns()}.part"
    try:
        with open(part, "w", encoding="utf-8") as handle:
            json.dump(doc, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, path)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def _load(path):
    try:
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError, RecursionError):
        return None
    return doc if isinstance(doc, dict) else None


def _read_in(path):
    """The current design in a template's folder, or None when unreadable."""
    doc = _load(os.path.join(path, CURRENT))
    try:
        doc["body"] = check_body(doc["body"])
    except (Refused, KeyError, TypeError):
        return None
    # The rev is part of a picture's file name, so one that is not a rev is not read.
    if not valid_id(doc.get("rev")) or not isinstance(doc.get("at"), (int, float)):
        return None
    return doc


def read(folder, tid):
    path = _card_folder(folder, tid)
    return _read_in(path) if path else None


def _version_ids(path):
    """A template's version ids, newest first."""
    try:
        names = os.listdir(os.path.join(path, VERSIONS))
    except OSError:
        return []
    return sorted((n[:-5] for n in names if n.endswith(".json") and VERSION_ID.fullmatch(n[:-5])), reverse=True)


def _version_path(path, vid):
    return os.path.join(path, VERSIONS, f"{vid}.json")


def _counts(body):
    return {"layers": len(body["template"]["layers"]), "canvases": len(body["canvases"] or [])}


def art_changes(doc, now, cleaned=None):
    """What became of a version's pictures: ids that are changed, missing from
    the library, or unknown (kept before digests were noted). None when all
    are as they were. now: today's digests of the ids its design uses.
    cleaned: {digest: digest without the photo's details}: the same picture."""
    cleaned = cleaned or {}
    noted = doc.get("assets") if isinstance(doc.get("assets"), dict) else {}
    out = {"changed": [], "missing": [], "unknown": []}
    for asset_id, digest in now.items():
        if digest is None:
            out["missing"].append(asset_id)
        elif asset_id not in noted:
            out["unknown"].append(asset_id)
        elif cleaned.get(noted[asset_id], noted[asset_id]) != cleaned.get(digest, digest):
            out["changed"].append(asset_id)
    return out if any(out.values()) else None


def _keep_version(path, body, why, now, art=None, **extra):
    """Write one version, then let go of what is past MAX_VERSIONS."""
    os.makedirs(os.path.join(path, VERSIONS), exist_ok=True)
    stamp = int(now)
    while True:
        vid = f"{stamp:015d}-{secrets.token_hex(3)}"
        if not os.path.exists(_version_path(path, vid)):
            break
    doc = {"id": vid, "at": int(now), "why": why, "name": _name(body), "body": body}
    doc.update({k: v for k, v in extra.items() if v is not None})
    if art:
        doc["assets"] = art(body)
    _write(_version_path(path, vid), doc)
    _prune(path)
    return doc


def _prune(path):
    ids = _version_ids(path)
    if len(ids) <= MAX_VERSIONS:
        return
    whys = {vid: (_load(_version_path(path, vid)) or {}).get("why") for vid in ids}
    oldest_first = ids[::-1]
    out = [v for v in oldest_first if whys[v] != "download"] + [v for v in oldest_first if whys[v] == "download"]
    for vid in out[:len(ids) - MAX_VERSIONS]:
        drop_version_files(path, vid)


def drop_version_files(path, vid):
    for target in [_version_path(path, vid)] + _thumbs_of(path, f"v{vid}."):
        try:
            os.remove(target)
        except OSError:
            pass


def _thumbs_of(path, prefix):
    try:
        names = os.listdir(os.path.join(path, THUMBS))
    except OSError:
        return []
    return [os.path.join(path, THUMBS, n) for n in names if n.startswith(prefix)]


def _newest_kept(path):
    ids = _version_ids(path)
    return int(ids[0].split("-")[0]) if ids else None


def save(folder, tid, body, rev, seen, now, at=None, art=None):
    """Keep a design as the template's current copy.

    seen: the revs this design descends from. Raises Conflict, writing
    nothing, when the disk copy is a different design whose rev is not among
    them. Returns {rev, at, created, same, version}.
    """
    path = _card_folder(folder, tid)
    if not path or not valid_id(rev):
        raise Refused("That is not a template id.")
    body = check_body(body)
    seen = [s for s in seen if isinstance(s, str)][-MAX_SEEN:] if isinstance(seen, list) else []
    now = int(now)
    with LOCK:
        current = _read_in(path)
        if current is None:
            os.makedirs(path, exist_ok=True)
            unreadable = os.path.join(path, CURRENT)
            if os.path.exists(unreadable):  # never written over: someone may want to mend it
                os.replace(unreadable, f"{unreadable}.unreadable.{time.time_ns()}")
            first = int(at) if isinstance(at, (int, float)) and not isinstance(at, bool) and 0 < at <= now else now
            _write(os.path.join(path, CURRENT), {"id": tid, "name": _name(body), "rev": rev, "at": first,
                                                 "created": now, "downloads": 0, "downloaded": None, "body": body})
            return {"rev": rev, "at": first, "created": True, "same": False, "version": None}
        if design(current["body"]) == design(body):
            if current["rev"] != rev or current["body"]["active"] != body["active"]:
                _write(os.path.join(path, CURRENT), dict(current, rev=rev, body=body))
            return {"rev": rev, "at": current["at"], "created": False, "same": True, "version": None}
        if current["rev"] != rev and current["rev"] not in seen:
            raise Conflict(current)
        version = None
        since = _newest_kept(path) or current.get("created") or current["at"]
        if now - since >= HOUR:
            version = _keep_version(path, current["body"], "hour", now, art=art)["id"]
        _write(os.path.join(path, CURRENT), dict(current, name=_name(body), rev=rev, at=now, body=body))
        return {"rev": rev, "at": now, "created": False, "same": False, "version": version}


def _apply(body, changes):
    """Make a list of changes to body, in order. Each has a path (keys and
    list positions) and one of: value (set it), gone (drop the key), or put
    (at a place in a list of `of` items, in place of `cut` of them).
    Raises Refused when one does not fit."""
    try:
        for change in changes:
            spot = body
            path = change["path"]
            if "put" in change:
                for step in path:
                    spot = spot[step]
                at, cut, items = change["at"], change["cut"], change["put"]
                if not isinstance(spot, list) or not isinstance(items, list) or len(spot) != change["of"] \
                        or at < 0 or cut < 0 or at + cut > len(spot):
                    raise Refused("Those changes don't fit the design on the shelf.")
                spot[at:at + cut] = items
                continue
            for step in path[:-1]:
                spot = spot[step]
            if change.get("gone"):
                del spot[path[-1]]
            else:
                spot[path[-1]] = change["value"]
    except (KeyError, IndexError, TypeError, AttributeError) as err:
        raise Refused("Those changes don't fit the design on the shelf.") from err
    return body


def save_changes(folder, tid, rev, sources, now, art=None):
    """Keep a design sent as changes only: what a closing tab sends when the
    whole design is past what a browser lets it send.

    sources: [{rev, changes}], one for each save the sender thinks the disk
    may hold. Only the one made from the copy on disk is used; with none,
    Conflict is raised and nothing is written. None when the card is gone:
    changes never bring one back. Otherwise the same answer as save().
    """
    path = _card_folder(folder, tid)
    if not path or not valid_id(rev):
        raise Refused("That is not a template id.")
    if not isinstance(sources, list):
        raise Refused("Send the changes, each with the rev they were made from.")
    with LOCK:
        current = _read_in(path)
        if current is None:
            return None
        if current["rev"] == rev:
            return {"rev": rev, "at": current["at"], "created": False, "same": True, "version": None}
        ours = [s for s in sources if isinstance(s, dict) and s.get("rev") == current["rev"]]
        if not ours:
            raise Conflict(current)
        body = _apply(current["body"], ours[0].get("changes"))  # save() reads the copy on disk again
        return save(folder, tid, body, rev, [current["rev"]], now, art=art)


def cards(folder):
    """Every template on the shelf, the last edited first."""
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for tid in names:
        doc = read(folder, tid)
        if not doc:
            continue
        template = doc["body"]["template"]
        canvas = template.get("canvas") if isinstance(template.get("canvas"), dict) else {}
        n = doc.get("downloads") or 0
        out.append({"id": tid, "name": doc.get("name") or "", "at": doc["at"], "rev": doc["rev"],
                    "canvas": {"width": canvas.get("width"), "height": canvas.get("height")},
                    "versions": len(_version_ids(os.path.join(folder, tid))),
                    "download": {"n": n, "at": doc.get("downloaded")} if n else None,
                    **_counts(doc["body"])})
    return sorted(out, key=lambda c: c["at"], reverse=True)


def versions(folder, tid, art=None, cleaned=None):
    """A template's versions without their designs, newest first. With art,
    each says what became of its pictures (art_changes)."""
    path = _card_folder(folder, tid)
    out = []
    for vid in _version_ids(path) if path else []:
        doc = version(folder, tid, vid)
        if doc:
            out.append({"id": vid, "at": doc.get("at"), "why": doc.get("why"), "n": doc.get("n"),
                        "file": doc.get("file"), "sha256": doc.get("sha256"), "name": doc.get("name") or "",
                        "art": art_changes(doc, art(doc["body"]), cleaned) if art else None,
                        **_counts(doc["body"])})
    return out


def version(folder, tid, vid):
    path = _card_folder(folder, tid)
    if not path or not isinstance(vid, str) or not VERSION_ID.fullmatch(vid):
        return None
    doc = _load(_version_path(path, vid))
    try:
        doc["body"] = check_body(doc["body"])
    except (Refused, KeyError, TypeError):
        return None
    return doc


def add_version(folder, tid, body, why, now, file=None, sha256=None, art=None):
    """Keep a design as a version of a template on the shelf: what was just
    downloaded, or a tab's design set aside. None when there is no such card."""
    if why not in ("download", "set-aside"):
        raise Refused("That is not a kind of version.")
    body = check_body(body)
    path = _card_folder(folder, tid)
    with LOCK:
        current = _read_in(path) if path else None
        if current is None:
            return None
        extra = {}
        if why == "download":
            n = (current.get("downloads") or 0) + 1
            extra = {"n": n, "file": file[:MAX_NAME] if isinstance(file, str) else None,
                     "sha256": sha256 if isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256) else None}
        doc = _keep_version(path, body, why, now, art=art, **extra)
        if why == "download":
            _write(os.path.join(path, CURRENT), dict(current, downloads=n, downloaded=int(now)))
        return {"id": doc["id"], "n": doc.get("n")}


def restore(folder, tid, vid, now, art=None):
    """Make a version the current design. The design it replaces is kept as a
    version first. Returns the new current copy with kept (that version's id),
    or None when there is no such template or version."""
    path = _card_folder(folder, tid)
    with LOCK:
        current = _read_in(path) if path else None
        old = version(folder, tid, vid)
        if current is None or old is None:
            return None
        kept = None
        if design(current["body"]) != design(old["body"]):
            kept = _keep_version(path, current["body"], "before-restore", now, art=art)["id"]
        doc = dict(current, name=_name(old["body"]), rev=new_rev(now), at=int(now), body=old["body"])
        _write(os.path.join(path, CURRENT), doc)
        return dict(doc, kept=kept)


def match(folder, body):
    """The id of the card that holds this same design, or None."""
    wanted = design(check_body(body))
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return None
    for tid in names:
        doc = read(folder, tid)
        if doc and design(doc["body"]) == wanted:
            return tid
    return None


def adopt(folder, body, now):
    """The card of a design opened from a file: the one that already holds it
    (there is True), else a new one. Its id, rev and time."""
    with LOCK:  # so one file opened twice at once makes one card
        tid = match(folder, body)
        there = tid is not None
        if not there:
            tid = new_rev(now)
            save(folder, tid, body, new_rev(now), [], now)
        doc = read(folder, tid)
        return {"id": tid, "rev": doc["rev"], "at": doc["at"], "there": there}


# Remove: 30 days in the shelf's trash

def _trash(folder):
    return os.path.join(folder, TRASH)


def remove(folder, tid, now):
    """Move a template, versions and all, to the trash. Its key, or None."""
    path = _card_folder(folder, tid)
    with LOCK:
        if not path or not os.path.isdir(path):
            return None
        os.makedirs(_trash(folder), exist_ok=True)
        stamp = int(now)
        while os.path.exists(os.path.join(_trash(folder), f"{tid}.{stamp}")):
            stamp += 1
        os.replace(path, os.path.join(_trash(folder), f"{tid}.{stamp}"))
        return f"{tid}.{stamp}"


def _trashed(folder):
    """(key, id, removed) of every template in the trash, the last removed first."""
    try:
        names = os.listdir(_trash(folder))
    except OSError:
        return []
    found = [(m.group(0), m["id"], int(m["stamp"])) for m in map(TRASHED.fullmatch, names) if m]
    return sorted(found, key=lambda item: item[2], reverse=True)


def removed(folder):
    out = []
    for key, tid, stamp in _trashed(folder):
        doc = _read_in(os.path.join(_trash(folder), key))
        if doc:
            out.append({"key": key, "id": tid, "rev": doc["rev"], "name": doc.get("name") or "", "removed": stamp,
                        "goes": stamp + TRASH_DAYS * DAY, **_counts(doc["body"])})
    return out


def put_back(folder, key):
    """Bring a removed template back whole. Its id; None when it is not in the
    trash. Raises Taken when a card with that id was made since."""
    match_ = TRASHED.fullmatch(key) if isinstance(key, str) else None
    with LOCK:
        if not match_ or not os.path.isdir(os.path.join(_trash(folder), key)):
            return None
        target = _card_folder(folder, match_["id"])
        if target and os.path.isdir(target) and os.listdir(target) == [THUMBS]:
            shutil.rmtree(target)  # only pictures, drawn while the card was being removed
        if not target or os.path.exists(target):
            raise Taken(match_["id"])
        os.replace(os.path.join(_trash(folder), key), target)
        return match_["id"]


def delete_forever(folder, key):
    """Delete one removed template and its versions for good. False when key
    is not that of a template in the trash; nothing else is ever touched."""
    if not isinstance(key, str) or not TRASHED.fullmatch(key):
        return False
    path = os.path.join(_trash(folder), key)
    with LOCK:
        if os.path.islink(path) or not os.path.isdir(path):
            return False
        shutil.rmtree(path)
        return True


def empty_trash(folder, now, clock_ok):
    """Remove what was removed over TRASH_DAYS ago, by the date in its name.
    clock_ok is False while the computer's clock has jumped ahead: then
    nothing goes, since a wrong clock would take everything at once."""
    if not clock_ok:
        return
    with LOCK:
        for key, _tid, stamp in _trashed(folder):
            if now - stamp > TRASH_DAYS * DAY:
                shutil.rmtree(os.path.join(_trash(folder), key), ignore_errors=True)
        try:
            os.rmdir(_trash(folder))  # only when empty
        except OSError:
            pass
