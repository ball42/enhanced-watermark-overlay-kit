"""Template mode API: render previews through wallrender, and keep the
library of template assets (backgrounds and logos) by asset id.

Everything here is local-only like the rest of EWOK, but templates and
uploads are still treated as untrusted: wallrender bounds the render,
asset ids follow wallrender's pattern, and only PNG and JPEG are kept.
"""

import base64
import copy
import functools
import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import threading
import time
import unicodedata
import zipfile

from flask import Blueprint, jsonify, request, send_file
from PIL import Image, ImageOps, UnidentifiedImageError

import config
import wallrender
from wallrender import AssetCache, TemplateError, render_with_lint, required_version, validate
from wallrender import sets as wsets
from wallrender.cli import SET_README, folder_assets, role_keys, stress_values
from wallrender.devices import fit_warnings
from wallrender.render import (LARGE_TEXT, MIN_FONT_PX, READABLE_MIN, _box_px, _fit_font, _lint_warnings,
                               _open, _over, _render, _rgba, _Session, to_srgb, worst_contrast)
from wallrender.roles import resolve
from wallrender.variables import substitute
from wallrender.schema import ASSET_ID, MAX_PIXELS, MAX_SIDE, newer_than
from utils import background_art, color_vision, heic, photo_details, proof_sheet, shelf
from utils.icon_area import icon_notes
from utils.pillow_target import pillow_check
from views.api import safe_filepath, temp_folder

logger = logging.getLogger(__name__)
template_bp = Blueprint("template_api", __name__, url_prefix="/api/template")

FORMATS = {"PNG": "png", "JPEG": "jpg"}
EXTENSIONS = ("png", "jpg", "jpeg")
GONE = "That asset is no longer in the library."
MAX_BUNDLE_ENTRIES = 60
# What Open reads: a bundle's files add up to at most this, uncompressed, and
# the upload itself is at most this too (not the app's 16 MB), so every .zip
# Download .zip lets through opens again. Download .zip keeps OPEN_HEADROOM
# clear of it for the form upload's multipart headers.
MAX_BUNDLE_BYTES = 64 * 1024 * 1024
OPEN_HEADROOM = 64 * 1024
# The largest .brander.json Download for JAWA writes. Open and JAWA's
# template store each take one upload of at most 16 MB (MAX_CONTENT_LENGTH,
# and JAWA's own), and a package's form upload adds its multipart headers, so
# a package keeps 64 KB clear of the limit. Base64 makes an asset a third
# bigger: a 12 MB photo does not fit.
MAX_PACKAGE_BYTES = config.MAX_CONTENT_LENGTH - 64 * 1024
# A deleted asset waits in <assets>/.trash for 30 days, so Delete can be undone
# (and a template that still names it can get it back). An asset replaced by
# an upload or an opened template waits in .trash/replaced the same way.
# Each copy keeps its own stamped name, so a second replace or delete of the
# same id keeps the first; restore takes the newest, or the copy it names.
TRASH = ".trash"
REPLACED = "replaced"
TRASH_DAYS = 30
DAY = 24 * 3600
TRASHED_NAME = re.compile(
    rf"(?P<id>{ASSET_ID.pattern})(?:\.(?P<stamp>[0-9]{{1,20}}))?\.(?:{'|'.join(EXTENSIONS)})")
# Decoded assets and resized image layers, shared by every render: a preview
# after each edit and each device of a check reuse them instead of decoding a
# 2000 px logo again. Keyed by a digest of the file's bytes, so a replaced
# asset is never drawn stale.
ASSET_CACHE = AssetCache()
# Held while an asset goes in or out of the library, so a restore never lands
# on an upload of the same id made a moment before.
LIBRARY = threading.Lock()


def _library_change(view):
    """Run a view while holding LIBRARY."""
    @functools.wraps(view)
    def held(*args, **kwargs):
        with LIBRARY:
            return view(*args, **kwargs)
    return held


def _folder():
    os.makedirs(config.TEMPLATE_ASSETS_FOLDER, exist_ok=True)
    return config.TEMPLATE_ASSETS_FOLDER


def _png_data_url(image):
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


# A photo background makes the full-size render an 8-12 MB PNG that takes
# 0.25 s to encode, for an image the page shows a few hundred pixels wide. So
# the on-screen preview of a render over an asset background is a JPEG (about
# 1.2 MB and 16 ms for a grainy 1290x2796 photo); Download preview fetches the
# lossless PNG from /preview.png instead.
PREVIEW_JPEG_QUALITY = 82
# The stress renders (long, empty, each role) sit in a two-column grid about
# 240 CSS px wide, so each is sent at most this wide: 2x for a sharp screen.
# A full 1290x2796 copy of each was 4.5 MB per edit over a photo.
STRESS_WIDTH = 480
# Full colour resolution (no 4:2:0 subsampling) keeps small coloured text
# sharp at that size, for about 140 KB over a grainy photo.
STRESS_JPEG = {"quality": 85, "subsampling": 0}
# A device check's thumbnail over a photo: a 240 px JPEG is about 12 KB, where
# the PNG was about 170 KB, and 200 devices sit in the page at once.
THUMB_JPEG_QUALITY = 85


def _over_photo(template, values):
    """Whether this render's background is an asset (a photo), for these values' role."""
    resolved, _ = resolve(template, values)
    return "asset" in (resolved.get("background") or {})


def _data_url(image, photo, quality=PREVIEW_JPEG_QUALITY, **jpeg):
    """PNG for flat colour and sharp text; JPEG over a photo, which PNG cannot
    compress."""
    if not photo:
        return _png_data_url(image)
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=quality, **jpeg)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _preview_data_url(image, template, values):
    return _data_url(image, _over_photo(template, values))


def _shrunk(image, width):
    """The image at most width wide, same shape."""
    if image.width <= width:
        return image
    height = max(1, round(image.height * width / image.width))
    # reducing_gap=1.0: a block average down to about twice the size first
    # (as _thumb does), then LANCZOS; a third of the time of LANCZOS alone.
    return image.resize((width, height), Image.LANCZOS, reducing_gap=1.0)


MAX_DEVICES = 20


def _json_body():
    """The request's JSON, or None (including JSON nested too deeply)."""
    try:
        return request.get_json(silent=True)
    except RecursionError:
        return None


def _describe(template, values, size, hidden):
    """What the render shows, for the preview image's alt: the canvas, then each
    text and QR layer drawn, with its substituted value, in layer order."""
    template, values = resolve(template, values)  # role.* text comes from the variant
    gone = {index for index, _ in hidden}
    parts = []
    for index, layer in enumerate(template.get("layers", [])):
        if index in gone or layer["type"] not in ("text", "qr"):
            continue
        if layer["type"] == "text":
            text = " ".join(substitute(layer["text"], values).split())
            if text:
                parts.append(f"text '{text}'")
        else:
            data = substitute(layer["data"], values, limit=None)
            if data:
                parts.append(f"QR {data}")
    head = f"{size[0]}×{size[1]} wallpaper"
    return f"{head}: {', '.join(parts)}" if parts else f"{head} with no text or QR"


def _render_one(template, values, assets, label, devices=(), screen="lock", width=None):
    # render_with_lint(), keeping the text fits so low contrast can carry its fix.
    # Lint, contrast and the description read the full render; only the
    # image sent is shrunk to width.
    image, missing, fits, hidden, qrs = _render(template, values, assets, fits=[], hidden=[], qrs=[],
                                                cache=ASSET_CACHE)
    warnings = _lint_warnings(template, values, assets, image, missing, fits, hidden, qrs)
    if width:
        shown = _data_url(_shrunk(image, width), _over_photo(template, values), **STRESS_JPEG)
    else:
        shown = _preview_data_url(image, template, values)
    return {"label": label, "image": shown,
            "description": _describe(template, values, image.size, hidden),
            "warnings": warnings, "kinds": [warning_kind(w) for w in warnings],
            "contrast": _contrast_fixes(fits, image.height),
            "device_warnings": fit_warnings(template, image.size, list(devices), screen),
            # Not a warning: which icons a device has, and where, nobody knows here.
            "icon_notes": icon_notes(template, image.size, devices) if screen == "home" else []}


# The fixes a low-contrast warning offers. Each is held to the worst part of
# what is behind the text (wallrender's behind_cells), as lint is. Text
# colours are opaque, so the ratio after the change is exact: what is behind
# the text does not move.
FIX_TEXT = (("white", "#FFFFFF"), ("dark", "#111111"))
BACKDROP_COLORS = ("#000000", "#FFFFFF")
BACKDROP_STEP = 0.05  # the opacity field's step
BACKDROP_MARGIN = 0.015  # of the canvas around the text, as Add panel behind uses (template.js PANEL_MARGIN)
BACKDROP_RADIUS = 0.12
BACKDROP_TRIES = 6  # real renders to confirm one; the sampled cells are almost always exact


def _needed(fit, height):
    return 3.0 if fit.used >= LARGE_TEXT * height else 4.5


def _text_ratio(fit, cells=None):
    return worst_contrast(fit.color, fit.cells if cells is None else cells)


def _contrast_fixes(fits, height):
    """For each text layer below WCAG's ratio: its ratio, the ratio it needs,
    and the plain text colour that passes (the better of white and dark), if one does."""
    fixes = []
    for fit in fits:
        ratio, needed = _text_ratio(fit), _needed(fit, height)
        if ratio >= needed:
            continue
        name, color, best = max(((n, c, worst_contrast(_rgba(c, (0, 0, 0, 255)), fit.cells))
                                 for n, c in FIX_TEXT), key=lambda option: option[2])
        fixes.append({"index": fit.index, "ratio": round(ratio, 2), "needed": needed,
                      "text": {"name": name, "color": color, "ratio": round(best, 2)} if best >= needed else None})
    return fixes


