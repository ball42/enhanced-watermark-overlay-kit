"""Draw a validated template. Pure: no network, no Flask, no Jamf.

The same function runs in EWOK's preview and in JAWA Brander, so what is
designed is what the device receives. Templates and values are untrusted
(this runs on the JAWA server), so every step is bounded in CPU and memory,
and any failure surfaces as TemplateError."""

from __future__ import annotations

import hashlib
import io
import logging
import math
import threading
import warnings
from collections import OrderedDict
from importlib import resources
from typing import Any, Callable, Union

import qrcode
import qrcode.exceptions
from PIL import Image, ImageChops, ImageCms, ImageDraw, ImageFont, ImageOps, ImageStat, UnidentifiedImageError

from .roles import choose, resolve
from .schema import MAX_PIXELS, MAX_QR, MAX_SIDE, MAX_TEXT, TemplateError, validate
from .variables import substitute

logger = logging.getLogger("wallrender")

AssetData = Union[bytes, Image.Image]
AssetResolver = Callable[[str], AssetData]

MIN_FONT_PX = 6
MAX_ASPECT = 50  # assets thinner than 1:50 would force enormous resizes
ASSET_FORMATS = ["PNG", "JPEG"]  # never EPS/PS (Ghostscript) or other exotic decoders


def _font_bytes() -> bytes:
    return (resources.files("wallrender") / "fonts" / "NotoSans.ttf").read_bytes()


_FONT_BYTES = _font_bytes()  # read-only and shared; FreeTypeFont objects are per render


# schema.WEIGHTS -> the bundled font's named instances.
_VARIATIONS = {"regular": "Regular", "medium": "Medium", "semibold": "SemiBold", "bold": "Bold"}


class AssetCache:
    """Decoded assets and resized image layers kept across renders, for a
    caller that renders one template many times (a preview after each edit,
    a check of 200 devices). Entries are keyed by a digest of the bytes the
    resolver returns, so a replaced asset is decoded again, never served
    stale. Bounded by the bytes its images hold, least recently used out
    first. Thread-safe; the images it holds are never modified.

    Optional: render() without a cache decodes and resizes on every call."""

    def __init__(self, max_bytes: int = 256 * 1024 * 1024):
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._items: OrderedDict[tuple, tuple[Any, int]] = OrderedDict()
        self._bytes = 0

    def get(self, key: tuple) -> Any:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            self._items.move_to_end(key)
            return item[0]

    def put(self, key: tuple, value: Any, nbytes: int) -> None:
        if nbytes > self.max_bytes:
            return
        with self._lock:
            old = self._items.pop(key, None)
            if old is not None:
                self._bytes -= old[1]
            self._items[key] = (value, nbytes)
            self._bytes += nbytes
            while self._bytes > self.max_bytes:
                _, (_, size) = self._items.popitem(last=False)
                self._bytes -= size

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0


def _nbytes(img: Image.Image) -> int:
    return img.width * img.height * len(img.getbands())


