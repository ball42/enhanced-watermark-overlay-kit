"""Template sets: one design on several canvases.

An iPhone and an iPad version of a wallpaper share their words, colors and
QR data; only where things sit differs. A set file holds the design once
(`template`, an ordinary schema v1 template) and a list of `canvases`. Each
canvas has its own size, an optional background of its own, and its own
`box`, `size` or `min_size` for any layer, keyed by the layer's index (from
0, as in `template.layers`). Everything else is shared, so an edit to the
text is made once and every canvas shows it.

A layer with no position of its own on a canvas is linked: it is placed
from where it sits on the first canvas (the same center, as fractions, and
the same shape in pixels, scaled so the first canvas fits inside this one).
Move it on the first canvas and it moves on every linked canvas too.

`expand(tset)` turns a set into one plain template per canvas: those are
what a device renders, so nothing downstream needs to know about sets.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from .schema import ASSET_ID, MAX_TEXT_SIZE, TemplateError, validate

KIND = "wallrender-set"
SET_VERSION = 1
MAX_CANVASES = 8
MAX_LABEL = 64
LAYOUT_FIELDS = ("box", "min_size", "size")  # what a canvas may change on a shared layer
CANVAS_FIELDS = {"id", "label", "canvas", "background", "layers"}

# The canvases EWOK's designer offers, by id: (label, width, height).
CANVASES = {
    "iphone": ("iPhone (portrait)", 1290, 2796),
    "ipad-square": ("iPad (square)", 2732, 2732),
    "ipad-portrait": ('iPad Pro 12.9" (portrait)', 2048, 2732),
}


class SetError(TemplateError):
    """The set failed validation, or a canvas could not be added."""


def _canvas_size(canvas: Any) -> tuple[int, int] | None:
    if isinstance(canvas, dict) and type(canvas.get("width")) is int and type(canvas.get("height")) is int:
        return canvas["width"], canvas["height"]
    return None


def _apply(template: dict, entry: dict) -> None:
    for key, fields in (entry.get("layers") or {}).items():
        template["layers"][int(key)].update(copy.deepcopy(fields))


def _merged(base: dict, entry: dict, first: dict | None = None) -> dict:
    """The plain template for one canvas entry (entries already checked).
    On any canvas but the first, a layer with no position of its own is
    placed from where it sits on the first canvas (it stays linked)."""
    template = copy.deepcopy(base)
    template["canvas"] = copy.deepcopy(entry["canvas"])
    if "background" in entry:
        template["background"] = copy.deepcopy(entry["background"])
    if first is not None and first is not entry:
        on_first = _merged(base, first)
        src, dst = _canvas_size(first["canvas"]), _canvas_size(entry["canvas"])
        for layer, placed in zip(template["layers"], on_first["layers"]):
            layer.update(_relayout(placed, src, dst))
    _apply(template, entry)
    return template


def validate_set(tset: Any) -> list[str]:
    """Return a list of problems; empty means every canvas can be rendered.
    Layers are numbered from 1 in messages, as the designer numbers them."""
    if not isinstance(tset, dict) or tset.get("kind") != KIND:
        return [f"a set must be a JSON object with kind {KIND!r}"]
    problems: list[str] = []
    if tset.get("set_version") != SET_VERSION or isinstance(tset.get("set_version"), bool):
        problems.append(f"set_version must be {SET_VERSION}")
    base = tset.get("template")
    base_problems = validate(base)
    if base_problems:
        return problems + [f"template: {p}" for p in base_problems]
    canvases = tset.get("canvases")
    if not isinstance(canvases, list) or not 1 <= len(canvases) <= MAX_CANVASES:
        return problems + [f"canvases must be a list of 1 to {MAX_CANVASES}"]
    count = len(base.get("layers", []))
    seen: set = set()
    first_ok = False
    for n, entry in enumerate(canvases):
        before = len(problems)
        if not isinstance(entry, dict):
            problems.append(f"canvas {n + 1}: must be an object")
            continue
        label = entry.get("label")
        where = label if isinstance(label, str) and 0 < len(label) <= MAX_LABEL else f"canvas {n + 1}"
        if where != label:
            problems.append(f"{where}: label must be text of 1 to {MAX_LABEL} characters")
        unknown = set(entry) - CANVAS_FIELDS
        if unknown:
            problems.append(f"{where}: unknown fields {sorted(map(str, unknown))}")
        canvas_id = entry.get("id")
        if not (isinstance(canvas_id, str) and ASSET_ID.fullmatch(canvas_id)):
            problems.append(f"{where}: id must match {ASSET_ID.pattern}")
        elif canvas_id in seen:
            problems.append(f"canvas id {canvas_id!r} is used twice")
        seen.add(canvas_id)
        if _canvas_size(entry.get("canvas")) is None:
            problems.append(f"{where}: canvas needs whole-pixel width and height")
            continue
        layers = entry.get("layers", {})
        if not isinstance(layers, dict):
            problems.append(f"{where}: layers must map a layer index to its own box, size or min_size")
            continue
        broken = False
        for key, fields in layers.items():
            if not (isinstance(key, str) and re.fullmatch(r"[0-9]{1,3}", key)) or int(key) >= count:
                shown = int(key) + 1 if isinstance(key, str) and re.fullmatch(r"[0-9]+", key) else repr(key)
                problems.append(f"{where}: layer {shown} does not exist")
                broken = True
                continue
            extra = set(fields) - set(LAYOUT_FIELDS) if isinstance(fields, dict) else {"(not an object)"}
            if extra:
                problems.append(f"{where}: layer {int(key) + 1} may only change {list(LAYOUT_FIELDS)}, "
                                f"not {sorted(map(str, extra))}")
                broken = True
        if broken:
            continue
        if n and not first_ok:
            continue  # linked layers are placed from the first canvas: fix it first
        for problem in validate(_merged(base, entry, canvases[0] if n else None)):
            problems.append(f"{where}: {_from_one(problem)}")
        if n == 0:
            first_ok = len(problems) == before
    return problems


def _from_one(problem: str) -> str:
    return re.sub(r"\blayer (\d+)", lambda m: f"layer {int(m.group(1)) + 1}", problem)


def expand(tset: dict) -> list[dict]:
    """One {"id", "label", "template"} per canvas, in the set's order.
    Raises SetError when validate_set finds problems."""
    problems = validate_set(tset)
    if problems:
        raise SetError(problems)
    name = tset["template"].get("name") or tset.get("name") or "Untitled"
    out = []
    first = tset["canvases"][0]
    for entry in tset["canvases"]:
        template = _merged(tset["template"], entry, first)
        template["name"] = f"{name} ({entry['label']})"
        out.append({"id": entry["id"], "label": entry["label"], "template": template})
    return out


def own_positions(tset: dict, canvas_id: str) -> list[int]:
    """The layers (indexes from 0) that sit somewhere of their own on this canvas."""
    for entry in tset.get("canvases", []):
        if entry.get("id") == canvas_id:
            return sorted(int(k) for k, fields in (entry.get("layers") or {}).items() if "box" in fields)
    raise SetError([f"no canvas {canvas_id!r} in the set"])


def set_text(tset: dict, index: int, text: str) -> dict:
    """A copy of the set with layer `index`'s shared text changed on every canvas."""
    out = copy.deepcopy(tset)
    out["template"]["layers"][index]["text"] = text
    return out


