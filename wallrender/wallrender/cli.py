"""`wallrender preview TEMPLATE VALUES -o OUT.png`: render a template with
sample device values and print what a designer should fix.
`wallrender devices`: list the device ids that --devices takes.
`wallrender set add|preview|export`: one design on several canvases.

Exit codes: 0 written; 1 the template, values or an asset is unusable
(nothing written); 2 bad arguments; 3 written, but --strict and there
were warnings (device warnings included).
"""

from __future__ import annotations

import argparse
import base64
import binascii
import io
import json
import os
import re
import sys
import tempfile
import zipfile

from PIL import Image, ImageDraw, ImageFont

from .devices import MAX_DEVICE_IDS, device_profiles, fit_warnings
from .render import _font_bytes, render_with_lint
from .schema import ASSET_ID, TemplateError, variables_in
from .sets import CANVASES, KIND, SetError, add_canvas, asset_ids, expand, own_positions

STRESS_VALUE = "W" * 48  # wide glyphs: the worst case for one line

ASSET_EXTENSIONS = ("png", "jpg", "jpeg")


def folder_assets(folder: str):
    """Resolve asset ids to <folder>/<id>.png|jpg|jpeg, never outside it."""
    root = os.path.realpath(folder)

    def resolve(asset_id: str) -> bytes:
        if ASSET_ID.fullmatch(asset_id):
            for ext in ASSET_EXTENSIONS:
                path = os.path.realpath(os.path.join(root, f"{asset_id}.{ext}"))
                if path.startswith(root + os.sep) and os.path.isfile(path):
                    with open(path, "rb") as handle:
                        return handle.read()
        raise KeyError(asset_id)

    return resolve


def _load_json(path: str):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


# The one-file package EWOK's "Download for JAWA" writes and JAWA's template
# store keeps: the template plus its assets as base64.
PACKAGE_KIND = "brander-template"
PACKAGE_FORMAT = 1


def _unpack(path: str, loaded):
    """(template, {asset id: bytes}) from what `preview` was given: a bare
    template (no assets of its own) or a .brander.json package. Raises
    ValueError, with a plain message, for anything else with a "kind"."""
    if not (isinstance(loaded, dict) and "kind" in loaded):
        return loaded, {}
    if loaded["kind"] != PACKAGE_KIND:
        hint = " (a template set: use `wallrender set preview`)" if loaded["kind"] == KIND else ""
        raise ValueError(f"{path}: not a template or package: kind {loaded['kind']!r}{hint}")
    if loaded.get("format") != PACKAGE_FORMAT:
        raise ValueError(f"{path}: package format {loaded.get('format')!r} is not one this "
                         f"wallrender reads (it reads format {PACKAGE_FORMAT})")
    encoded = loaded.get("assets", {})
    if not isinstance(encoded, dict):
        raise ValueError(f"{path}: the package's assets are not an object of id: base64")
    assets = {}
    for asset_id, data in encoded.items():
        try:
            assets[str(asset_id)] = base64.b64decode(data, validate=True)
        except (binascii.Error, TypeError, ValueError):
            raise ValueError(f"{path}: package asset {asset_id!r} is not valid base64") from None
    return loaded.get("template"), assets


def _resolver(template_path: str, folder, embedded: dict):
    """--assets first, then the package's own copies, then the template's
    folder (a bare template has no copies of its own)."""
    if not folder:
        folder = None if embedded else os.path.dirname(os.path.abspath(template_path))
    from_folder = folder_assets(folder) if folder else None

    def resolve(asset_id: str) -> bytes:
        if from_folder:
            try:
                return from_folder(asset_id)
            except KeyError:
                pass
        if asset_id in embedded:
            return embedded[asset_id]
        raise KeyError(asset_id)

    return resolve


LAYER_REF = re.compile(r"\blayer (\d+)")
LABEL_CHARS = 40