class _Session:
    """Per-render caches: fonts (FreeTypeFont is not documented as thread-safe)
    and decoded assets (so a logo used in several layers is decoded once),
    backed by an AssetCache when the caller passes one."""

    def __init__(self, assets: AssetResolver, cache: AssetCache | None = None):
        self._resolve = assets
        self._cache = cache
        self._fonts: dict[tuple[int, str], ImageFont.FreeTypeFont] = {}
        self._assets: dict[str, tuple[Any, Image.Image, bool]] = {}
        self._fitted: dict[tuple, Image.Image] = {}

    def font(self, px: int, weight: str = "regular") -> ImageFont.FreeTypeFont:
        if (px, weight) not in self._fonts:
            # BASIC layout keeps output identical across hosts (no Raqm);
            # the variable font is pinned to a named instance (Regular by default).
            f = ImageFont.truetype(io.BytesIO(_FONT_BYTES), px, layout_engine=ImageFont.Layout.BASIC)
            try:
                f.set_variation_by_name(_VARIATIONS[weight])
            except (OSError, ValueError):
                pass
            self._fonts[(px, weight)] = f
        return self._fonts[(px, weight)]

    def _load(self, asset_id: str) -> tuple[Any, Image.Image, bool]:
        """(cache key or None, RGBA image, whether every pixel is opaque)."""
        if asset_id not in self._assets:
            try:
                data = self._resolve(asset_id)
            except KeyError as e:
                raise TemplateError([f"asset {asset_id!r} not found"]) from e
            key = None
            if self._cache is not None and isinstance(data, (bytes, bytearray)):
                key = ("asset", asset_id, hashlib.blake2b(data, digest_size=16).digest())
            hit = key and self._cache.get(key)
            if hit:
                img, opaque = hit
            else:
                img, opaque = _open(asset_id, data)
                if key:
                    self._cache.put(key, (img, opaque), _nbytes(img))
            self._assets[asset_id] = (key, img, opaque)
        return self._assets[asset_id]

    def asset(self, asset_id: str) -> Image.Image:
        return self._load(asset_id)[1]

    def opaque(self, asset_id: str) -> bool:
        return self._load(asset_id)[2]

    def fitted(self, asset_id: str, size: tuple[int, int]) -> Image.Image:
        """The asset resized to size with LANCZOS, once per asset and size."""
        key, src, _ = self._load(asset_id)
        local = (asset_id, size)
        if local not in self._fitted:
            img = self._cache.get((*key, size)) if key else None
            if img is None:
                img = src.resize(size, Image.Resampling.LANCZOS)
                if key:
                    self._cache.put((*key, size), img, _nbytes(img))
            self._fitted[local] = img
        return self._fitted[local]


def _check_size(asset_id: str, width: int, height: int) -> None:
    if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
        raise TemplateError([f"asset {asset_id!r} is too large ({width}x{height}; "
                             f"at most {MAX_SIDE} per side and {MAX_PIXELS} pixels)"])
    if max(width, height) > MAX_ASPECT * min(width, height):
        raise TemplateError([f"asset {asset_id!r} has an extreme aspect ratio ({width}x{height})"])


MAX_PROFILE = 4 * 1024 * 1024  # bytes; a screen's profile is a few KB, a press's 1 to 3 MB
SAME_AS_SRGB = 2  # levels of 255: sRGB profiles of different makers are 1 apart, the nearest other 9


def _eight_bit(img: Image.Image) -> Image.Image:
    """A 16-bit grey as 8-bit, by its high byte as Pillow reads 16-bit colour;
    convert() alone would clip every level above 255 to white. A level that a
    PNG marks see-through becomes an alpha channel, compared in 16 bits."""
    if not img.mode.startswith("I"):  # "I" is what Pillow before 11 calls one
        return img
    clear = img.info.get("transparency")
    if img.mode != "I;16":
        img = img.convert("I").convert("I;16")
    low, high = Image.frombytes("LA", img.size, img.tobytes()).split()  # low byte first
    if not isinstance(clear, int):
        return high
    match = ImageChops.multiply(low.point([255 * (v == clear & 255) for v in range(256)]),
                                high.point([255 * (v == clear >> 8) for v in range(256)]))
    return Image.merge("LA", (high, ImageChops.invert(match)))


def _is_srgb(transform: ImageCms.ImageCmsTransform, mode: str) -> bool:
    """Whether a transform to sRGB leaves a spread of colours as they are."""
    if mode == "L":
        sample = Image.frombytes("L", (256, 1), bytes(range(256)))
    else:
        steps = range(0, 256, 17)
        sample = Image.frombytes("RGB", (256, 16), bytes(v for r in steps for g in steps for b in steps
                                                         for v in (r, g, b)))
    change = ImageChops.difference(ImageCms.applyTransform(sample, transform), sample.convert("RGB"))
    return max(high for _, high in change.getextrema()) <= SAME_AS_SRGB


def _is_grey(rgba: Image.Image) -> bool:
    """By its colours, not its mode: Pillow opens a 16-bit grey with alpha as RGBA."""
    red, green, blue, _ = rgba.split()
    return not any(ImageChops.difference(red, other).getextrema()[1] for other in (green, blue))