@template_bp.route("/preview", methods=["POST"])
def preview():
    body = _json_body()
    if not isinstance(body, dict) or not isinstance(body.get("values"), dict) \
            or "template" not in body:
        return jsonify({"error": "Send JSON with a template and a values object."}), 400
    template, values = body["template"], body["values"]
    devices = body.get("devices") or []
    screen = body.get("screen", "lock")
    if screen not in ("lock", "home") or not isinstance(devices, list) \
            or not all(isinstance(d, str) for d in devices) or len(devices) > MAX_DEVICES:
        return jsonify({"error": f"devices must be a list of at most {MAX_DEVICES} ids, "
                                 "and screen lock or home."}), 400
    problems = validate(template)
    if problems:
        return jsonify({"problems": problems}), 400
    try:
        template, assets = _with_art(template, body.get("adjust"))
    except BadArt as err:
        return err.answer()
    variants = [("sample", values)]
    if body.get("stress"):
        variants += [("long", stress_values(template)), ("empty", {})]
        # Each role variant with the sample device, as `wallrender preview --stress` does.
        variants += [(f"role {key}", dict(values, role=key)) for key in role_keys(template)]
    try:
        renders = [_render_one(template, v, assets, label, devices, screen) if label == "sample"
                   else _render_one(template, v, assets, label, width=STRESS_WIDTH)
                   for label, v in variants]
    except TemplateError as err:
        return jsonify({"problems": err.problems}), 422
    # The values each stress render used, so a low-contrast fix under it
    # (Add a backdrop) works out the panel for that render, not the sample.
    for render, (_, v) in zip(renders[1:], variants[1:]):
        render["values"] = v
    newer = newer_than(template, config.WALLRENDER_TARGET)
    renders[0]["warnings"] = newer + renders[0]["warnings"]
    renders[0]["kinds"] = ["target"] * len(newer) + renders[0]["kinds"]
    alike = color_vision.role_warnings(template, values, lambda asset_id: _flat_color(asset_id, assets))
    renders[0]["warnings"] += alike
    renders[0]["kinds"] += ["role"] * len(alike)
    # For the JAWA preflight: whether the release JAWA runs renders this template.
    target = ".".join(config.WALLRENDER_TARGET.split(".")[:2])
    # And whether EWOK measures text with the Pillow JAWA renders with.
    answer = {"renders": renders, "target": {"version": target, "renders": not newer, "pillow": pillow_check()}}
    if body.get("adjust") is not None:
        # A role's own background is drawn instead of the one being worked on.
        answer["adjust"] = {"shown": resolve(template, values)[0]["background"].get("asset") == ART}
    return jsonify(answer)


@template_bp.route("/preview.png", methods=["POST"])
def preview_png():
    """The sample render as a lossless PNG, the same pixels as
    `wallrender preview`: what Download preview saves."""
    body = _json_body()
    if not isinstance(body, dict) or not isinstance(body.get("values"), dict) \
            or "template" not in body:
        return jsonify({"error": "Send JSON with a template and a values object."}), 400
    problems = validate(body["template"])
    if problems:
        return jsonify({"problems": problems}), 400
    try:
        template, assets = _with_art(body["template"], body.get("adjust"))
        image, _ = render_with_lint(template, body["values"], assets, cache=ASSET_CACHE)
    except BadArt as err:
        return err.answer()
    except TemplateError as err:
        return jsonify({"problems": err.problems}), 422
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    buffer.seek(0)
    return send_file(buffer, mimetype="image/png")


def _backdrop_box(box):
    x, y = max(0.0, box["x"] - BACKDROP_MARGIN), max(0.0, box["y"] - BACKDROP_MARGIN)
    return {"x": round(x, 4), "y": round(y, 4),
            "w": round(min(1.0, box["x"] + box["w"] + BACKDROP_MARGIN) - x, 4),
            "h": round(min(1.0, box["y"] + box["h"] + BACKDROP_MARGIN) - y, 4)}


def _backdrop_options(fit, needed):
    """(opacity, colour) pairs that reach the ratio over every sampled cell
    behind the text, lowest opacity first: what to try for real, in order."""
    options = []
    for color in BACKDROP_COLORS:
        rgb = _rgba(color, (0, 0, 0, 255))[:3]
        for step in range(1, round(1 / BACKDROP_STEP) + 1):
            opacity = round(step * BACKDROP_STEP, 2)
            seen = [_over((*rgb, round(255 * opacity)), cell) for cell in fit.cells]
            if _text_ratio(fit, seen) >= needed:
                options += [(o / 100, color) for o in range(round(opacity * 100), 101, round(BACKDROP_STEP * 100))]
                break
    return sorted(options)


@template_bp.route("/backdrop", methods=["POST"])
def backdrop():
    """For a low-contrast warning's "Add a backdrop": the panel to put just
    behind a text layer, at the lowest opacity a real render confirms reaches
    WCAG's ratio. Changes nothing; the page inserts the panel."""
    body = _json_body()
    if not isinstance(body, dict) or not isinstance(body.get("values"), dict) \
            or "template" not in body or type(body.get("index")) is not int:
        return jsonify({"error": "Send JSON with a template, a values object and a layer index."}), 400
    template, values, index = body["template"], body["values"], body["index"]
    problems = validate(template)
    if problems:
        return jsonify({"problems": problems}), 400
    if not 0 <= index < len(template["layers"]) or template["layers"][index]["type"] != "text":
        return jsonify({"error": "The index must be the number of a text layer."}), 400
    try:
        template, assets = _with_art(template, body.get("adjust"))
    except BadArt as err:
        return err.answer()
    try:
        image, _, fits, _, _ = _render(template, values, assets, fits=[], cache=ASSET_CACHE)
        fit = next((f for f in fits if f.index == index), None)
        if fit is None:
            return jsonify({"error": f"Layer {index + 1} prints no text for this device."}), 422
        needed, before = _needed(fit, image.height), _text_ratio(fit)
        result = {"index": index, "from": round(before, 2), "needed": needed}
        if before >= needed:
            return jsonify({**result, "panel": None, "to": round(before, 2)})
        box = _backdrop_box(template["layers"][index]["box"])
        for opacity, color in _backdrop_options(fit, needed)[:BACKDROP_TRIES]:
            panel = {"type": "panel", "box": box, "color": color, "opacity": opacity, "radius": BACKDROP_RADIUS}
            trial = json.loads(json.dumps(template))
            trial["layers"].insert(index, panel)
            if validate(trial):
                return jsonify({"error": "The template has no room for another layer."}), 422
            _, _, trial_fits, _, _ = _render(trial, values, assets, fits=[], cache=ASSET_CACHE)
            after = next(f for f in trial_fits if f.index == index + 1)
            ratio = _text_ratio(after)
            if ratio >= needed:
                return jsonify({**result, "panel": panel, "to": round(ratio, 2)})
    except TemplateError as err:
        return jsonify({"problems": err.problems}), 422
    return jsonify({**result, "panel": None, "to": round(before, 2),
                    "error": "No backdrop reaches the ratio with this text color; change the text color instead."})


MAX_BATCH = 200
THUMB_WIDTH = 240


def _thumb(image):
    """The device check's thumbnail, at most THUMB_WIDTH wide. Image.reduce()
    averages whole blocks of pixels: about 3 ms on a 1290x2796 render, where
    thumbnail()'s resample took about 12. The sheet shows it at most 160 px
    tall, so the plain box average looks the same there."""
    return image.reduce(max(1, math.ceil(image.width / THUMB_WIDTH)))


@template_bp.route("/preview-batch", methods=["POST"])
def preview_batch():
    """Render one template for many devices (a CSV the designer loaded in the
    browser) and return a small thumbnail and the warnings for each. The
    values are used for this request only and never stored. The page sends
    the list in chunks, with the line each device starts on in the file
    (`lines`), so an unnamed one is called by it; without `lines` they are
    numbered from `first`.

    Send `set` instead of `template` to check every canvas of a template set:
    each device is rendered on each canvas, its warnings come back per canvas
    (in `canvases`, in the set's order), and its thumbnail is of the first
    canvas that warns (`thumb_canvas`), so a name cut off only on the iPad
    is seen while the iPhone is being edited.

    `adjust` is the background being worked on, as in /preview; in a set it is
    that of the canvas numbered `adjust_canvas` (from 0, the first without it)."""
    body = _json_body()
    devices = body.get("devices") if isinstance(body, dict) else None
    has_set = isinstance(body, dict) and "set" in body
    if not isinstance(devices, list) or has_set == ("template" in body) \
            or not all(isinstance(d, dict) for d in devices):
        return jsonify({"error": "Send JSON with a template (or a set) and a devices list of value objects."}), 400
    if len(devices) > MAX_BATCH:
        return jsonify({"error": f"At most {MAX_BATCH} devices at a time."}), 400
    first = body.get("first", 1)
    if type(first) is not int or first < 1:
        return jsonify({"error": "first must be a whole number from 1."}), 400
    lines = body.get("lines", list(range(first, first + len(devices))))
    if not isinstance(lines, list) or len(lines) != len(devices) \
            or not all(type(n) is int and n >= 1 for n in lines):
        return jsonify({"error": "lines must be a whole number from 1 for each device."}), 400
    if has_set:
        problems = wsets.validate_set(body["set"])
        canvases = [] if problems else wsets.expand(body["set"])
    else:
        problems = validate(body["template"])
        canvases = [{"template": body["template"]}]
    if problems:
        return jsonify({"problems": problems}), 400
    at = body.get("adjust_canvas", 0)
    if type(at) is not int or not 0 <= at < len(canvases):
        return jsonify({"error": "adjust_canvas must be the number of a canvas, from 0."}), 400
    try:
        assets = _set_with_art(body["set"] if has_set else {"canvases": []}, canvases, body.get("adjust"), at)
    except BadArt as err:
        return err.answer()
    # Each canvas's readable text size. A template with no canvas size is as
    # large as its background picture, so its first render says.
    sizes = [c["template"].get("canvas") for c in canvases]
    readable = [math.ceil(READABLE_MIN * size["height"]) if size else None for size in sizes]
    results = []
    cpu_started = time.thread_time()
    try:
        for n, values in zip(lines, devices):
            label = values.get("device_name") or values.get("serial_number") or f"Device {n}"
            checked, smallest, smaller, thumb, first_thumb = [], None, [], None, None
            for k, canvas in enumerate(canvases):
                template = canvas["template"]
                # The same render and lint as render_with_lint(), keeping the text
                # sizes it measured so the summary can name the smallest one.
                image, missing, fits, hidden, qrs = _render(template, values, assets, fits=[], hidden=[],
                                                            qrs=[], cache=ASSET_CACHE)
                warnings = _lint_warnings(template, values, assets, image, missing, fits, hidden, qrs)
                checked.append({"warnings": warnings, "kinds": [warning_kind(w) for w in warnings]})
                if readable[k] is None:
                    readable[k] = math.ceil(READABLE_MIN * image.height)
                # Across canvases, the smallest text is the one furthest below
                # its own canvas's readable size.
                for f in fits:
                    if smallest is None or f.used / readable[k] < smallest[0].used / readable[smallest[1]]:
                        smallest = (f, k)
                # Text under its set size: lint warns only below half of it.
                smaller += [{"layer": f.index, "px": f.used, "set_px": f.requested, **({"canvas": k} if has_set else {})}
                            for f in fits if f.used < f.requested]
                if thumb is None and warnings:
                    thumb = (_thumb(image), k)
                elif k == 0:
                    first_thumb = _thumb(image)
            thumb = thumb or (first_thumb, 0)  # no canvas warns: the first canvas
            photo = _over_photo(canvases[thumb[1]]["template"], values)
            result = {"label": str(label), "thumb": _data_url(thumb[0], photo, THUMB_JPEG_QUALITY),
                      "smaller_text": smaller}
            if has_set:
                f, k = smallest or (None, None)
                result.update({
                    "canvases": checked, "thumb_canvas": thumb[1],
                    "smallest_text": f and {"px": f.used, "layer": f.index, "canvas": k, "readable_px": readable[k]},
                })
            else:
                f = smallest and smallest[0]
                result.update({**checked[0], "smallest_text": f and {"px": f.used, "layer": f.index}})
            results.append(result)
    except TemplateError as err:
        return jsonify({"problems": err.problems}), 422
    out = {"results": results, "readable_px": readable[0]}
    if has_set:
        out["canvases"] = [{"id": c["id"], "label": c["label"], "readable_px": r} for c, r in zip(canvases, readable)]
    response = jsonify(out)
    # CPU time of this request's thread, which a busy machine does not inflate
    # the way it does wall time; the device check's budget test reads it.
    cpu_ms = (time.thread_time() - cpu_started) * 1000
    response.headers["Server-Timing"] = f'render;dur={cpu_ms:.1f};desc="CPU"'
    return response