def _describe(layer) -> str:
    """A layer as the designer's layer list names it: its type and content."""
    if not isinstance(layer, dict) or not isinstance(layer.get("type"), str):
        return ""
    kind = layer["type"]
    detail = {"text": layer.get("text"), "qr": layer.get("data"),
              "image": layer.get("asset")}.get(kind)
    if not isinstance(detail, str) or not detail:
        return f" ({kind})"
    detail = " ".join(detail.split())
    if len(detail) > LABEL_CHARS:
        detail = detail[:LABEL_CHARS - 1] + "\u2026"
    return f" ({kind}: {detail})"


def _label(template, message: str) -> str:
    """Number layers from 1, as the designer does, and say which layer it is.
    The renderer's own messages stay 0-based (JAWA reads them)."""
    layers = template.get("layers") if isinstance(template, dict) else None
    layers = layers if isinstance(layers, list) else []

    def one(match):
        i = int(match.group(1))
        return f"layer {i + 1}" + (_describe(layers[i]) if i < len(layers) else "")

    return LAYER_REF.sub(one, message)


def _paths(template: dict) -> list[str]:
    found: list[str] = []
    for layer in template.get("layers", []):
        for key in ("text", "data"):
            if isinstance(layer.get(key), str):
                found.extend(variables_in(layer[key]))
    return list(dict.fromkeys(found))


def stress_values(template: dict) -> dict:
    """Every variable the template uses, set to a long, wide value."""
    values: dict = {}
    if "roles" in template:
        values["role"] = STRESS_VALUE  # an unknown, very long role: the default variant
    for path in _paths(template):
        if "roles" in template and (path == "role" or path.startswith("role.")):
            continue  # role.* comes from the variant, not from the device
        node = values
        *parents, leaf = path.split(".")
        for part in parents:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                break
        else:
            node[leaf] = STRESS_VALUE
    return values


MAX_STRESS_ROLES = 10


def role_keys(template: dict) -> list:
    """Role variant keys to stress-render, at most MAX_STRESS_ROLES."""
    variants = (template.get("roles") or {}).get("variants") or {}
    return list(variants)[:MAX_STRESS_ROLES]


def _cannot_write(output: str, err: OSError) -> int:
    """Say in one line why the output path can't take the file; the exit code."""
    if isinstance(err, FileNotFoundError):
        why = f"the folder {os.path.dirname(output) or '.'} does not exist; create the folder first"
    else:
        why = f"{err.strerror or err}; choose another output path"
    print(f"error: {output}: {why}", file=sys.stderr)
    return 1


def _save(image, output: str) -> bool:
    """Write the render; when the path can't take it, say why in one line."""
    try:
        image.save(output)
        return True
    except ValueError:  # Pillow picks the format from the ending
        print(f"error: {output}: can't tell the image type from that name; use a name ending "
              "in .png", file=sys.stderr)
    except OSError as err:
        _cannot_write(output, err)
    return False


def _variant(template, values, assets, output: str, label: str) -> int:
    """Render one stress variant; returns how many problems it showed."""
    try:
        image, warnings = render_with_lint(template, values, assets)
    except TemplateError as err:
        for problem in err.problems:
            print(f"[{label}] error: {_label(template, problem)}", file=sys.stderr)
        return len(err.problems)
    if not _save(image, output):
        return 1
    for warning in warnings:
        print(f"[{label}] warning: {_label(template, warning)}", file=sys.stderr)
    print(f"wrote {output} ({label} values, {len(warnings)} warnings)")
    return len(warnings)


def _device_ids(text: str) -> list[str]:
    """--devices: comma-separated profile ids, or "all"."""
    known = [p["id"] for p in device_profiles()]
    if text.strip() == "all":
        return known
    ids = [part.strip() for part in text.split(",") if part.strip()]
    unknown = [i for i in ids if i not in known]
    if unknown or not ids:
        raise argparse.ArgumentTypeError(
            f"unknown device {', '.join(unknown) or '(none given)'}; "
            f"`wallrender devices` lists: {', '.join(known)}")
    return ids[:MAX_DEVICE_IDS]