def _from_profile(img: Image.Image, rgba: Image.Image, profile: Any) -> Image.Image | None:
    """img's colours in sRGB, or None when they are to be read as they are: the
    profile is sRGB, is broken, or is for another kind of picture."""
    if not isinstance(profile, bytes) or len(profile) > MAX_PROFILE:
        return None
    try:
        source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        space = source.profile.xcolor_space.strip()
        if space == "RGB" and img.mode != "CMYK":
            pixels = rgba.convert("RGB")
        elif space == "GRAY" and _is_grey(rgba):
            pixels = rgba.getchannel("R")
        elif space == "CMYK" and img.mode == "CMYK":
            pixels = img
        else:
            return None
        transform = ImageCms.buildTransform(source, ImageCms.createProfile("sRGB"), pixels.mode, "RGB")
        if pixels.mode != "CMYK" and _is_srgb(transform, pixels.mode):
            return None
        return ImageCms.applyTransform(pixels, transform)
    except (ImageCms.PyCMSError, OSError, ValueError, TypeError) as e:
        logger.info("wallrender: colour profile not used: %s", e)
        return None
    except ImportError:  # a Pillow built without LittleCMS
        logger.warning("wallrender: this Pillow cannot read colour profiles; colours may differ")
        return None


def to_srgb(img: Image.Image) -> Image.Image:
    """An opened asset as the RGBA pixels that are drawn: sRGB, 8 bits, no
    profile attached. A picture with no profile, or an sRGB one, keeps its numbers."""
    profile = img.info.get("icc_profile")
    img = _eight_bit(img)
    rgba = img.convert("RGBA")
    if profile:
        colours = _from_profile(img, rgba, profile)
        if colours is not None:
            colours.putalpha(rgba.getchannel("A"))
            rgba = colours
    rgba.info.pop("icc_profile", None)
    return rgba


def _open(asset_id: str, data: AssetData) -> tuple[Image.Image, bool]:
    """The asset as RGBA in sRGB, and whether every pixel of it is opaque."""
    # _check_size is the real bound; Pillow's global bomb check is only a
    # backstop, and its warning or error must not escape as a raw exception.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        if isinstance(data, Image.Image):
            img = data
        else:
            try:
                img = Image.open(io.BytesIO(data), formats=ASSET_FORMATS)
            except Image.DecompressionBombError as e:
                raise TemplateError([f"asset {asset_id!r} is too large"]) from e
            except (UnidentifiedImageError, OSError, TypeError) as e:
                raise TemplateError([f"asset {asset_id!r} must be a PNG or JPEG image"]) from e
        _check_size(asset_id, *img.size)  # before load(): nothing is decoded yet
        try:
            img.load()
        except Image.DecompressionBombError as e:
            raise TemplateError([f"asset {asset_id!r} is too large"]) from e
    img = ImageOps.exif_transpose(img)
    opaque = not img.has_transparency_data
    img = to_srgb(img)
    if not opaque:
        opaque = img.getchannel("A").getextrema()[0] == 255  # an alpha channel that is all 255
    return img, opaque


