"""Background art: a picture of the library cropped to a canvas, then blurred,
tinted and darkened, so what is printed over it can be read.

draw() is the one place the picture is made: the designer's live preview and
the file Save keeps both come from it. Every setting is a share (of the crop's
free room, of the canvas), never pixels, so a picture can be worked on again
for another canvas. No Flask, and no files but the bytes encode() returns.
"""

import io
import json
import math
import re

from PIL import Image, ImageFilter

from utils import photo_details
from utils.image_processing import hex_to_rgb

# Where the crop sits in the room it has (0 is left or top, 1 right or bottom)
# and how far it is zoomed in; the rest are percent.
RANGES = {"x": (0, 1), "y": (0, 1), "zoom": (1, 4), "darken": (0, 90), "blur": (0, 100)}
TINT = re.compile(r"#[0-9a-fA-F]{6}")
MAX_BLUR = 0.04  # of the canvas's longer side: the radius at 100%
FINE_BLUR = 4  # px: a larger radius is drawn on a smaller copy, where it looks the same and takes a tenth of the time
QUALITY = 92
NOTE = b"EWOK background "  # starts the JPEG comment that holds a copy's settings


def _number(value, low, high):
    # Compared before any float(): an int of any length may come in.
    return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high


def problem(settings):
    """A sentence saying what is wrong with settings someone sent, or None."""
    if not isinstance(settings, dict) or set(settings) != {*RANGES, "tint"}:
        return "The background settings must be x, y, zoom, darken, blur and tint."
    for name, (low, high) in RANGES.items():
        if not _number(settings[name], low, high):
            return f"The background's {name} must be a number from {low} to {high}."
    tint = settings["tint"]
    if not isinstance(tint, dict) or set(tint) != {"color", "strength"} \
            or not isinstance(tint["color"], str) or not TINT.fullmatch(tint["color"]) \
            or not _number(tint["strength"], 0, 100):
        return "The background's tint must be a color like #0B2545 and a strength from 0 to 100."
    return None


def crop_box(source, canvas, settings):
    """(left, top, right, bottom) of the part of a picture of size `source`
    that fills a canvas: its shape, as large as fits, then zoomed in."""
    (width, height), (w, h) = source, canvas
    across = min(width, height * w / h) / settings["zoom"]
    down = across * h / w
    left, top = (width - across) * settings["x"], (height - down) * settings["y"]
    return left, top, min(width, left + across), min(height, top + down)


def opaque(image):
    """RGB pixels; see-through parts over black, as on a screen with nothing behind."""
    if image.mode != "RGBA":
        return image.convert("RGB")
    under = Image.new("RGB", image.size)
    under.paste(image, mask=image.getchannel("A"))
    return under


def soften(source, size, settings):
    """The crop at the canvas size, blurred: what takes the time."""
    radius = settings["blur"] / 100 * MAX_BLUR * max(size)
    shrink = max(1, radius / FINE_BLUR)
    small = tuple(max(1, math.ceil(side / shrink)) for side in size)
    picture = source.resize(small, Image.Resampling.LANCZOS, box=crop_box(source.size, size, settings))
    if radius:
        picture = picture.filter(ImageFilter.GaussianBlur(radius / shrink))
    return picture if small == tuple(size) else picture.resize(size, Image.Resampling.BICUBIC)


def shade(picture, settings):
    """Tinted, then darkened."""
    strength, left = settings["tint"]["strength"] / 100, 1 - settings["darken"] / 100
    if not strength and left == 1:
        return picture
    table = [round((level * (1 - strength) + part * strength) * left)
             for part in hex_to_rgb(settings["tint"]["color"]) for level in range(256)]
    return picture.point(table)


def draw(source, size, settings):
    """The background for a canvas of this size, from an opaque RGB picture."""
    return shade(soften(source, size, settings), settings)


def with_note(jpeg, note):
    """A made background with what it was made from and how written in it, as a
    JPEG comment, for a copy that leaves the library: photo_details.strip()
    takes it out again and gives back the same file."""
    words = NOTE + json.dumps(note).encode()
    at = 2  # after the start, and after JFIF's own segment, which comes first
    if jpeg[2:4] == b"\xff\xe0":
        at = 4 + int.from_bytes(jpeg[4:6], "big")
    return jpeg[:at] + b"\xff\xfe" + (len(words) + 2).to_bytes(2, "big") + words + jpeg[at:]


def note_in(data):
    """What with_note() wrote in a file, not checked yet, or None."""
    for piece in photo_details.details(data):
        if piece.startswith(b"\xff\xfe") and piece[4:].startswith(NOTE):
            try:
                return json.loads(piece[4 + len(NOTE):])
            except (ValueError, RecursionError):
                return None
    return None


def encode(picture):
    """The JPEG kept in the library. Full colour resolution, as the preview shows it."""
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=QUALITY, subsampling=0)
    return buffer.getvalue()