def _screens(template, choice) -> list[str]:
    """--screen, else the template's own screen ("both" checks each)."""
    screen = choice or (template.get("screen") if isinstance(template, dict) else None)
    return ["lock", "home"] if screen == "both" else [screen if screen == "home" else "lock"]


def devices(_args: argparse.Namespace) -> int:
    for profile in device_profiles():
        print(f"{profile['id']:<12} {profile['name']}")
    return 0


def preview(args: argparse.Namespace) -> int:
    loaded = []
    for path in (args.template, args.values):
        try:
            loaded.append(_load_json(path))
        except (OSError, ValueError) as err:
            print(f"error: {path}: {err}", file=sys.stderr)
            return 1
    try:
        template, embedded = _unpack(args.template, loaded[0])
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    values = loaded[1]
    assets = _resolver(args.template, args.assets, embedded)
    try:
        image, warnings = render_with_lint(template, values, assets)
    except TemplateError as err:
        for problem in err.problems:
            print(f"error: {_label(template, problem)}", file=sys.stderr)
        return 1
    if not _save(image, args.output):
        return 1
    if args.devices:
        screens = _screens(template, args.screen)
        for screen in screens:
            suffix = f", {screen} screen" if len(screens) > 1 else ""
            warnings += [w + suffix for w in fit_warnings(template, image.size, args.devices, screen)]
    for warning in warnings:
        print(f"warning: {_label(template, warning)}", file=sys.stderr)
    print(f"wrote {args.output} ({image.width}x{image.height}, {len(warnings)} warnings)")
    problems = len(warnings)
    if args.stress:
        stem, ext = os.path.splitext(args.output)
        problems += _variant(template, stress_values(template), assets, f"{stem}-long{ext}", "long")
        problems += _variant(template, {}, assets, f"{stem}-empty{ext}", "empty")
        for key in role_keys(template):
            problems += _variant(template, dict(values, role=key), assets,
                                 f"{stem}-role-{key}{ext}", f"role {key}")
    return 3 if args.strict and problems else 0


# --- Template sets ---------------------------------------------------------


def _set_problems(problems) -> int:
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    return 1


def set_add(args: argparse.Namespace) -> int:
    try:
        source = _load_json(args.source)
        tset = add_canvas(source, args.canvas)
    except (OSError, ValueError) as err:
        return _set_problems(err.problems if isinstance(err, TemplateError) else [f"{args.source}: {err}"])
    try:
        with open(args.output, "w", encoding="utf-8") as handle:
            json.dump(tset, handle, indent=2)
            handle.write("\n")
    except OSError as err:
        return _cannot_write(args.output, err)
    added = tset["canvases"][-1]
    size = added["canvas"]
    print(f"added {added['label']} ({size['width']}x{size['height']}), laid out from "
          f"{tset['canvases'][0]['label']}: {', '.join(c['label'] for c in tset['canvases'])}")
    print(f"wrote {args.output}")
    return 0


def _load_set(path: str):
    """(set, its canvases expanded), or an exit code after printing why not."""
    try:
        tset = _load_json(path)
    except (OSError, ValueError) as err:
        return None, _set_problems([f"{path}: {err}"])
    if not (isinstance(tset, dict) and tset.get("kind") == KIND):
        return None, _set_problems([f"{path}: not a template set (make one with `wallrender set add`)"])
    try:
        return (tset, expand(tset)), 0
    except SetError as err:
        return None, _set_problems(err.problems)


SHEET_HEIGHT = 1200  # each canvas is drawn this tall on the side-by-side sheet
SHEET_GAP = 64
SHEET_LABEL = 96