def _rgba(hex_color: str | None, default: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    if not hex_color:
        return default
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    a = int(h[6:8], 16) if len(h) == 8 else 255
    return (r, g, b, a)


def _box_px(box: dict[str, float], size: tuple[int, int]) -> tuple[int, int, int, int]:
    w, h = size
    return (round(box["x"] * w), round(box["y"] * h), max(1, round(box["w"] * w)), max(1, round(box["h"] * h)))


def _canvas(template: dict[str, Any], session: _Session) -> tuple[Image.Image, bool]:
    """The background, and whether it is opaque everywhere (then every layer,
    alpha-composited over it, leaves it opaque, and flattening is a no-op)."""
    background = template["background"]
    canvas = template.get("canvas")
    if "asset" in background:
        bg = session.asset(background["asset"])
        if canvas:
            # fit() crops in source space before resizing, so no intermediate
            # is ever larger than the canvas.
            bg = ImageOps.fit(bg, (canvas["width"], canvas["height"]), Image.Resampling.LANCZOS)
        return bg.copy(), session.opaque(background["asset"])
    color = _rgba(background["color"], (0, 0, 0, 255))
    return Image.new("RGBA", (canvas["width"], canvas["height"]), color), color[3] == 255


def _fit_font(session: _Session, text: str, px: int, bw: int, bh: int, floor: int = MIN_FONT_PX,
              align: str = "left", weight: str = "regular"):
    """Largest size in [floor, px] whose text fits the box: one measurement plus
    a few checks, never a pixel-by-pixel walk down from a huge size."""
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    for _ in range(4):
        f = session.font(px, weight)
        left, top, right, bottom = probe.textbbox((0, 0), text, font=f, align=align)
        width, height = right - left, bottom - top
        if (width <= bw and height <= bh) or px <= floor:
            return f, (left, top, width, height)
        scale = min(bw / max(width, 1), bh / max(height, 1))
        px = max(floor, min(px - 1, math.floor(px * scale)))
    f = session.font(px, weight)
    left, top, right, bottom = probe.textbbox((0, 0), text, font=f, align=align)
    return f, (left, top, right - left, bottom - top)


ELLIPSIS = "\u2026"


class _TextFit:
    """How one text layer came out, for lint: never affects the pixels."""

    def __init__(self, index: int, requested: int, used: int, clipped: bool,
                 behind: tuple[int, int, int], color: tuple[int, int, int, int],
                 shortened: bool = False, cells: list[tuple[int, int, int]] | None = None):
        self.index, self.requested, self.used, self.clipped = index, requested, used, clipped
        self.behind, self.color, self.shortened = behind, color, shortened
        # The colours behind the text that the contrast check holds it to
        # (see behind_cells); just the mean when none were sampled.
        self.cells = cells or [behind]


class _QrFit:
    """How one QR code came out, for lint: never affects the pixels."""

    def __init__(self, index: int, side: int, modules: int,
                 dark: tuple[int, int, int, int], light: tuple[int, int, int, int],
                 cells: list[tuple[int, int, int]]):
        self.index, self.side, self.modules = index, side, modules
        # The layer's own (possibly translucent) colours, and the colours
        # behind the box that the scan check holds them to (see behind_cells).
        self.dark, self.light, self.cells = dark, light, cells


def _ellipsize(text: str, font, bw: int) -> str:
    """Longest prefix of text, plus an ellipsis, whose width fits bw (binary
    search: about log2(500) measurements, never one per character)."""
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))

    def fits(n: int) -> bool:
        left, _, right, _ = probe.textbbox((0, 0), text[:n].rstrip() + ELLIPSIS, font=font)
        return right - left <= bw

    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fits(mid):
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ELLIPSIS


MAX_ELLIPSIS_LINES = 50


def _ellipsize_block(text: str, font, bw: int, bh: int, align: str) -> str:
    """Fit a (possibly multi-line) text in the box: shorten each line that is
    too wide, then drop lines from the end until the block is short enough,
    marking the last kept line with an ellipsis. Bounded: at most
    MAX_ELLIPSIS_LINES lines, each shortened by binary search."""
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    lines = text.split("\n")[:MAX_ELLIPSIS_LINES]

    def width(line: str) -> int:
        left, _, right, _ = probe.textbbox((0, 0), line, font=font)
        return right - left

    lines = [line if width(line) <= bw else _ellipsize(line, font, bw) for line in lines]

    def height(block: list[str]) -> int:
        _, top, _, bottom = probe.textbbox((0, 0), "\n".join(block), font=font, align=align)
        return bottom - top

    if height(lines) > bh:
        while len(lines) > 1 and height(lines) > bh:
            lines.pop()
        last = lines[-1]
        if not last.endswith(ELLIPSIS):
            last = last.rstrip() + ELLIPSIS
            lines[-1] = last if width(last) <= bw else _ellipsize(last[:-1], font, bw)
    return "\n".join(lines)


