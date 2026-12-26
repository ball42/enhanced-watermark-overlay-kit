"""The shelf's API: every template saved to disk as it is edited, listed as
cards, each with its older versions (utils/shelf.py holds the storage).

Under /api/template/shelf, so local_only() refuses other sites for reads too.
A save never renders: a card's picture is made the first time it is asked
for and kept by rev, so the gallery costs one render per changed design.
"""

import hashlib
import io
import os
import time

from flask import Blueprint, jsonify, request, send_file

import config
from utils import shelf
from views import template_api
from views.template_api import ASSET_CACHE, DAY, _json_body, asset_ids
from wallrender import TemplateError, render_with_lint, validate
from wallrender.cli import folder_assets

shelf_bp = Blueprint("shelf_api", __name__, url_prefix="/api/template/shelf")

GONE = "That template is no longer on the shelf."
# The longer side of a card's picture (shown about 200 px high, twice that for
# a sharp screen) and of the large one beside a version list.
SIZES = {"thumb": 420, "large": 1040}
THUMB_JPEG_QUALITY = 85


def _folder():
    return config.TEMPLATE_SHELF_FOLDER


def _now():
    return int(time.time() * 1000)


def _clock_ok():
    """False while the clock is over a day ahead of where it was when EWOK
    started, as for the asset trash."""
    return time.time() - template_api._steady() - template_api._CLOCK_OFFSET <= DAY


def _art():
    """For utils/shelf.py: the digest of each picture a design uses, as the
    library has it now. Reads a file once per request."""
    digests = {}

    def digest(asset_id):
        if asset_id not in digests:
            path = template_api._asset_path(asset_id)
            try:
                with open(path, "rb") as handle:
                    digests[asset_id] = hashlib.file_digest(handle, "sha256").hexdigest()
            except (TypeError, OSError):  # not in the library, or gone meanwhile
                digests[asset_id] = None
        return digests[asset_id]

    return lambda body: {asset_id: digest(asset_id) for asset_id in _body_assets(body)}


def _body_assets(body):
    """The asset ids of a design on every canvas. The shelf keeps designs that
    don't validate too; one whose assets can't be read has none."""
    try:
        ids = asset_ids(body["template"]) + [canvas["background"]["asset"] for canvas in body["canvases"] or []
                                             if (canvas.get("background") or {}).get("asset")]
        return list(dict.fromkeys(i for i in ids if isinstance(i, str)))
    except (AttributeError, KeyError, TypeError):
        return []


def _gone():
    return jsonify({"error": GONE}), 404


@shelf_bp.route("", methods=["GET"])
def list_shelf():
    shelf.empty_trash(_folder(), _now(), _clock_ok())
    return jsonify({"templates": shelf.cards(_folder()), "removed": shelf.removed(_folder())})


@shelf_bp.route("/match", methods=["POST"])
def match():
    """Which card already holds this design, so opening a file twice lands on one card."""
    body = _json_body()
    try:
        tid = shelf.match(_folder(), body.get("body") if isinstance(body, dict) else None)
    except shelf.Refused as err:
        return jsonify({"error": str(err)}), 400
    doc = shelf.read(_folder(), tid) if tid else None
    return jsonify({"id": tid, "rev": doc["rev"], "at": doc["at"]} if doc else {"id": None})


@shelf_bp.route("/<tid>", methods=["GET"])
def open_template(tid):
    doc = shelf.read(_folder(), tid)
    return jsonify(_public(doc)) if doc else _gone()


def _public(doc):
    return {key: doc.get(key) for key in ("id", "name", "rev", "at", "body", "kept") if key in doc}


@shelf_bp.route("/<tid>", methods=["PUT"])
def save(tid):
    if not shelf.valid_id(tid):
        return _gone()
    sent = _json_body()
    if not isinstance(sent, dict):
        return jsonify({"error": "Send JSON with a body, its rev and the revs it has seen."}), 400
    try:
        return jsonify(shelf.save(_folder(), tid, sent.get("body"), sent.get("rev"), sent.get("seen"),
                                  _now(), at=sent.get("at"), art=_art()))
    except shelf.Refused as err:
        return jsonify({"error": str(err)}), 400
    except shelf.Conflict as err:
        return _changed_elsewhere(err)


@shelf_bp.route("/<tid>", methods=["PATCH"])
def save_changes(tid):
    """The last save of a closing tab whose design is too large to send whole."""
    sent = _json_body()
    if not isinstance(sent, dict):
        return jsonify({"error": "Send JSON with a rev and the changes since the saves they were made from."}), 400
    try:
        kept = shelf.save_changes(_folder(), tid, sent.get("rev"), sent.get("from"), _now(), art=_art())
    except shelf.Refused as err:
        return jsonify({"error": str(err)}), 400
    except shelf.Conflict as err:
        return _changed_elsewhere(err)
    return jsonify(kept) if kept else _gone()


def _changed_elsewhere(err):
    return jsonify({"error": "This template was changed in another tab or browser since this one opened it.",
                    "current": _public(err.current)}), 409


@shelf_bp.route("/<tid>", methods=["DELETE"])
def remove(tid):
    key = shelf.remove(_folder(), tid, _now())
    return jsonify({"key": key}) if key else _gone()


@shelf_bp.route("/removed/<key>/restore", methods=["POST"])
def bring_back(key):
    try:
        tid = shelf.put_back(_folder(), key)
    except shelf.Taken:
        return jsonify({"error": "Not restored: a newer template took its place on the shelf. "
                                 "Remove that one first, or keep it."}), 409
    return jsonify({"id": tid}) if tid else (jsonify({"error": "That template is no longer in the trash."}), 404)