NAME_KINDS = ("shrank", "cut_off", "too_small")
SIZE_STEP = 1000  # the size field's step is 0.001 of canvas height
FIT_CHECKS = 5  # the devices a fitted size is rendered for, tightest first


def _layer_shrinks(template, values, assets, index):
    """Whether this text layer prints below its set size, or lint says it was
    shortened or is cut off."""
    image, missing, fits, hidden, qrs = _render(template, values, assets, fits=[], hidden=[], qrs=[],
                                                cache=ASSET_CACHE)
    if any(f.index == index and f.used < f.requested for f in fits):
        return True  # lint warns only below half the set size
    warnings = _lint_warnings(template, values, assets, image, missing, fits, hidden, qrs)
    return any(re.match(rf"layer {index}:", w) and warning_kind(w) in NAME_KINDS for w in warnings)


def _render_size(template, values, assets):
    """(width, height) of a device's render: the canvas, or with none the
    background picture, which can be the role's own."""
    canvas = template.get("canvas")
    if canvas:
        return canvas["width"], canvas["height"]
    resolved, _ = resolve(template, values)
    return _Session(assets, ASSET_CACHE).asset(resolved["background"]["asset"]).size


def _fit_layer(template, index, devices, assets):
    """The largest size (a step of the size field) at which this text layer
    prints every device's text without shrinking: wallrender's own fit
    measures each text, then a real render and lint confirm the tightest."""
    layer = template["layers"][index]
    session = _Session(assets)
    fitted = []  # (font px that fits, whether that is the set size, wallpaper height, values)
    for values in devices:
        width, height = _render_size(template, values, assets)
        _, _, bw, bh = _box_px(layer["box"], (width, height))
        px = max(MIN_FONT_PX, round(layer["size"] * height))
        _, resolved = resolve(template, values)
        text = substitute(layer["text"], resolved)
        if text.strip():
            font, _ = _fit_font(session, text, px, bw, bh, MIN_FONT_PX, layer.get("align", "center"),
                                layer.get("weight", "regular"))
            fitted.append((round(font.size), round(font.size) >= px, height, values))
    # Tightest first, as a share of the height: one size has to do for all.
    fitted.sort(key=lambda f: f[0] / f[2])
    if fitted:
        height = fitted[0][2]
    result = {"index": index, "from": layer["size"], "readable_px": math.ceil(READABLE_MIN * height)}
    if all(fits for _, fits, _, _ in fitted):
        return {**result, "size": layer["size"], "changed": False, "fits": True}
    tightest = [v for _, _, _, v in fitted[:FIT_CHECKS]]
    size = math.floor(fitted[0][0] / height * SIZE_STEP) / SIZE_STEP
    for _ in range(4):  # hinting can leave a pixel over; step down and look again
        if round(size * height) < result["readable_px"]:
            return {**result, "size": size, "changed": False, "fits": False}
        trial = json.loads(json.dumps(template))
        trial["layers"][index]["size"] = size
        if "min_size" in layer:
            trial["layers"][index]["min_size"] = min(layer["min_size"], size)
        if not any(_layer_shrinks(trial, v, assets, index) for v in tightest):
            out = {**result, "size": size, "changed": True, "fits": True}
            if "min_size" in layer and layer["min_size"] > size:
                out["min_size"] = size
            return out
        size = round(size - 1 / SIZE_STEP, 3)
    return {**result, "size": size, "changed": False, "fits": False}


@template_bp.route("/fit-names", methods=["POST"])
def fit_names():
    """For the device check's "Fit the longest name": the size each named
    text layer needs so the devices sent (the ones whose names shrank or print
    smaller than set) print at it. Changes nothing; the page applies the sizes."""
    body = _json_body()
    devices = body.get("devices") if isinstance(body, dict) else None
    layers = body.get("layers") if isinstance(body, dict) else None
    if not isinstance(devices, list) or not devices or "template" not in body \
            or not all(isinstance(d, dict) for d in devices) \
            or not isinstance(layers, list) or not all(type(i) is int for i in layers):
        return jsonify({"error": "Send JSON with a template, a layers list and a devices list."}), 400
    if len(devices) > MAX_BATCH:
        return jsonify({"error": f"At most {MAX_BATCH} devices at a time."}), 400
    template = body["template"]
    problems = validate(template)
    if problems:
        return jsonify({"problems": problems}), 400
    count = len(template["layers"])
    if not all(0 <= i < count and template["layers"][i]["type"] == "text" for i in layers):
        return jsonify({"error": "Each layer must be the number of a text layer."}), 400
    assets = folder_assets(_folder())
    try:
        fitted = [_fit_layer(template, i, devices, assets) for i in dict.fromkeys(layers)]
    except TemplateError as err:
        return jsonify({"problems": err.problems}), 422
    return jsonify({"layers": fitted})


# What kind of problem a lint warning names, for the fleet summary. The
# order matters: a QR contrast warning is a QR problem, not a text one.
WARNING_KINDS = (
    ("qr", re.compile(r"\bQR\b")),
    ("cut_off", re.compile(r"cut off")),
    ("too_small", re.compile(r"too small to read")),
    ("shrank", re.compile(r"\bshrank\b|shortened")),
    ("missing", re.compile(r"no value|hidden because")),
    ("contrast", re.compile(r"low contrast")),
    ("glyph", re.compile(r"no glyph")),
    ("role", re.compile(r"\brole\b")),
)


def warning_kind(warning):
    for kind, pattern in WARNING_KINDS:
        if pattern.search(warning):
            return kind
    return "other"


def _asset_path(asset_id):
    """The stored file for an id, or None. Ids are checked, never joined raw."""
    if not ASSET_ID.fullmatch(asset_id or ""):
        return None
    for ext in EXTENSIONS:
        path = os.path.join(_folder(), f"{asset_id}.{ext}")
        if os.path.isfile(path):
            return path
    return None


# Letters that Unicode does not split into a base letter and a mark.
_FOLD = str.maketrans({"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "đ": "d", "ð": "d",
                       "ł": "l", "þ": "th", "ı": "i"})


def _id_from_filename(filename):
    """The id an upload takes from its file name: accents fold to their base
    letter (Ñandú.png is nandu), anything else outside a-z0-9_- becomes "-".
    Empty when nothing usable is left; static/js/template.js mirrors this."""
    stem = os.path.splitext(os.path.basename(filename or ""))[0].lower().translate(_FOLD)
    stem = "".join(c for c in unicodedata.normalize("NFKD", stem) if not unicodedata.category(c).startswith("M"))
    return re.sub(r"[^a-z0-9_-]+", "-", stem).strip("-")[:64].rstrip("-")


def _taken_ids():
    """Every id in the library or its trash. Skipping the trash keeps Undo
    after a Delete from replacing a newer file that took the id."""
    taken = {asset_id for asset_id, _path in _library_files()}
    for folder in (os.path.join(_folder(), TRASH), os.path.join(_folder(), TRASH, REPLACED)):
        if os.path.isdir(folder):
            taken.update(match["id"] for match in map(TRASHED_NAME.fullmatch, os.listdir(folder)) if match)
    return taken


def _next_generated_id():
    """asset-1, asset-2, ...: the first free one, for a file name with no
    usable letters (ロゴ.png)."""
    taken = _taken_ids()
    n = 1
    while f"asset-{n}" in taken:
        n += 1
    return f"asset-{n}"


def _trash():
    path = os.path.join(_folder(), TRASH)
    os.makedirs(path, exist_ok=True)
    return path


def _replaced():
    path = os.path.join(_trash(), REPLACED)
    os.makedirs(path, exist_ok=True)
    return path


def _trashed_copies(asset_id, folder):
    """Every copy of an id in one trash slot, newest first. A copy is kept as
    <id>.<stamp>.<ext>, the stamp being when it went in; a plain <id>.<ext>
    from before stamps counts as the oldest."""
    copies = []
    for name in os.listdir(folder):
        match = TRASHED_NAME.fullmatch(name)
        if match and match["id"] == asset_id and os.path.isfile(os.path.join(folder, name)):
            copies.append((int(match["stamp"] or 0), name))
    return [os.path.join(folder, name) for _stamp, name in sorted(copies, reverse=True)]


def _trashed_path(asset_id, folder=None):
    """The newest trashed copy of an id (in the deleted or the replaced slot), or None."""
    if not ASSET_ID.fullmatch(asset_id or ""):
        return None
    copies = _trashed_copies(asset_id, folder or _trash())
    return copies[0] if copies else None


def _trash_place(path, folder):
    """Where a library file goes in a trash slot: under a new stamp, so earlier
    copies of the same id stay there too until their 30 days are up. The
    stamp is the date those count from; the file keeps its own."""
    asset_id, ext = os.path.splitext(os.path.basename(path))
    stamp = time.time_ns()
    while True:
        kept = os.path.join(folder, f"{asset_id}.{stamp}{ext}")
        if not os.path.exists(kept):
            break
        stamp += 1
    return kept