def _floor_px(layer: dict[str, Any], px: int, height: int) -> int:
    if "min_size" in layer:
        return max(MIN_FONT_PX, min(px, round(layer["min_size"] * height)))
    # Ellipsis without a floor keeps the set size; shrink goes as small as it must.
    return px if layer.get("overflow") == "ellipsis" else MIN_FONT_PX


def _layer_text(layer: dict[str, Any], key: str, values: dict[str, Any], missing: list[str],
                hidden: list[tuple[int, list[str]]] | None, index: int, limit) -> str | None:
    """The substituted text, or None if the layer hides itself because a
    variable in it is empty (hide_if_empty)."""
    empty: list[str] = []
    text = substitute(layer[key], values, empty, limit=limit)
    missing.extend(empty)
    if empty and layer.get("hide_if_empty"):
        if hidden is not None:
            hidden.append((index, empty))
        return None
    return text


def _draw_text(img: Image.Image, session: _Session, layer: dict[str, Any],
               values: dict[str, Any], missing: list[str],
               fits: list[_TextFit] | None = None, index: int = 0,
               hidden: list[tuple[int, list[str]]] | None = None) -> None:
    text = _layer_text(layer, "text", values, missing, hidden, index, MAX_TEXT)
    if text is None or not text.strip():
        return
    bx, by, bw, bh = _box_px(layer["box"], img.size)
    px = max(MIN_FONT_PX, round(layer["size"] * img.height))
    align = layer.get("align", "center")
    f, (left, top, width, height) = _fit_font(session, text, px, bw, bh,
                                              _floor_px(layer, px, img.height), align,
                                              layer.get("weight", "regular"))
    shortened = False
    if layer.get("overflow") == "ellipsis" and (width > bw or height > bh):
        text, shortened = _ellipsize_block(text, f, bw, bh, align), True
        left, top, right, bottom = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox(
            (0, 0), text, font=f, align=align)
        width, height = right - left, bottom - top
    color = _rgba(layer.get("color"), (255, 255, 255, 255))
    if fits is not None:
        # A 16x16 box-filtered sample of what is behind the text, at a
        # fraction of the cost of converting the whole box.
        sample = img.crop((bx, by, bx + bw, by + bh)).resize((16, 16), Image.Resampling.BOX).convert("RGB")
        behind = ImageStat.Stat(sample).mean
        fits.append(_TextFit(index, px, round(f.size), width > bw or height > bh,
                             tuple(round(c) for c in behind), color, shortened,
                             behind_cells(sample)))
    x = 0 if align == "left" else bw - width if align == "right" else (bw - width) // 2
    y = (bh - height) // 2
    # Draw into a box-sized layer: bounded memory, and nothing spills outside the box.
    box_layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    # align applies line by line inside a multi-line block (Pillow's
    # default is left); x above places the block itself.
    ImageDraw.Draw(box_layer).text((x - left, y - top), text, font=f, fill=color, align=align)
    img.alpha_composite(box_layer, (bx, by))