def _sheet(renders: list) -> Image.Image:
    """The canvases side by side, each under its label, all the same height."""
    scaled = [(label, image.resize((round(image.width * SHEET_HEIGHT / image.height), SHEET_HEIGHT),
                                   Image.LANCZOS)) for label, image in renders]
    width = sum(image.width for _, image in scaled) + SHEET_GAP * (len(scaled) + 1)
    sheet = Image.new("RGB", (width, SHEET_HEIGHT + SHEET_LABEL + SHEET_GAP * 2), (229, 231, 235))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(io.BytesIO(_font_bytes()), 44)
    x = SHEET_GAP
    for label, image in scaled:
        draw.text((x, SHEET_GAP), label, font=font, fill=(17, 24, 39))
        sheet.paste(image, (x, SHEET_GAP + SHEET_LABEL))
        x += image.width + SHEET_GAP
    return sheet


def set_preview(args: argparse.Namespace) -> int:
    loaded, code = _load_set(args.set)
    if not loaded:
        return code
    tset, canvases = loaded
    try:
        values = _load_json(args.values)
    except (OSError, ValueError) as err:
        return _set_problems([f"{args.values}: {err}"])
    assets = folder_assets(args.assets or os.path.dirname(os.path.abspath(args.set)))
    stem, ext = os.path.splitext(args.output)
    renders, problems = [], 0
    for canvas in canvases:
        template, label = canvas["template"], canvas["label"]
        try:
            image, warnings = render_with_lint(template, values, assets)
        except TemplateError as err:
            return _set_problems([f"{label}: {_label(template, p)}" for p in err.problems])
        path = f"{stem}-{canvas['id']}{ext}"
        if not _save(image, path):
            return 1
        renders.append((label, image))
        for warning in warnings:
            print(f"[{label}] warning: {_label(template, warning)}", file=sys.stderr)
        problems += len(warnings)
        print(f"wrote {path} ({label}, {image.width}x{image.height}, {len(warnings)} warnings)")
    first = canvases[0]["label"]
    for canvas in canvases[1:]:
        own = own_positions(tset, canvas["id"])
        for i in range(len(canvas["template"].get("layers", []))):
            where = f"{canvas['label']} position" if i in own else f"linked to {first}"
            print(f"{_label(canvas['template'], f'layer {i}')}: {where}")
    if not _save(_sheet(renders), args.output):
        return 1
    print(f"wrote {args.output} (side by side: {', '.join(label for label, _ in renders)})")
    return 3 if args.strict and problems else 0


SET_README = """This is a set of Brander wallpaper templates made in EWOK: one design,
one template per screen shape. The words, colors and QR data are the same
in each; only the layout differs.

{files}

1. Copy every file here into Brander's assets folder on the JAWA server
   (the template's "Assets directory" setting).
2. Point the template set file Brander picks by model at the template for
   each device type above.

{set_file} is the set itself. Brander does not need it: keep it to
change the design (`wallrender set preview` and `wallrender set export`).
"""


def _asset_file(folder: str, asset_id: str):
    root = os.path.realpath(folder)
    for ext in ASSET_EXTENSIONS:
        path = os.path.realpath(os.path.join(root, f"{asset_id}.{ext}"))
        if path.startswith(root + os.sep) and os.path.isfile(path):
            return path
    return None


def set_export(args: argparse.Namespace) -> int:
    loaded, code = _load_set(args.set)
    if not loaded:
        return code
    tset, canvases = loaded
    folder = args.assets or os.path.dirname(os.path.abspath(args.set))
    ids = list(dict.fromkeys(i for canvas in canvases for i in asset_ids(canvas["template"])))
    files = {i: _asset_file(folder, i) for i in ids}
    missing = [i for i, path in files.items() if not path]
    if missing:
        return _set_problems([f"asset {i!r} is not in {folder}" for i in missing])
    slug = re.sub(r"[^a-z0-9]+", "-", str(tset.get("name") or "set").lower()).strip("-")[:64] or "set"
    names = {canvas["id"]: f"{slug}-{canvas['id']}.json" for canvas in canvases}
    listing = "\n".join(f"- {names[c['id']]}: {c['label']}" for c in canvases)
    try:
        _write_zip(args.output, slug, names, canvases, tset, files, listing)
    except OSError as err:
        return _cannot_write(args.output, err)
    for canvas in canvases:
        print(f"{names[canvas['id']]}: {canvas['label']} ({canvas['template']['canvas']['width']}x"
              f"{canvas['template']['canvas']['height']})")
    print(f"wrote {args.output} ({len(canvases)} templates, {len(files)} assets)")
    return 0