def _to_trash(path, folder):
    shutil.move(path, _trash_place(path, folder))


def _copy_to_trash(path, folder):
    """The same, with the file left in the library too. The copy's path."""
    kept = _trash_place(path, folder)
    partial = f"{kept}.part"
    try:
        shutil.copy2(path, partial)
        os.replace(partial, kept)
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    return kept


def _take_place(source, asset_id):
    """Rename source, a whole file, to be the asset of this id; what was there
    goes to the trash's replaced slot. The id has a file at every step, and
    when one fails the library is as it was. Hold LIBRARY."""
    path = os.path.join(_folder(), asset_id + os.path.splitext(source.removesuffix(".part"))[1])
    # A file of the other type goes after the new one is in. Usually there is
    # one file or none; a crash between the two steps leaves both.
    others = [other for ext in EXTENSIONS
              if (other := os.path.join(_folder(), f"{asset_id}.{ext}")) != path and os.path.isfile(other)]
    kept = _copy_to_trash(path, _replaced()) if os.path.isfile(path) else None
    try:
        os.replace(source, path)
    except OSError:
        if kept:
            _remove(kept)  # still in the library, so not replaced
        raise
    try:
        for other in others:
            _to_trash(other, _replaced())
    except OSError:
        if not kept:
            os.replace(path, source)
        raise
    return path


def _trash_copies():
    """(slot, name, id, trashed) of every copy in the trash. trashed is in
    seconds, or None for a copy from before stamps, whose date is unknown."""
    for slot, folder in (("deleted", os.path.join(_folder(), TRASH)),
                         (REPLACED, os.path.join(_folder(), TRASH, REPLACED))):
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            match = TRASHED_NAME.fullmatch(name)
            if match and os.path.isfile(os.path.join(folder, name)):
                yield slot, name, match["id"], int(match["stamp"]) / 1e9 if match["stamp"] else None


def _slot_path(slot, name):
    return os.path.join(_folder(), TRASH, *([REPLACED] if slot == REPLACED else []), name)


def _steady():
    """Seconds that setting the computer's clock does not change. They count
    time asleep where the system can say (a Mac, Linux)."""
    clock = getattr(time, "CLOCK_BOOTTIME", getattr(time, "CLOCK_MONOTONIC", None))
    return time.monotonic() if clock is None else time.clock_gettime(clock)


_CLOCK_OFFSET = time.time() - _steady()


def _empty_trash():
    """Remove what has been in the trash longer than TRASH_DAYS, by the date
    in its name. A copy with no date stays until Delete forever. Nothing goes
    while the clock is over a day ahead of where it was when EWOK started:
    a clock set wrong would take everything at once."""
    now = time.time()
    if now - _steady() - _CLOCK_OFFSET <= DAY:
        for slot, name, _id, trashed in list(_trash_copies()):
            if trashed is not None and now - trashed > TRASH_DAYS * DAY:
                _remove(_slot_path(slot, name))
    _drop_thumbs()


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass  # gone already, from another request


def _drop_thumbs():
    """Remove the thumbnails of every id with no copy left, in the library or
    the trash. The thumbnails are listed first, so one made meanwhile stays."""
    folder = os.path.join(_folder(), THUMBS)
    made = [name for name in os.listdir(folder) if not name.endswith(".part")] if os.path.isdir(folder) else []
    if not made:
        return
    kept = {asset_id for _slot, _name, asset_id, _trashed in _trash_copies()}
    kept.update(asset_id for asset_id, _path in _library_files())
    for name in made:
        if name.split(".")[0] not in kept:
            _remove(os.path.join(folder, name))


def _image_info(asset_id, path):
    with Image.open(path, formats=tuple(FORMATS)) as img:
        return {"id": asset_id, "width": img.width, "height": img.height}


@template_bp.route("/assets", methods=["GET"])
def list_assets():
    _empty_trash()
    assets = []
    for name in sorted(os.listdir(_folder())):
        asset_id, ext = os.path.splitext(name)
        if ext.lstrip(".") in EXTENSIONS and ASSET_ID.fullmatch(asset_id):
            try:
                assets.append(_image_info(asset_id, os.path.join(_folder(), name)))
            except (OSError, Image.DecompressionBombError):
                continue  # not a readable image: leave it out of the library
    _add_made(assets)
    return jsonify({"assets": assets})


def _library_files():
    """(id, path) of every asset in the library: not the trash or thumbnails."""
    for name in sorted(os.listdir(_folder())):
        asset_id, ext = os.path.splitext(name)
        path = os.path.join(_folder(), name)
        if ext.lstrip(".") in EXTENSIONS and ASSET_ID.fullmatch(asset_id) and os.path.isfile(path):
            yield asset_id, path


@template_bp.route("/assets.zip", methods=["GET"])
def download_library():
    """The whole library as one .zip: a copy to keep somewhere else. A saved
    background carries what it was made from and how, which upload_asset() reads."""
    files = list(_library_files())
    if not files:
        return jsonify({"error": "The asset library is empty."}), 404
    buffer = io.BytesIO()
    noted, cleaned = _made(), cleaned_digests()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as library:  # PNG and JPEG are compressed already
        for _asset_id, path in files:
            _add_picture(library, path, _note_to_send(noted.get(_digest(path)), cleaned) if noted else None)
    buffer.seek(0)
    return send_file(buffer, mimetype="application/zip", as_attachment=True,
                     download_name=f"ewok-asset-library-{time.strftime('%Y-%m-%d')}.zip")


@template_bp.route("/assets", methods=["POST"])
def upload_asset():
    upload = request.files.get("file")
    if not upload:
        return jsonify({"error": "No file provided."}), 400
    asset_id = request.form.get("id") or _id_from_filename(upload.filename) or _next_generated_id()
    if not ASSET_ID.fullmatch(asset_id):
        return jsonify({"error": "Asset ids use lowercase letters, digits, - and _ "
                                 "(at most 64)."}), 400
    data = upload.read()
    note = background_art.note_in(data)
    if heic.is_heic(data):  # an iPhone photo: kept as a JPEG, which wallrender reads
        try:
            data, _ = heic.convert(data)
        except heic.HeicError as err:
            return jsonify({"error": str(err)}), 400
    stored, error = _store_asset(asset_id, data)
    if error:
        return jsonify({"error": error}), 400
    if note is not None:
        _take_note(asset_id, note)
    return jsonify(stored), 201


def _check_asset(data):
    """(format, width, height) if data really is a PNG or JPEG within
    wallrender's limits, else an error sentence."""
    try:
        with Image.open(io.BytesIO(data), formats=tuple(FORMATS)) as img:
            fmt, width, height = img.format, img.width, img.height
            img.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        return "That file is not a readable PNG or JPEG image."
    if fmt not in FORMATS:
        return "Assets must be PNG or JPEG."
    if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        return f"Assets are limited to {MAX_SIDE}px per side."
    return fmt, width, height


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()


def _same_picture(path, data):
    """Whether a library file is data (which has no details). One an older
    EWOK kept with its details is the same picture without them."""
    return data in (kept := _read(path), photo_details.strip(kept))


def _to_send(path):
    """A library file as it leaves EWOK: never with where or with what it was
    taken, though one kept before EWOK-195 may still hold that here."""
    return photo_details.strip(_read(path))


def _add_picture(bundle, path, note=None):
    data = _to_send(path)
    if note and data.startswith(photo_details.JPEG_START):
        data = background_art.with_note(data, note)
    entry = zipfile.ZipInfo.from_file(path, os.path.basename(path), strict_timestamps=False)
    bundle.writestr(entry, data, bundle.compression)


def _store_asset(asset_id, data):
    """Keep data as <id>.png or .jpg, without its details (where, when and with
    what it was taken). A different file already under that id moves to the
    trash's replaced slot, so restore can bring it back. Returns (info, None) or (None, error)."""
    raw, data = data, photo_details.strip(data)
    checked = _check_asset(data)
    if isinstance(checked, str):
        return None, checked
    fmt, width, height = checked
    info = {"id": asset_id, "width": width, "height": height}
    path = os.path.join(_folder(), f"{asset_id}.{FORMATS[fmt]}")
    with LIBRARY:
        old = _asset_path(asset_id)
        if data != raw:
            _note_cleaned(raw, data)
        if old and _same_picture(old, data):
            if _read(old) != data:  # kept with its details before; the same picture, so nothing to undo
                _write_over(old, data)
            return info, None
        _empty_trash()
        # Whole on disk before it takes the old one's place, so a full disk loses neither.
        partial = f"{path}.part"
        try:
            with open(partial, "wb") as handle:
                handle.write(data)
            _take_place(partial, asset_id)
        finally:
            if os.path.exists(partial):
                os.remove(partial)
    return info, None


# --- Background art: a library picture made ready to print over ------------

# The designer sends the picture it is working on and its settings (`adjust`)
# with a render, which draws the result as the template's background. Save
# keeps it as an ordinary asset, so the template, wallrender and JAWA know
# nothing of this. What it was made from and how is noted here, under the
# digest of the made file, so an older copy put back from the trash has its
# own settings and a picture uploaded in its place has none.
MADE = ".made.json"
ART = "ewok-art-in-progress"  # the id the picture being worked on has during a render
VIEW_SIDE = 800  # the picture the crop frame is drawn on: 2x for a sharp screen
# The opened picture, and its crop at the canvas size, so moving Darken or
# Tint costs neither again.
ART_CACHE = AssetCache(160 * 1024 * 1024)
_DIGESTS = {}  # path: ((mtime, size), sha256)


class BadArt(Exception):
    """A background that can't be drawn, and the answer that says why."""

    def __init__(self, sentence, status=400):
        super().__init__(sentence)
        self.status = status

    def answer(self):
        return jsonify({"error": str(self), "problems": [str(self)]}), self.status


def _art_source(asset_id):
    """(key, the picture as opaque RGB), opened once per file."""
    path = _asset_path(asset_id) if isinstance(asset_id, str) else None
    if not path:
        raise BadArt(GONE, 404)
    try:
        stat = os.stat(path)
        key = (path, stat.st_mtime_ns, stat.st_size)
        picture = ART_CACHE.get(key)
        if picture is None:
            picture = background_art.opaque(_open(asset_id, _read(path))[0])
            ART_CACHE.put(key, picture, picture.width * picture.height * 3)
    except TemplateError as err:
        raise BadArt(f"{err.problems[0].capitalize()}.") from err
    except FileNotFoundError as err:  # deleted meanwhile
        raise BadArt(GONE, 404) from err
    return key, picture