def _draw_qr(img: Image.Image, layer: dict[str, Any], values: dict[str, Any], missing: list[str],
             index: int = 0, hidden: list[tuple[int, list[str]]] | None = None,
             qrs: list[_QrFit] | None = None) -> None:
    data = _layer_text(layer, "data", values, missing, hidden, index, None)
    if not data:
        return
    if len(data) > MAX_QR:
        # Never truncate: a shortened QR code would silently point somewhere else.
        raise TemplateError([f"qr data is {len(data)} characters after substitution; the limit is {MAX_QR}"])
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=1, border=2)
    qr.add_data(data.encode("utf-8", "replace"))
    try:
        qr.make(fit=True)
    except (qrcode.exceptions.DataOverflowError, ValueError) as e:
        raise TemplateError([f"qr data is too long to encode ({len(data)} characters)"]) from e
    dark = _rgba(layer.get("color"), (0, 0, 0, 255))
    light = _rgba(layer.get("background"), (255, 255, 255, 255))
    matrix = qr.get_matrix()  # includes the quiet-zone border, which scanners need
    modules = len(matrix)
    bx, by, bw, bh = _box_px(layer["box"], img.size)
    side = min(bw, bh) // modules * modules  # whole pixels per module keeps edges crisp
    if qrs is not None:
        # A 16x16 sample of what is behind the box: the scan check is held
        # to its worst part, not its mean (see qr_worst_contrast).
        sample = img.crop((bx, by, bx + max(1, bw), by + max(1, bh))).resize((16, 16), Image.Resampling.BOX)
        qrs.append(_QrFit(index, side, modules, dark, light, behind_cells(sample.convert("RGB"))))
    if side <= 0:
        return
    code = Image.new("RGBA", (modules, modules), light)
    code.putdata([dark if cell else light for row in matrix for cell in row])
    code = code.resize((side, side), Image.Resampling.NEAREST)
    img.alpha_composite(code, (bx + (bw - side) // 2, by + (bh - side) // 2))


def _draw_image(img: Image.Image, session: _Session, layer: dict[str, Any]) -> None:
    src = session.asset(layer["asset"])
    bx, by, bw, bh = _box_px(layer["box"], img.size)
    scale = min(bw / src.width, bh / src.height)
    size = (max(1, round(src.width * scale)), max(1, round(src.height * scale)))
    fitted = session.fitted(layer["asset"], size)
    img.alpha_composite(fitted, (bx + (bw - fitted.width) // 2, by + (bh - fitted.height) // 2))


def _draw_panel(img: Image.Image, layer: dict[str, Any]) -> None:
    """A filled, optionally rounded and translucent rectangle: a backdrop that
    keeps text readable over a busy background."""
    bx, by, bw, bh = _box_px(layer["box"], img.size)
    r, g, b, a = _rgba(layer.get("color"), (0, 0, 0, 255))
    a = round(a * layer.get("opacity", 1))
    if a == 0:
        return
    shape = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    radius = round(min(bw, bh) * layer.get("radius", 0))
    ImageDraw.Draw(shape).rounded_rectangle((0, 0, bw - 1, bh - 1), radius=radius, fill=(r, g, b, a))
    img.alpha_composite(shape, (bx, by))


def _flatten(img: Image.Image, opaque: bool = False) -> Image.Image:
    """Transparent areas render black: a defined result for the delivered PNG.
    An opaque canvas has none, and compositing it over black changes no pixel."""
    if opaque:
        return img.convert("RGB")
    base = Image.new("RGBA", img.size, (0, 0, 0, 255))
    base.alpha_composite(img)
    return base.convert("RGB")


def render_with_report(template: dict[str, Any], values: dict[str, Any], assets: AssetResolver,
                       cache: AssetCache | None = None) -> tuple[Image.Image, list[str]]:
    """Render and also return the variable paths that had no printable value.

    Raises only TemplateError, whatever the template, values or assets contain."""
    img, missing, _, _, _ = _render(template, values, assets, cache=cache)
    return img, missing


def _render(template: dict[str, Any], values: dict[str, Any], assets: AssetResolver,
            fits: list[_TextFit] | None = None, hidden: list[tuple[int, list[str]]] | None = None,
            qrs: list[_QrFit] | None = None, cache: AssetCache | None = None):
    problems = validate(template)
    if problems:
        raise TemplateError(problems)
    template, values = resolve(template, values)
    session = _Session(assets, cache)
    missing: list[str] = []
    try:
        img, opaque = _canvas(template, session)
        for index, layer in enumerate(template.get("layers", [])):
            kind = layer["type"]
            if kind == "text":
                _draw_text(img, session, layer, values, missing, fits, index, hidden)
            elif kind == "qr":
                _draw_qr(img, layer, values, missing, index, hidden, qrs)
            elif kind == "panel":
                _draw_panel(img, layer)
            else:
                _draw_image(img, session, layer)
        return _flatten(img, opaque), missing, fits or [], hidden or [], qrs or []
    except TemplateError:
        raise
    except (ValueError, TypeError, OverflowError, UnicodeError, OSError, MemoryError, RecursionError) as e:
        # Logged with its traceback so a genuine bug is not disguised as bad input.
        logger.exception("wallrender: render failed")
        raise TemplateError([f"render failed: {type(e).__name__}: {e}"]) from e


def render(template: dict[str, Any], values: dict[str, Any], assets: AssetResolver,
           cache: AssetCache | None = None) -> Image.Image:
    """Render a template with device values into an RGB image ready to deliver.
    Pass an AssetCache to reuse decoded and resized assets across calls."""
    return render_with_report(template, values, assets, cache)[0]


def _missing_glyphs(session: _Session, text: str, notdef: bytes) -> list[str]:
    def pixels(ch: str) -> bytes:
        img = Image.new("L", (96, 96), 0)
        ImageDraw.Draw(img).text((16, 16), ch, font=session.font(48), fill=255)
        return img.tobytes()

    return sorted({ch for ch in set(text) if not ch.isspace() and pixels(ch) == notdef})


SHRINK_WARNING = 0.5  # warn when text had to drop below half its set size
# Of canvas height: text that shrinks below this cannot be read on the device
# (34 px on a 2796 px iPhone canvas, about 11 pt at 3x).
READABLE_MIN = 0.012
QR_MIN_MODULE_PX = 3  # smaller modules are hard for a phone camera to resolve
QR_MIN_CONTRAST = 3.0
LARGE_TEXT = 0.03  # of canvas height: WCAG's large-text threshold applies


def _luminance(rgb: tuple[int, int, int]) -> float:
    def channel(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    """WCAG 2 contrast ratio, 1 to 21."""
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _over(fg: tuple[int, int, int, int], bg: tuple[int, int, int]) -> tuple[int, int, int]:
    alpha = fg[3] / 255
    return tuple(round(f * alpha + b * (1 - alpha)) for f, b in zip(fg[:3], bg))


# Of a text box's 256 sample cells, the share at each end of the brightness
# range that the contrast check ignores: a star or a logo corner should not
# fail the layer, but a bright half of the photo should.
CONTRAST_IGNORE = 0.05


def behind_cells(sample: Image.Image) -> list[tuple[int, int, int]]:
    """The distinct colours of a small RGB sample of what is behind a text
    box, darkest to lightest, without the darkest and lightest CONTRAST_IGNORE
    of the cells. Contrast is judged against the worst of these, so white text
    over a photo that is half sky and half trees is held to the sky, not to
    the mid grey the two average to."""
    data = sample.tobytes()
    cells = sorted((tuple(data[i:i + 3]) for i in range(0, len(data), 3)), key=_luminance)
    trim = int(len(cells) * CONTRAST_IGNORE)
    kept = cells[trim:len(cells) - trim] or cells
    return list(dict.fromkeys(kept))


def worst_contrast(color: tuple[int, int, int, int], cells: list[tuple[int, int, int]]) -> float:
    """The lowest WCAG ratio of a (possibly translucent) colour drawn over
    any of the cells behind it."""
    return min(contrast_ratio(_over(color, cell), cell) for cell in cells)


def qr_worst_contrast(dark: tuple[int, int, int, int], light: tuple[int, int, int, int],
                      cells: list[tuple[int, int, int]]) -> float:
    """The lowest ratio a scanner sees between a QR code's modules over any
    of the cells behind it: light over the cell, dark over that light."""
    ratios = []
    for cell in cells:
        seen_light = _over(light, cell)
        ratios.append(contrast_ratio(_over(dark, seen_light), seen_light))
    return min(ratios)


def _fit_warnings(fits: list[_TextFit], height: int) -> list[str]:
    warnings = []
    for fit in fits:
        where = f"layer {fit.index}"
        if fit.clipped:
            warnings.append(f"{where}: text does not fit its box even at {fit.used}px; it is cut off")
        elif fit.used < fit.requested and fit.used < READABLE_MIN * height:
            warnings.append(f"{where}: text shrank to {fit.used}px, too small to read on the device; "
                            "set a smallest size or shorten the text")
        elif fit.shortened:
            warnings.append(f"{where}: text shortened with \u2026 to fit its box")
        elif fit.used < fit.requested * SHRINK_WARNING:
            warnings.append(f"{where}: text shrank from {fit.requested}px to {fit.used}px to fit its box")
        ratio = worst_contrast(fit.color, fit.cells)
        needed = 3.0 if fit.used >= LARGE_TEXT * height else 4.5
        if ratio < needed:
            warnings.append(f"{where}: low contrast {ratio:.1f}:1 against what is behind it "
                            f"(WCAG asks for {needed:g}:1)")
    return warnings


def _qr_warnings(qrs: list[_QrFit]) -> list[str]:
    warnings = []
    for qr in qrs:
        where = f"layer {qr.index}"
        if qr.side <= 0:
            warnings.append(f"{where}: the QR box is too small to draw the code")
            continue
        module = qr.side // qr.modules
        if module < QR_MIN_MODULE_PX:
            warnings.append(f"{where}: QR modules are only {module} px; phones may not scan it")
        ratio = qr_worst_contrast(qr.dark, qr.light, qr.cells)
        if ratio < QR_MIN_CONTRAST:
            warnings.append(f"{where}: QR colors have low contrast {ratio:.1f}:1; "
                            f"phones need at least {QR_MIN_CONTRAST:g}:1 to scan it")
    return warnings


def render_with_lint(template: dict[str, Any], values: dict[str, Any], assets: AssetResolver,
                     cache: AssetCache | None = None) -> tuple[Image.Image, list[str]]:
    """The rendered image and lint's warnings from one render, for callers
    that want both (raises TemplateError like render)."""
    img, missing, fits, hidden, qrs = _render(template, values, assets, fits=[], hidden=[], qrs=[],
                                              cache=cache)
    return img, _lint_warnings(template, values, assets, img, missing, fits, hidden, qrs)


def lint(template: dict[str, Any], values: dict[str, Any], assets: AssetResolver) -> list[str]:
    """Warnings a designer should see: invalid template, missing values, missing
    glyphs, text that shrank or is cut off, low text contrast (WCAG), and QR
    codes that are missing or hard to scan."""
    problems = validate(template)
    if problems:
        return problems
    try:
        img, missing, fits, hidden, qrs = _render(template, values, assets, fits=[], hidden=[], qrs=[])
    except TemplateError as e:
        return e.problems
    return _lint_warnings(template, values, assets, img, missing, fits, hidden, qrs)


def _lint_warnings(template, values, assets, img, missing, fits, hidden, qrs) -> list[str]:
    warnings: list[str] = []
    if "roles" in template:
        variant, _ = choose(template, values)
        raw = values.get("role")
        if variant == "default":
            warnings.append(f"role {str(raw)!r} has no variant of its own; it uses the default")
        elif variant == "empty":
            warnings.append("no role value; the empty variant is used")
    hidden_paths = {path for _, paths in hidden for path in paths}
    for index, paths in hidden:
        names = ", ".join(f"{{{{{p}}}}}" for p in dict.fromkeys(paths))
        warnings.append(f"layer {index}: hidden because {names} has no value")
    for path in sorted(set(missing) - hidden_paths):
        warnings.append(f"no value for {{{{{path}}}}}; it renders empty")
    warnings.extend(_fit_warnings(fits, img.height))
    warnings.extend(_qr_warnings(qrs))
    session = _Session(assets)
    notdef_img = Image.new("L", (96, 96), 0)
    ImageDraw.Draw(notdef_img).text((16, 16), "\U0010FFFD", font=session.font(48), fill=255)
    notdef = notdef_img.tobytes()  # the fallback box: a code point no font covers
    _, resolved = resolve(template, values)  # role.* text comes from the variant
    for i, layer in enumerate(template.get("layers", [])):
        if layer["type"] == "text":
            for ch in _missing_glyphs(session, substitute(layer["text"], resolved), notdef):
                warnings.append(f"layer {i}: the font has no glyph for {ch!r} ({ch}); it will show as a box")
    return warnings