@shelf_bp.route("/removed/<key>", methods=["DELETE"])
def delete_forever(key):
    try:
        done = shelf.delete_forever(_folder(), key)
    except OSError as err:
        return jsonify({"error": f"Some of its files could not be deleted ({err.strerror})."}), 500
    return jsonify({"deleted": key}) if done else (jsonify({"error": "That template is no longer in the trash."}), 404)


@shelf_bp.route("/<tid>/versions", methods=["GET"])
def list_versions(tid):
    doc = shelf.read(_folder(), tid)
    if not doc:
        return _gone()
    body = doc["body"]
    return jsonify({"versions": shelf.versions(_folder(), tid, art=_art(),
                                               cleaned=template_api.cleaned_digests()),
                    "current": {"rev": doc["rev"], "at": doc["at"], "name": doc.get("name") or "",
                                "layers": len(body["template"]["layers"]), "canvases": len(body["canvases"] or [])}})


@shelf_bp.route("/<tid>/versions", methods=["POST"])
def keep_version(tid):
    sent = _json_body()
    if not isinstance(sent, dict):
        return jsonify({"error": "Send JSON with a body and why it is kept."}), 400
    try:
        kept = shelf.add_version(_folder(), tid, sent.get("body"), sent.get("why"), _now(),
                                 file=sent.get("file"), sha256=sent.get("sha256"), art=_art())
    except shelf.Refused as err:
        return jsonify({"error": str(err)}), 400
    return jsonify(kept) if kept else _gone()


@shelf_bp.route("/<tid>/versions/<vid>/restore", methods=["POST"])
def restore(tid, vid):
    """409 with art, writing nothing, when a picture of the version was
    replaced, is gone or was never noted: the page says so and posts again
    with ?art=today."""
    art = _art()
    old = shelf.version(_folder(), tid, vid)
    changes = shelf.art_changes(old, art(old["body"]), template_api.cleaned_digests()) if old else None
    if changes and request.args.get("art") != "today":
        ids = ", ".join(changes["changed"] + changes["missing"] + changes["unknown"])
        return jsonify({"error": f"Pictures may differ from when this version was kept: {ids}.", "art": changes}), 409
    doc = shelf.restore(_folder(), tid, vid, _now(), art=art)
    return jsonify(_public(doc)) if doc else (jsonify({"error": "That version is no longer kept."}), 404)


# Pictures

def _assets_key(template):
    """Changes when a file the design draws changes, so a replaced logo is not shown stale."""
    seen = []
    for asset_id in asset_ids(template):
        path = template_api._asset_path(asset_id) if isinstance(asset_id, str) else None
        stat = os.stat(path) if path else None
        seen.append((asset_id, stat.st_mtime_ns if stat else 0, stat.st_size if stat else 0))
    return hashlib.sha256(repr(seen).encode("utf-8")).hexdigest()[:8]


def _picture(tid, prefix, body, size):
    """The path of a design's cached JPEG, rendered on first use. Raises
    TemplateError when the design can't be drawn."""
    template = body["template"]
    problems = validate(template)
    if problems:
        raise TemplateError(problems)
    folder = os.path.join(_folder(), tid, shelf.THUMBS)
    cached = os.path.join(folder, f"{prefix}.{_assets_key(template)}.{size}.jpg")
    if os.path.isfile(cached):
        return cached
    image, _warnings = render_with_lint(template, config.SAMPLE_DEVICES[0]["values"],
                                        folder_assets(template_api._folder()), cache=ASSET_CACHE)
    image = image.convert("RGB")
    image.thumbnail((SIZES[size], SIZES[size]))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=THUMB_JPEG_QUALITY)
    try:
        os.mkdir(folder)  # never the card's own folder: it may have been removed meanwhile
    except FileExistsError:
        pass
    partial = f"{cached}.{os.getpid()}.{time.time_ns()}.part"
    with open(partial, "wb") as handle:
        handle.write(buffer.getvalue())
    os.replace(partial, cached)
    if prefix.startswith("c"):  # pictures of the design before this edit
        for name in os.listdir(folder):
            if name.startswith("c") and not name.startswith(f"{prefix}.") and not name.endswith(".part"):
                template_api._remove(os.path.join(folder, name))
    return cached


def _serve_picture(tid, prefix, doc):
    size = request.args.get("size", "thumb")
    if size not in SIZES:
        return jsonify({"error": "size is thumb or large."}), 400
    try:
        return send_file(_picture(tid, prefix, doc["body"], size), mimetype="image/jpeg", max_age=0)
    except TemplateError as err:
        return jsonify({"error": f"This design can't be drawn yet: {'; '.join(err.problems[:2])}"}), 422
    except FileNotFoundError:
        return _gone()
    except (KeyError, TypeError, ValueError, OSError) as err:
        return jsonify({"error": f"This design can't be drawn yet: {err}"}), 422


@shelf_bp.route("/<tid>/thumb", methods=["GET"])
def thumb(tid):
    doc = shelf.read(_folder(), tid)
    return _serve_picture(tid, f"c{doc['rev']}", doc) if doc else _gone()


@shelf_bp.route("/<tid>/versions/<vid>/thumb", methods=["GET"])
def version_thumb(tid, vid):
    doc = shelf.version(_folder(), tid, vid)
    return _serve_picture(tid, f"v{vid}", doc) if doc else (jsonify({"error": "That version is no longer kept."}), 404)