def _draw_art(asset_id, size, settings):
    problem = background_art.problem(settings)
    if problem:
        raise BadArt(problem)
    key, source = _art_source(asset_id)
    key = (*key, size, *(settings[name] for name in ("x", "y", "zoom", "blur")))
    soft = ART_CACHE.get(key)
    if soft is None:
        soft = background_art.soften(source, size, settings)
        ART_CACHE.put(key, soft, size[0] * size[1] * 3)
    return background_art.shade(soft, settings)


def _with_art(template, adjust):
    """(template, asset resolver) for a render: the library's, or with the
    background being worked on in place of the template's own."""
    library = folder_assets(_folder())
    if adjust is None:
        return template, library
    if not isinstance(adjust, dict):
        raise BadArt("The background being worked on must be a source and its settings.")
    canvas = template.get("canvas")
    if not canvas:
        raise BadArt("Pick a canvas size first: the picture is cropped to it.")
    art = _draw_art(adjust.get("source"), (canvas["width"], canvas["height"]), adjust.get("settings"))
    return {**template, "background": {"asset": ART}}, lambda asset_id: art if asset_id == ART else library(asset_id)


def _set_with_art(tset, canvases, adjust, at=0):
    """The asset resolver for a set's expanded canvases, with the background
    being worked on put on canvas `at`. The first canvas's shows on each canvas
    with no background of its own too."""
    canvases[at]["template"], assets = _with_art(canvases[at]["template"], adjust)
    if adjust is not None and at == 0:
        for entry, canvas in zip(tset["canvases"][1:], canvases[1:]):
            if "background" not in entry:
                canvas["template"]["background"] = canvases[0]["template"]["background"]
    return assets


def _digest(path):
    """A library file's sha256, read again only when the file changes."""
    stat = os.stat(path)
    key = (stat.st_mtime_ns, stat.st_size)
    known = _DIGESTS.get(path)
    if not known or known[0] != key:
        known = _DIGESTS[path] = (key, hashlib.sha256(_read(path)).hexdigest())
    return known[1]


ONE_COLOR = 6  # levels of 255 a picture of one colour may vary by, as a JPEG's can
_COLORS = {}  # path: ((mtime, size), (r, g, b) or None)


def _color_of(picture):
    """An RGB picture's colour when it is one colour all over, else None."""
    parts = picture.getextrema()
    return None if any(high - low > ONE_COLOR for low, high in parts) else tuple((low + high) // 2 for low, high in parts)


def _one_color(asset_id, data):
    """_color_of() a library file. A photo is told by its size, unopened: a
    flat picture packs to far less than a tenth of a byte for each pixel."""
    with Image.open(io.BytesIO(data), formats=tuple(FORMATS)) as header:
        if len(data) > 100_000 + header.width * header.height / 10:
            return None
    return _color_of(background_art.opaque(_open(asset_id, data)[0]))


def _flat_color(asset_id, assets):
    """The colour a background picture is all over, or None for a photo (or one
    that can't be read), for the "roles look alike" warning. Each file is
    looked at once, until it changes, so an edit costs the same with one role
    or thirty. `assets` has the background being worked on."""
    if asset_id == ART:
        return _color_of(assets(ART))
    path = _asset_path(asset_id)
    if not path:
        return None
    try:
        stat = os.stat(path)
        key = (stat.st_mtime_ns, stat.st_size)
        known = _COLORS.get(path)
        if not known or known[0] != key:
            known = _COLORS[path] = (key, _one_color(asset_id, _read(path)))
        return known[1]
    except (TemplateError, OSError, Image.DecompressionBombError):
        return None


def _made():
    """{sha256 of a made file: what it was made from, and how}."""
    try:
        noted = json.loads(_read(os.path.join(_folder(), MADE)))
    except (OSError, ValueError, RecursionError):
        return {}
    return {digest: note for digest, note in noted.items() if _made_well(note)} if isinstance(noted, dict) else {}


def _made_well(note):
    return isinstance(note, dict) and isinstance(note.get("source"), str) and isinstance(note.get("sha256"), str) \
        and isinstance(note.get("canvas"), dict) and not background_art.problem(note.get("settings"))


def _note_to_send(note, cleaned):
    """A made background's note as it goes with a copy of the library. The
    original goes without its details, so it is named by that file's digest."""
    path = note and _asset_path(note["source"])
    if path and _digest(path) in (note["sha256"], cleaned.get(note["sha256"])):
        return {**note, "sha256": hashlib.sha256(_to_send(path)).hexdigest()}
    return note


def _take_note(asset_id, note):
    """Keep the note an uploaded picture came with, from a downloaded library.
    The file is untrusted, and what is noted here already stays."""
    size = _art_canvas(note["canvas"]) if _made_well(note) else None
    if not size or not ASSET_ID.fullmatch(note["source"]):
        return
    note = {"source": note["source"], "sha256": note["sha256"], "canvas": dict(zip(("width", "height"), size)),
            "settings": note["settings"]}
    with LIBRARY:
        path = _asset_path(asset_id)
        noted = _made()
        if path and _digest(path) not in noted:
            _write_over(os.path.join(_folder(), MADE), json.dumps({**noted, _digest(path): note}).encode())


def _add_made(assets):
    """Say of each asset EWOK made what from, and whether that is still there."""
    noted = _made()
    if not noted:
        return
    cleaned = cleaned_digests()
    for asset in assets:
        try:
            note = noted.get(_digest(_asset_path(asset["id"])))
            if not note:
                continue
            path = _asset_path(note["source"])
            # An original whose GPS position was taken out since is the same picture.
            same = path and _digest(path) in (note["sha256"], cleaned.get(note["sha256"]))
        except (OSError, TypeError):
            continue  # gone meanwhile
        asset["made"] = {"source": note["source"], "original": "there" if same else "changed" if path else "gone",
                         "canvas": note["canvas"], "settings": note["settings"]}


def _art_id(name):
    """lobby-bg, lobby-bg-2, ...: the first not in the library or its trash."""
    stem = re.sub(r"-bg(-\d+)?$", "", name)[:56].rstrip("-") or "photo"
    taken, n = _taken_ids(), 1
    while (asset_id := f"{stem}-bg" if n == 1 else f"{stem}-bg-{n}") in taken:
        n += 1
    return asset_id


def _art_canvas(canvas):
    """(width, height) of a canvas wallrender accepts, or None."""
    sides = [canvas.get(k) for k in ("width", "height")] if isinstance(canvas, dict) else [None]
    if not all(type(side) is int and 1 <= side <= MAX_SIDE for side in sides) or math.prod(sides) > MAX_PIXELS:
        return None
    return tuple(sides)


@template_bp.route("/backgrounds", methods=["POST"])
def save_background():
    """Keep the background being worked on, as a new asset or (`over`) in
    place of one made here before, whose old copy waits in the trash."""
    body = _json_body()
    if not isinstance(body, dict):
        return jsonify({"error": "Send JSON with a source, a canvas and settings."}), 400
    size = _art_canvas(body.get("canvas"))
    if not size:
        return jsonify({"error": f"The canvas must be at most {MAX_SIDE}px per side."}), 400
    source, settings, over = body.get("source"), body.get("settings"), body.get("over")
    try:
        data = background_art.encode(_draw_art(source, size, settings))
        original = _digest(_asset_path(source))
    except BadArt as err:
        return err.answer()
    except (OSError, TypeError):
        return jsonify({"error": GONE}), 404
    there = _asset_path(over) if isinstance(over, str) else None
    if there and _digest(there) not in _made():
        there = None  # a photo, or uploaded in its place since: never written over
    asset_id = over if there else _art_id(source)
    was = _digest(there) if there else None
    stored, error = _store_asset(asset_id, data)
    if error:
        return jsonify({"error": error}), 400
    with LIBRARY:
        digest = _digest(_asset_path(asset_id))
        note = {"source": source, "sha256": original, "canvas": dict(zip(("width", "height"), size)),
                "settings": settings}
        _write_over(os.path.join(_folder(), MADE), json.dumps({**_made(), digest: note}).encode())
    return jsonify({**stored, "replaced": was not in (None, digest)}), 201


@template_bp.route("/backgrounds/photo", methods=["POST"])
def photo_as_background():
    """The photo editor's finished picture, kept in the library under a name
    of its own: a JPEG, or a PNG when parts of it are see-through."""
    body = _json_body()
    body = body if isinstance(body, dict) else {}
    filename, name = body.get("filename"), body.get("name")
    path = safe_filepath(filename, temp_folder()) if isinstance(filename, str) else None
    if not path or not os.path.isfile(path):
        return jsonify({"error": "That picture is no longer here. Make it again."}), 404
    try:
        with Image.open(path, formats=tuple(FORMATS)) as image:
            picture = to_srgb(image)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        return jsonify({"error": "That file is not a readable PNG or JPEG image."}), 400
    if picture.getchannel("A").getextrema()[0] == 255:
        data = background_art.encode(picture.convert("RGB"))
    else:
        buffer = io.BytesIO()
        picture.save(buffer, "PNG")
        data = buffer.getvalue()
    stored, error = _store_asset(_art_id(_id_from_filename(name) if isinstance(name, str) else ""), data)
    if error:
        return jsonify({"error": error}), 400
    return jsonify(stored), 201


@template_bp.route("/assets/<asset_id>/view", methods=["GET"])
def serve_view(asset_id):
    """The picture the crop frame is drawn on: upright, at most VIEW_SIDE long."""
    try:
        _key, picture = _art_source(asset_id)
    except BadArt as err:
        return err.answer()
    small = picture.copy()
    small.thumbnail((VIEW_SIDE, VIEW_SIDE), Image.LANCZOS, reducing_gap=2.0)
    buffer = io.BytesIO()
    small.save(buffer, "JPEG", quality=THUMB_JPEG_QUALITY)
    buffer.seek(0)
    return send_file(buffer, mimetype="image/jpeg")


# --- Where a photo was taken: in a library from before EWOK-195 -----------

# Uploads lose it on the way in, and downloads never carry it. A file kept
# before still holds it on this computer: the page says how many do, and they
# are cleaned only when a person says so.
CLEANED = ".cleaned.json"
_POSITIONS = {}  # path: ((mtime, size), whether it holds a position)


def _write_over(path, data):
    """New bytes for a file in the library or its trash, whole or not at all."""
    partial = f"{path}.part"
    try:
        with open(partial, "wb") as handle:
            handle.write(data)
        os.replace(partial, path)
    finally:
        if os.path.exists(partial):
            os.remove(partial)


def cleaned_digests():
    """{sha256 of a file with its details: sha256 without}, so a version on
    the shelf that noted the first does not say its picture was replaced."""
    try:
        noted = json.loads(_read(os.path.join(_folder(), CLEANED)))
    except (OSError, ValueError):
        return {}
    return noted if isinstance(noted, dict) else {}


def _note_cleaned(raw, clean):
    """Remember that these two are one picture. Hold LIBRARY."""
    noted = cleaned_digests()
    before, after = hashlib.sha256(raw).hexdigest(), hashlib.sha256(clean).hexdigest()
    if noted.get(before) != after:
        _write_over(os.path.join(_folder(), CLEANED), json.dumps({**noted, before: after}).encode())


def _with_position():
    """(paths in the library, paths in its trash) that hold a position. A
    file is read once, then again only when it changes."""
    seen, found = {}, ([], [])
    places = [(0, path) for _id, path in _library_files()]
    places += [(1, _slot_path(slot, name)) for slot, name, _id, _trashed in _trash_copies()]
    for where, path in places:
        try:
            stat = os.stat(path)
            key = (stat.st_mtime_ns, stat.st_size)
            known = _POSITIONS.get(path)
            seen[path] = known if known and known[0] == key else (key, photo_details.holds_position(_read(path)))
        except OSError:
            continue  # gone meanwhile
        if seen[path][1]:
            found[where].append(path)
    _POSITIONS.clear()
    _POSITIONS.update(seen)
    return found


@template_bp.route("/positions", methods=["GET"])
@_library_change
def count_positions():
    """How many pictures kept here still say where they were taken."""
    library, deleted = _with_position()
    return jsonify({"library": len(library), "deleted": len(deleted)})


@template_bp.route("/positions", methods=["POST"])
@_library_change
def clean_positions():
    """Take the details out of those pictures, in the library and the trash.
    The old bytes are not kept: that would keep the position. So each file is
    replaced only when the new one draws the same picture to the pixel."""
    cleaned = failed = 0
    for path in [p for paths in _with_position() for p in paths]:
        try:
            raw = _read(path)
            clean = photo_details.strip(raw)
            if not photo_details.looks_same(raw, clean):
                failed += 1
                continue
            _note_cleaned(raw, clean)
            _write_over(path, clean)
            cleaned += 1
        except OSError:
            failed += 1
    return jsonify({"cleaned": cleaned, "failed": failed})


@template_bp.route("/assets/<asset_id>", methods=["GET"])
def serve_asset(asset_id):
    path = _asset_path(asset_id)
    if not path:
        return jsonify({"error": GONE}), 404
    return send_file(path)


# The library shows each asset at 40 px, so it gets a small thumbnail rather
# than the original (a phone photo is 2 MB, a 12 MP one 7 MB, and the page
# loads them all with the Assets panel closed). Each thumbnail is made once
# and kept in <assets>/.thumbs under the original's mtime and size, so a
# replaced or restored asset gets a new one. Rendering, Download and the
# exports still read the original.
THUMBS = ".thumbs"
THUMB_SIDE = 96
THUMB_MADE = "srgb"  # in each name, so one made before pictures were drawn as sRGB is made again
THUMB_JPEG_QUALITY = 85


def _make_thumb(path):
    """(bytes, extension) of an image file's thumbnail."""
    with Image.open(path, formats=tuple(FORMATS)) as img:
        img.draft("RGB", (THUMB_SIDE * 2, THUMB_SIDE * 2))  # JPEG: decode at a fraction of full size
        thumb = ImageOps.exif_transpose(img)
    alpha = thumb.mode in ("RGBA", "LA", "PA") or "transparency" in thumb.info
    thumb = to_srgb(thumb)  # as wallrender draws it
    if not alpha:
        thumb = thumb.convert("RGB")
    thumb.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.LANCZOS)
    buffer = io.BytesIO()
    if alpha:
        thumb.save(buffer, "PNG", optimize=True)
    else:
        thumb.save(buffer, "JPEG", quality=THUMB_JPEG_QUALITY)
    return buffer.getvalue(), "png" if alpha else "jpg"