def _wrap(template: dict) -> dict:
    """A one-canvas set made from a plain template."""
    size = _canvas_size(template.get("canvas"))
    if size is None:
        raise SetError(["the template needs a canvas size to start a set (its background sets it today)"])
    found = [(cid, label) for cid, (label, w, h) in CANVASES.items() if (w, h) == size]
    canvas_id, label = found[0] if found else ("canvas", f"{size[0]}×{size[1]}")
    return {"kind": KIND, "set_version": SET_VERSION, "name": template.get("name") or "Untitled",
            "template": copy.deepcopy(template),
            "canvases": [{"id": canvas_id, "label": label, "canvas": dict(template["canvas"]), "layers": {}}]}


def _clamp(start: float, length: float) -> float:
    return round(min(max(start, 0.0), 1.0 - length), 4)


def _relayout(layer: dict, src: tuple[int, int], dst: tuple[int, int]) -> dict:
    """The layer's box and text size on the new canvas: the same place (its
    center, as fractions) and the same shape in pixels, scaled by how much
    the first canvas must shrink or grow to fit inside the new one."""
    (w1, h1), (w2, h2) = src, dst
    scale = min(w2 / w1, h2 / h1)
    box = layer["box"]
    w = min(round(box["w"] * w1 * scale / w2, 4), 1.0)
    h = min(round(box["h"] * h1 * scale / h2, 4), 1.0)
    out = {"box": {"x": _clamp(box["x"] + box["w"] / 2 - w / 2, w), "y": _clamp(box["y"] + box["h"] / 2 - h / 2, h),
                   "w": w, "h": h}}
    for key in ("size", "min_size"):
        if key in layer:
            out[key] = min(round(layer[key] * h1 * scale / h2, 5), MAX_TEXT_SIZE)
    if "min_size" in out and "size" in out:
        out["min_size"] = min(out["min_size"], out["size"])
    return out


def add_canvas(source: dict, canvas_id: str) -> dict:
    """A copy of `source` (a set, or a plain template) with one more canvas
    from CANVASES, laid out from the set's first canvas."""
    if canvas_id not in CANVASES:
        raise SetError([f"unknown canvas {canvas_id!r}; use one of {', '.join(CANVASES)}"])
    tset = copy.deepcopy(source) if isinstance(source, dict) and source.get("kind") == KIND else _wrap(source)
    problems = validate_set(tset)
    if problems:
        raise SetError(problems)
    if any(entry["id"] == canvas_id for entry in tset["canvases"]):
        raise SetError([f"the set already has {CANVASES[canvas_id][0]}"])
    if len(tset["canvases"]) >= MAX_CANVASES:
        raise SetError([f"a set holds at most {MAX_CANVASES} canvases"])
    label, width, height = CANVASES[canvas_id]
    tset["canvases"].append({"id": canvas_id, "label": label,
                             "canvas": {"width": width, "height": height}, "layers": {}})
    return tset


def asset_ids(template: dict) -> list[str]:
    """Every asset a template draws: background, image layers, role backgrounds."""
    ids = []
    if (template.get("background") or {}).get("asset"):
        ids.append(template["background"]["asset"])
    ids += [layer["asset"] for layer in template.get("layers", []) if layer.get("type") == "image"]
    roles = template.get("roles") or {}
    variants = list((roles.get("variants") or {}).values()) + [roles.get(k) or {} for k in ("empty", "default")]
    ids += [v["background"]["asset"] for v in variants if (v.get("background") or {}).get("asset")]
    return list(dict.fromkeys(ids))