def _write_zip(output, slug, names, canvases, tset, files, listing) -> None:
    """The export, written beside the output and renamed into place."""
    handle, partial = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(output)), suffix=".part")
    os.close(handle)
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as bundle:
            for canvas in canvases:
                bundle.writestr(names[canvas["id"]], json.dumps(canvas["template"], indent=2) + "\n")
            bundle.writestr(f"{slug}.set.json", json.dumps(tset, indent=2) + "\n")
            for path in files.values():
                bundle.write(path, os.path.basename(path))
            bundle.writestr("README.txt", SET_README.format(files=listing, set_file=f"{slug}.set.json"))
        os.replace(partial, output)
    finally:
        if os.path.exists(partial):
            os.remove(partial)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wallrender", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("preview", help="render a template with sample values")
    p.add_argument("template", help="template JSON, or a .brander.json package (its assets inside)")
    p.add_argument("values", help="sample device values JSON")
    p.add_argument("-o", "--output", required=True, help="PNG to write")
    p.add_argument("--assets", help="folder of <id>.png/.jpg assets (default: the template's folder; "
                                    "for a package, its own assets, which this folder overrides)")
    p.add_argument("--stress", action="store_true",
                   help="also render OUT-long, OUT-empty and one OUT-role-<key> per role variant: "
                        "every variable long, then empty, then each role")
    p.add_argument("--devices", type=_device_ids, metavar="IDS",
                   help="also check crops and covered areas on these devices: comma-separated "
                        "ids from `wallrender devices`, or all")
    p.add_argument("--screen", choices=("lock", "home"),
                   help="screen for --devices (default: the template's screen, else lock)")
    p.add_argument("--strict", action="store_true",
                   help="exit 3 if there are warnings, device warnings included")
    p.set_defaults(run=preview)
    d = commands.add_parser("devices", help="list the device ids that --devices takes")
    d.set_defaults(run=devices)
    s = commands.add_parser("set", help="one design on several canvases (iPhone and iPad)")
    set_commands = s.add_subparsers(dest="set_command", required=True)
    sa = set_commands.add_parser("add", help="add a canvas, laid out from the first one")
    sa.add_argument("source", help="a template JSON, or a set made by `wallrender set add`")
    sa.add_argument("canvas", choices=list(CANVASES), help="the canvas to add")
    sa.add_argument("-o", "--output", required=True, help="set JSON to write")
    sa.set_defaults(run=set_add)
    sp = set_commands.add_parser("preview", help="render every canvas, and all of them side by side")
    sp.add_argument("set", help="set JSON")
    sp.add_argument("values", help="sample device values JSON")
    sp.add_argument("-o", "--output", required=True,
                    help="PNG of the canvases side by side; each canvas also goes to OUT-<id>.png")
    sp.add_argument("--assets", help="folder of <id>.png/.jpg assets (default: the set's folder)")
    sp.add_argument("--strict", action="store_true", help="exit 3 if any canvas has warnings")
    sp.set_defaults(run=set_preview)
    se = set_commands.add_parser("export", help="one .zip with a template per canvas, the set and its assets")
    se.add_argument("set", help="set JSON")
    se.add_argument("-o", "--output", required=True, help=".zip to write")
    se.add_argument("--assets", help="folder of <id>.png/.jpg assets (default: the set's folder)")
    se.set_defaults(run=set_export)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