def _thumb_path(asset_id, path):
    """The cached thumbnail of an asset file, made on first use."""
    folder = os.path.join(_folder(), THUMBS)
    os.makedirs(folder, exist_ok=True)
    stat = os.stat(path)
    key = f"{asset_id}.{stat.st_mtime_ns}-{stat.st_size}-{THUMB_MADE}"
    for ext in ("png", "jpg"):
        cached = os.path.join(folder, f"{key}.{ext}")
        if os.path.isfile(cached):
            return cached
    data, ext = _make_thumb(path)
    cached = os.path.join(folder, f"{key}.{ext}")
    partial = f"{cached}.{os.getpid()}.{time.time_ns()}.part"
    with open(partial, "wb") as handle:
        handle.write(data)
    os.replace(partial, cached)  # another request making the same one is harmless
    for name in os.listdir(folder):  # older thumbnails of this id
        if name.startswith(f"{asset_id}.") and name != os.path.basename(cached) and not name.endswith(".part"):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
    return cached


@template_bp.route("/assets/<asset_id>/thumb", methods=["GET"])
def serve_thumb(asset_id):
    path = _asset_path(asset_id)
    if not path:
        return jsonify({"error": GONE}), 404
    try:
        return send_file(_thumb_path(asset_id, path))
    except (OSError, Image.DecompressionBombError):
        return jsonify({"error": "That asset is not a readable image."}), 404


@template_bp.route("/assets/<asset_id>", methods=["DELETE"])
@_library_change
def delete_asset(asset_id):
    path = _asset_path(asset_id)
    if not path:
        return jsonify({"error": GONE}), 404
    _empty_trash()
    _to_trash(path, _trash())
    return "", 204


@template_bp.route("/assets/<asset_id>/restore", methods=["POST"])
@_library_change
def restore_asset(asset_id):
    """Move an asset back from the trash. By default that is the copy a
    replace pushed out (the library's own version from before), else the
    deleted copy; ?from=deleted (Undo after Delete) takes only the deleted
    copy. An asset uploaded under the same id since is never overwritten."""
    _empty_trash()
    if request.args.get("from") == "deleted":
        kept = _trashed_path(asset_id)
    else:
        kept = _trashed_path(asset_id, _replaced()) or _trashed_path(asset_id)
    if not kept:
        return jsonify({"error": f"Nothing to undo: {asset_id} is no longer in the trash."}), 404
    if _asset_path(asset_id):
        return jsonify({"error": f"Not restored: a newer {asset_id} is in the library."}), 409
    return _put_back(kept, asset_id)


def _put_back(kept, asset_id):
    path = os.path.join(_folder(), f"{asset_id}{os.path.splitext(kept)[1]}")
    shutil.move(kept, path)
    return jsonify(_image_info(asset_id, path))


# --- The trash: what waits there, and for how long ------------------------

TRASH_GONE = "That copy is no longer in the trash."


def _trash_item(slot, name):
    """(path, id) of one copy by its key, or None. Names are checked, never joined raw."""
    match = TRASHED_NAME.fullmatch(name)
    if slot not in ("deleted", REPLACED) or not match:
        return None
    path = _slot_path(slot, name)
    return (path, match["id"]) if os.path.isfile(path) else None


@template_bp.route("/trash", methods=["GET"])
def list_trash():
    """Every deleted or replaced copy, the newest first, with the day it goes
    for good (times in ms, as JavaScript counts them; null for no date)."""
    _empty_trash()
    items = []
    for slot, name, asset_id, trashed in _trash_copies():
        path = _slot_path(slot, name)
        at = None if trashed is None else round(trashed * 1000)
        try:
            info = _image_info(asset_id, path)
        except (OSError, Image.DecompressionBombError):
            info = {"id": asset_id, "width": None, "height": None}  # not readable: it can still be deleted
        try:
            size = os.path.getsize(path)
        except OSError:
            continue  # gone meanwhile
        items.append({**info, "key": f"{slot}/{name}", "slot": slot, "bytes": size, "at": at,
                      "goes": None if at is None else at + TRASH_DAYS * DAY * 1000})
    items.sort(key=lambda item: item["at"] or 0, reverse=True)
    return jsonify({"items": items, "days": TRASH_DAYS})


@template_bp.route("/trash/<slot>/<name>/thumb", methods=["GET"])
def serve_trash_thumb(slot, name):
    """A thumbnail of one copy, made each time: the list is seldom open."""
    found = _trash_item(slot, name)
    if not found:
        return jsonify({"error": TRASH_GONE}), 404
    try:
        data, ext = _make_thumb(found[0])
    except (OSError, Image.DecompressionBombError):
        return jsonify({"error": "That copy is not a readable image."}), 404
    return send_file(io.BytesIO(data), mimetype="image/png" if ext == "png" else "image/jpeg")


@template_bp.route("/trash/<slot>/<name>/restore", methods=["POST"])
@_library_change
def restore_copy(slot, name):
    """Put one copy back in the library. When its id is in use, ?swap=yes
    moves the asset there now to the trash; without it nothing changes."""
    _empty_trash()
    found = _trash_item(slot, name)
    if not found:
        return jsonify({"error": TRASH_GONE}), 404
    kept, asset_id = found
    current = _asset_path(asset_id)
    if current and request.args.get("swap") != "yes":
        return jsonify({"error": f"Not restored: a newer {asset_id} is in the library."}), 409
    if current:
        return jsonify(_image_info(asset_id, _take_place(kept, asset_id)))
    return _put_back(kept, asset_id)


@template_bp.route("/trash/<slot>/<name>", methods=["DELETE"])
def delete_forever(slot, name):
    """Remove one copy for good. Gone already is the same answer."""
    found = _trash_item(slot, name)
    if found:
        _remove(found[0])
    _drop_thumbs()
    return "", 204


# --- Template sets: one design on several canvases ------------------------

# The canvases beside the one being edited are drawn smaller than the stage,
# so they come back reduced to about this many pixels on their long side
# (twice what the page shows): a 2732x2732 iPad render is a 7 MB PNG.
PROOF_MAX = 300  # devices on one sheet: as many as the page checks (FLEET_MAX in template.js)
# A flat thumbnail is a few KB and a noisy one up to about 170 KB, all from this computer.
MAX_PROOF_BYTES = 96 * 1024 * 1024
PROOF_PICTURE = re.compile(r"data:image/(?:png|jpeg);base64,")
NOT_A_SHEET = "Send JSON with a title, its words and groups of devices, each with a name, a state and a thumbnail."


def _proof_picture(url):
    """A device's thumbnail as sent, opened but not decoded yet; ValueError if it is not one."""
    found = PROOF_PICTURE.match(url)
    if not found:
        raise ValueError("not a picture")
    image = Image.open(io.BytesIO(base64.b64decode(url[found.end():], validate=True)), formats=tuple(FORMATS))
    if image.width > THUMB_WIDTH or image.width * image.height > 1_000_000:
        raise ValueError("larger than a thumbnail")
    return image


def _proof_body(body):
    """The sheet as proof_sheet.make() takes it, or None when it is not one."""
    def words(where, *keys):
        return isinstance(where, dict) and all(isinstance(where.get(k), str) and len(where[k]) <= 500 for k in keys)

    if not words(body, "title", "count", "summary", "facts") or type(body.get("ok")) is not bool:
        return None
    notes, groups = body.get("notes"), body.get("groups")
    if not isinstance(notes, list) or len(notes) > 5 or not all(isinstance(n, str) and len(n) <= 500 for n in notes):
        return None
    if not isinstance(groups, list) or not groups:
        return None
    for group in groups:
        if not words(group, "name", "count", "summary") or type(group.get("ok")) is not bool \
                or not isinstance(group.get("devices"), list) or not group["devices"]:
            return None
        for device in group["devices"]:
            if not isinstance(device, dict) or not words({"on": "", **device}, "name", "state", "on") \
                    or type(device.get("ok")) is not bool or not isinstance(device.get("thumb"), str):
                return None
    return body


@template_bp.route("/proof-sheet/unprintable", methods=["POST"])
def proof_sheet_unprintable():
    """Which of a sheet's names the PDF can only show as boxes, so the page
    can say so before the download."""
    body = _json_body()
    texts = body.get("texts") if isinstance(body, dict) else None
    # Each device's name and the canvas it is shown on, its building, and the title.
    if not isinstance(texts, list) or len(texts) > 3 * PROOF_MAX + 1 \
            or not all(isinstance(text, str) and len(text) <= 500 for text in texts):
        return jsonify({"error": "Send JSON with texts, the names on the sheet."}), 400
    return jsonify({"texts": proof_sheet.unprintable(texts)})


@template_bp.route("/proof-sheet.pdf", methods=["POST"])
def proof_sheet_pdf():
    """The proof sheet on screen as a PDF. The page sends its words and the
    thumbnails it already has, so nothing is rendered again and nothing is kept."""
    request.max_content_length = MAX_PROOF_BYTES
    sheet = _proof_body(_json_body())
    if sheet is None:
        return jsonify({"error": NOT_A_SHEET}), 400
    if sum(len(group["devices"]) for group in sheet["groups"]) > PROOF_MAX:
        return jsonify({"error": f"At most {PROOF_MAX} devices on a proof sheet."}), 400
    try:
        for group in sheet["groups"]:
            for device in group["devices"]:
                device["image"] = _proof_picture(device["thumb"])
        boxes = len(proof_sheet.unprintable(proof_sheet.names(sheet)))
        if boxes:  # whoever gets the file sees only the file
            sheet["notes"].append(f"This PDF can't print every character in {boxes} of its names: it shows boxes there. "
                                  "Print the sheet from EWOK to get them all.")
        pdf, pages = proof_sheet.make(sheet)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return jsonify({"error": "A device's picture could not be read. Check the devices again."}), 400
    response = send_file(io.BytesIO(pdf), mimetype="application/pdf", as_attachment=True,
                         download_name="proof-sheet.pdf")
    response.headers["X-Proof-Pages"] = str(pages)
    return response


SET_FRAME_PX = 1000


def _set_body():
    """(the set, its canvases expanded) or (None, an error response)."""
    body = _json_body()
    tset = body.get("set") if isinstance(body, dict) else None
    problems = wsets.validate_set(tset)
    if problems:
        return None, (jsonify({"problems": problems}), 400)
    return (tset, wsets.expand(tset)), None


@template_bp.route("/set-preview", methods=["POST"])
def set_preview():
    """Render each canvas of a set with the sample values, for the frames
    beside the stage. `skip` names canvases the page renders itself (the one
    being edited). `adjust` is the first canvas's background being worked on,
    as in /preview: each canvas with no background of its own shows it. Each
    answer says which layers sit somewhere of their own on that canvas, and
    the box every layer gets there."""
    loaded, error = _set_body()
    if error:
        return error
    tset, canvases = loaded
    body = _json_body()
    values, skip = body.get("values"), body.get("skip") or []
    if not isinstance(values, dict) or not isinstance(skip, list):
        return jsonify({"error": "Send JSON with a set, a values object and a skip list."}), 400
    try:
        assets = _set_with_art(tset, canvases, body.get("adjust"))
    except BadArt as err:
        return err.answer()
    out = []
    for canvas in canvases:
        template = canvas["template"]
        entry = {"id": canvas["id"], "label": canvas["label"],
                 "own": wsets.own_positions(tset, canvas["id"]),
                 "boxes": [layer["box"] for layer in template["layers"]]}
        if canvas["id"] not in skip:
            try:
                image, missing, fits, hidden, qrs = _render(template, values, assets, fits=[], hidden=[],
                                                            qrs=[], cache=ASSET_CACHE)
            except TemplateError as err:
                return jsonify({"problems": [f"{canvas['label']}: {p}" for p in err.problems]}), 422
            warnings = _lint_warnings(template, values, assets, image, missing, fits, hidden, qrs)
            small = image.reduce(max(1, math.ceil(max(image.size) / SET_FRAME_PX)))
            entry.update({"image": _preview_data_url(small, template, values),
                          "description": _describe(template, values, image.size, hidden),
                          "warnings": warnings, "kinds": [warning_kind(w) for w in warnings]})
        out.append(entry)
    return jsonify({"canvases": out})


@template_bp.route("/set-export", methods=["POST"])
def export_set():
    """The set as one .zip for Brander's assets folder: a template per
    canvas, the set itself (to open again), every asset, and a README. The
    same files as `wallrender set export`."""
    loaded, error = _set_body()
    if error:
        return error
    tset, canvases = loaded
    ids = list(dict.fromkeys(i for canvas in canvases for i in asset_ids(canvas["template"])))
    missing = [i for i in ids if not _asset_path(i)]
    if missing:
        return jsonify({"problems": [f"asset {i!r} is not in the library" for i in missing]}), 422
    slug = _slug(tset.get("name") or tset["template"].get("name"))
    names = {canvas["id"]: f"{slug}-{canvas['id']}.json" for canvas in canvases}
    listing = "\n".join(f"- {names[c['id']]}: {c['label']}" for c in canvases)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for canvas in canvases:
            bundle.writestr(names[canvas["id"]], json.dumps(canvas["template"], indent=2) + "\n")
        bundle.writestr(f"{slug}.set.json", json.dumps(tset, indent=2) + "\n")
        for asset_id in ids:
            _add_picture(bundle, _asset_path(asset_id))
        bundle.writestr("README.txt", SET_README.format(files=listing, set_file=f"{slug}.set.json"))
        problem = _zip_wont_open(len(buffer.getbuffer()), bundle.infolist())
    if problem:
        return jsonify({"problems": [problem]}), 413
    buffer.seek(0)
    return send_file(buffer, mimetype="application/zip", as_attachment=True,
                     download_name=f"{slug}-set.zip")


def _set_asset_ids(tset):
    """Every asset any canvas of a (valid) set draws."""
    return list(dict.fromkeys(i for c in wsets.expand(tset) for i in asset_ids(c["template"])))


def _load_set(raw):
    """(set, []) when raw is a valid set file, (None, problems) when it is a
    set with problems, (None, None) when it is not a set at all."""
    try:
        tset = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None, None
    if not (isinstance(tset, dict) and tset.get("kind") == wsets.KIND):
        return None, None
    problems = wsets.validate_set(tset)
    return (None, problems) if problems else (tset, [])


# --- Export and import: the bundle Brander uses ---------------------------


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")[:64] or "template"


def asset_ids(template):
    ids = []
    background = template.get("background") or {}
    if background.get("asset"):
        ids.append(background["asset"])
    ids += [layer["asset"] for layer in template.get("layers", []) if layer.get("type") == "image"]
    roles = template.get("roles") or {}
    variants = list((roles.get("variants") or {}).values()) + [roles.get(k) or {} for k in ("empty", "default")]
    ids += [v["background"]["asset"] for v in variants if (v.get("background") or {}).get("asset")]
    return list(dict.fromkeys(ids))


README = """This is a Brander wallpaper template made in EWOK.

1. Copy every file here into Brander's assets folder on the JAWA server
   (the template's "Assets directory" setting).
2. Set the Brander template's "Wallpaper template" setting to {name}.json
   (or name it in a template set file).
"""


@template_bp.route("/export", methods=["POST"])
def export_bundle():
    body = _json_body()
    template = body.get("template") if isinstance(body, dict) else None
    problems = validate(template)
    if problems:
        return jsonify({"problems": problems}), 400
    missing = [i for i in asset_ids(template) if not _asset_path(i)]
    if missing:
        return jsonify({"problems": [f"asset {i!r} is not in the library" for i in missing]}), 422
    name = _slug(template.get("name"))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(f"{name}.json", json.dumps(template, indent=2) + "\n")
        for asset_id in asset_ids(template):
            _add_picture(bundle, _asset_path(asset_id))
        bundle.writestr("README.txt", README.format(name=name))
        problem = _zip_wont_open(len(buffer.getbuffer()), bundle.infolist())
    if problem:
        return jsonify({"problems": [problem]}), 413
    buffer.seek(0)
    return send_file(buffer, mimetype="application/zip", as_attachment=True,
                     download_name=f"{name}.zip")


def _zip_wont_open(size, entries):
    """Why Open would refuse this .zip, naming its largest asset; None if it opens."""
    files = [e for e in entries if not e.is_dir()]
    if len(files) > MAX_BUNDLE_ENTRIES:
        return (f"the .zip would hold {len(files)} files, and Open reads at most "
                f"{MAX_BUNDLE_ENTRIES}. Use fewer image layers or role backgrounds")
    if size <= MAX_BUNDLE_BYTES - OPEN_HEADROOM and sum(e.file_size for e in files) <= MAX_BUNDLE_BYTES:
        return None
    images = [e for e in files if e.filename.rsplit(".", 1)[-1].lower() in EXTENSIONS]
    largest = max(images, key=lambda e: e.file_size)
    asset_id = largest.filename.rsplit(".", 1)[0]
    return (f"the .zip would be {_mb(size)}, and Open takes at most {_mb(MAX_BUNDLE_BYTES)}. "
            f"Its largest asset, {asset_id!r}, is {_mb(largest.file_size)}. "
            f"Save {asset_id!r} as a smaller JPEG and upload it again")


@template_bp.route("/package", methods=["POST"])
def export_package():
    """The template as a .brander.json package for JAWA's template store:
    one JSON file, assets inside as base64, nothing to unpack."""
    body = _json_body()
    template = body.get("template") if isinstance(body, dict) else None
    problems = validate(template)
    if problems:
        return jsonify({"problems": problems}), 400
    missing = [i for i in asset_ids(template) if not _asset_path(i)]
    if missing:
        return jsonify({"problems": [f"asset {i!r} is not in the library" for i in missing]}), 422
    assets = {}
    for asset_id in asset_ids(template):
        assets[asset_id] = base64.b64encode(_to_send(_asset_path(asset_id))).decode("ascii")
    name = template.get("name") or "Untitled template"
    # The store can refuse a template its vendored wallrender cannot render.
    package = {"kind": "brander-template", "format": 1, "name": name,
               "wallrender": wallrender.__version__, "requires_wallrender": required_version(template),
               "template": template, "assets": assets}
    data = (json.dumps(package, indent=1) + "\n").encode()
    if len(data) > MAX_PACKAGE_BYTES:
        return jsonify({"problems": [_too_big(len(data), assets)]}), 413
    data = io.BytesIO(data)
    response = send_file(data, mimetype="application/json", as_attachment=True,
                         download_name=f"{_slug(name)}.brander.json")
    response.headers["X-Template-SHA256"] = template_sha256(template)
    return response


def _mb(size):
    return f"{size / 2**20:.1f} MB"


def _too_big(size, assets):
    """Say which asset makes a package too big for Open and JAWA's store."""
    limit = config.MAX_CONTENT_LENGTH // 2**20
    largest = max(assets, key=lambda i: len(assets[i]))
    raw = len(base64.b64decode(assets[largest]))
    return (f"the package would be {_mb(size)}, and Open and JAWA's template store take at most "
            f"{limit} MB. Its largest asset, {largest!r}, is {_mb(raw)} ({_mb(len(assets[largest]))} "
            f"once packed). Save {largest!r} as a smaller JPEG and upload it again, or use Download .zip")


def template_sha256(template):
    """The digest JAWA's template store shows for this upload: it hashes the
    template.json it writes, the template dumped with indent 2 and a newline
    (brander_store.save_version), not the package file."""
    return hashlib.sha256((json.dumps(template, indent=2) + "\n").encode()).hexdigest()


def _load_template(raw):
    try:
        template = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None, ["the template is not valid JSON"]
    problems = validate(template)
    return (None, problems) if problems else (template, [])


def _os_litter(path):
    """Files an operating system adds when it zips a folder: macOS's
    __MACOSX/ AppleDouble copies (._name), .DS_Store, and Windows' Thumbs.db.
    A bundle re-zipped in Finder would otherwise hold a second .json."""
    parts = path.replace("\\", "/").split("/")
    name = parts[-1]
    return "__MACOSX" in parts or name.startswith("._") or name in (".DS_Store", "Thumbs.db")


@template_bp.route("/import", methods=["POST"])
def import_file():
    """Open a file: what it holds, as the design the page shows, and its card
    on the shelf. The card is made here, not by the page, so a tab closed at
    once has nothing left to send: a browser would drop a large design."""
    response = import_bundle()
    if isinstance(response, tuple):
        return response  # not opened: no card
    body = response.get_json()
    body["design"] = _as_design(body["template"], body.get("set"))
    try:
        body["card"] = shelf.adopt(config.TEMPLATE_SHELF_FOLDER, body["design"], int(time.time() * 1000))
    except (shelf.Refused, OSError):  # it still opens; the page keeps it, tries the shelf itself and says so
        logger.exception("an opened file was not put on the shelf")
        body["card"] = None
    return jsonify(body)


def _as_design(template, tset):
    """An opened file in the shape the page and the shelf keep. Anything a set
    places on its first canvas becomes the design itself, so the first canvas
    never has boxes of its own."""
    canvases = None
    if tset:
        template = copy.deepcopy(tset["template"])
        first, *rest = copy.deepcopy(tset["canvases"])
        template["canvas"] = dict(first["canvas"])
        if first.get("background"):
            template["background"] = first["background"]
        for index, fields in (first.get("layers") or {}).items():
            template["layers"][int(index)].update(fields)
        if tset.get("name") and not template.get("name"):
            template["name"] = tset["name"]
        if rest:
            canvases = [{**{k: first[k] for k in ("id", "label", "canvas") if k in first}, "layers": {}},
                        *({**c, "layers": c.get("layers") or {}} for c in rest)]
    return {"template": template, "roleLabels": {}, "canvases": canvases, "active": 0}


def import_bundle():
    # Open takes what Download .zip makes, which can be over the app's 16 MB.
    request.max_content_length = MAX_BUNDLE_BYTES
    upload = request.files.get("file")
    if not upload:
        return jsonify({"error": "No file provided."}), 400
    data = upload.read()
    if (upload.filename or "").lower().endswith(".json"):
        try:
            parsed = json.loads(data)
        except (ValueError, UnicodeDecodeError, RecursionError):
            parsed = None
        if isinstance(parsed, dict) and parsed.get("kind") == "brander-template":
            return _import_package(parsed)
        tset, problems = _load_set(data)
        if problems:
            return jsonify({"error": "That template set cannot be used.", "problems": problems}), 400
        if tset:
            return jsonify({"template": tset["template"], "set": tset, "assets": []})
        template, problems = _load_template(data)
        if problems:
            return jsonify({"error": "That template cannot be used.", "problems": problems}), 400
        return jsonify({"template": template, "assets": []})
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return jsonify({"error": "Open a template .json or an EWOK .zip bundle."}), 400
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            entries = [e for e in bundle.infolist() if not e.is_dir() and not _os_litter(e.filename)]
            if len(entries) > MAX_BUNDLE_ENTRIES or sum(e.file_size for e in entries) > MAX_BUNDLE_BYTES:
                return jsonify({"error": "That bundle is too large."}), 400
            jsons = [e for e in entries if e.filename.lower().endswith(".json")]
            # A set's .zip holds a template per canvas and the set itself:
            # the set is what opens.
            set_files = [e for e in jsons if e.filename.lower().endswith(".set.json")]
            tset = None
            if len(set_files) == 1:
                tset, problems = _load_set(bundle.read(set_files[0]))
                if problems:
                    return jsonify({"error": "That template set cannot be used.", "problems": problems}), 400
            if tset:
                template = tset["template"]
            elif len(jsons) != 1:
                return jsonify({"error": "A bundle must hold exactly one template .json, "
                                         "or one .set.json for a set."}), 400
            else:
                template, problems = _load_template(bundle.read(jsons[0]))
                if problems:
                    return jsonify({"error": "That template cannot be used.", "problems": problems}), 400
            images = {}
            for entry in entries:
                # Only the file name counts: entry paths never reach the disk.
                name = os.path.basename(entry.filename.replace("\\", "/"))
                stem, ext = os.path.splitext(name)
                if ext.lower().lstrip(".") in EXTENSIONS:
                    images[name] = (stem, entry)
            found = {stem: (name, bundle.read(entry)) for name, (stem, entry) in images.items()}
    except (zipfile.BadZipFile, OSError, EOFError):
        return jsonify({"error": "That bundle is damaged and cannot be read."}), 400
    if tset:
        response = _store_imported(template, found, used=_set_asset_ids(tset))
        if isinstance(response, tuple):
            return response  # the 409: nothing was written
        body = response.get_json()
        body["set"] = tset
        return jsonify(body)
    return _store_imported(template, found)


def _store_imported(template, found, used=None):
    """Keep only the assets the template uses (so a bundle cannot quietly
    replace unrelated library assets). A different file under an id the
    library already has is a conflict: without replace=yes or replace=no
    the answer is a 409 naming them, and nothing is written. replace=no
    keeps the library's copies; replace=yes moves them to the trash."""
    used = set(asset_ids(template) if used is None else used)
    choice = request.form.get("replace")
    usable, skipped = {}, []
    for asset_id, (name, data) in found.items():
        if asset_id not in used:
            skipped.append(f"{name}: not used by the template")
        elif not ASSET_ID.fullmatch(asset_id):
            skipped.append(f"{name}: not a valid asset id")
        else:
            usable[asset_id] = (name, data, photo_details.strip(data))
    conflicts = sorted(
        asset_id for asset_id, (_, _raw, data) in usable.items()
        if (path := _asset_path(asset_id)) and not _same_picture(path, data)
        and not isinstance(_check_asset(data), str))
    if conflicts and choice not in ("yes", "no"):
        return jsonify({"error": "That template has assets with the same ids as library assets.",
                        "conflicts": conflicts}), 409
    added, replaced, kept = [], [], []
    for asset_id, (name, data, _clean) in usable.items():
        if asset_id in conflicts and choice == "no":
            kept.append(asset_id)
            continue
        stored, error = _store_asset(asset_id, data)
        if error:
            skipped.append(f"{name}: {error}")
            continue
        added.append(stored["id"])
        if asset_id in conflicts:
            replaced.append(asset_id)
    return jsonify({"template": template, "assets": added, "replaced": replaced,
                    "kept": kept, "skipped": skipped})


def _import_package(package):
    """Open a .brander.json: its template, and the assets it uses."""
    template, problems = _load_template(json.dumps(package.get("template")))
    if problems:
        return jsonify({"error": "That template cannot be used.", "problems": problems}), 400
    assets = package.get("assets")
    if not isinstance(assets, dict) or len(assets) > MAX_BUNDLE_ENTRIES:
        return jsonify({"error": "That package's assets are not usable."}), 400
    found, bad = {}, []
    for asset_id, encoded in assets.items():
        try:
            found[str(asset_id)] = (str(asset_id), base64.b64decode(encoded, validate=True))
        except (ValueError, TypeError):
            bad.append(f"{asset_id}: not valid base64")
    response = _store_imported(template, found)
    if isinstance(response, tuple):
        return response  # the 409: nothing was written
    body = response.get_json()
    body["skipped"] = bad + body["skipped"]
    return jsonify(body)
