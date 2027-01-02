"""What a phone or camera writes into a photo beside the picture: where it was
taken, when, and with what.

strip() takes them out of a PNG or JPEG without decoding it, so every pixel
stays and the same file always gives the same bytes. It keeps what changes how
the picture is drawn: the way up, the colour profile, how the colours are
stored. holds_position() says whether a file has a place in it.

The file is untrusted. Both walk it once, by its own lengths, and never raise:
a broken file comes back for the caller's own check to refuse.
"""

import io
import itertools
import re
import struct
import zlib

from PIL import Image, ImageOps

from config import PHOTO_FORMATS
from wallrender.schema import MAX_PIXELS

ORIENTATION = 0x0112
GPS_IFD = 0x8825
LATITUDE, LONGITUDE = 2, 4

JPEG_START = b"\xff\xd8"
PNG_START = b"\x89PNG\r\n\x1a\n"
EXIF = b"Exif\0\0"
# The application segments (FFE0-FFEF) that change the picture: its density,
# its colour profile, and whether its colours are stored as RGB, YCC or CMYK.
JPEG_KEEP = {0xE0: b"JFIF\0", 0xE2: b"ICC_PROFILE\0", 0xEE: b"Adobe"}
JPEG_COMMENT = 0xFE
# Inside the coded picture FF00 is a plain FF and FFD0-FFD7 are restart marks.
NEXT_MARKER = re.compile(rb"\xff+[^\x00\xff\xd0-\xd7]")
# The chunks a reader may skip that change the picture. Those it may not skip
# (a capital first letter) always stay.
PNG_KEEP = {b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"cICP", b"mDCV", b"cLLI", b"sBIT", b"bKGD", b"pHYs",
            b"hIST", b"sPLT", b"acTL", b"fcTL", b"fdAT"}
PNG_TEXT = {b"tEXt", b"zTXt", b"iTXt"}
TEXT_MAX = 4 * 1024 * 1024  # of one text chunk, unpacked
EXIF_MAX = 64 * 1024  # of one block, as a JPEG segment allows
TRIES = 50  # blocks looked at in one piece; a real file has one or two
# As XMP names a place, and as a video clip after the picture does.
PLACE = re.compile(rb"GPSLatitude|GPSLongitude|GPSCoordinates|\xa9xyz")


def _way_up(value):
    """An EXIF block that holds the orientation and nothing else."""
    return b"II*\0" + struct.pack("<IHHHIHHI", 8, 1, ORIENTATION, 3, 1, value, 0, 0)


def _exif_segment(value):
    body = EXIF + _way_up(value)
    return b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body


def _exif_chunk(value):
    body = _way_up(value)
    return struct.pack(">I", len(body)) + b"eXIf" + body + struct.pack(">I", zlib.crc32(b"eXIf" + body))


# What strip() itself writes, which it must know again.
OWN_SEGMENTS = {_exif_segment(value) for value in range(2, 9)}
OWN_CHUNKS = {_exif_chunk(value) for value in range(2, 9)}


def _jpeg(data):
    """(kept pieces, dropped pieces, where the way up goes among the kept)."""
    kept, dropped, spot, at, size = [data[:2]], [], 1, 2, len(data)
    while at < size:
        if data[at] != 0xFF:  # stray bytes between segments, which readers skip
            end = data.find(b"\xff", at)
            end = size if end < 0 else end
            dropped.append(data[at:end])
            at = end
            continue
        mark = at
        while mark < size and data[mark] == 0xFF:
            mark += 1
        kind = data[mark] if mark < size else None
        if kind == 0xD9:  # the end; what follows is not this picture
            kept.append(data[at:mark + 1])
            if mark + 1 < size:
                dropped.append(data[mark + 1:])
            break
        if kind is None or kind in (0x00, 0x01) or 0xD0 <= kind <= 0xD8:
            kept.append(data[at:mark + 1])
            at = mark + 1
            continue
        length = int.from_bytes(data[mark + 1:mark + 3], "big")
        end = min(mark + 1 + max(length, 2), size)
        if kind == 0xDA:  # the coded picture follows its header
            found = NEXT_MARKER.search(data, end)
            end = found.start() if found else size
        piece, body = data[at:end], data[mark + 3:end]
        if kind == JPEG_COMMENT or 0xE0 <= kind <= 0xEF:
            wanted = JPEG_KEEP.get(kind)
            stays = (wanted is not None and body.startswith(wanted)) or piece in OWN_SEGMENTS
        else:
            stays = True
        (kept if stays else dropped).append(piece)
        if stays and kind == 0xE0 and len(kept) == 2:
            spot = 2  # JFIF comes first
        at = end
    return kept, dropped, spot


def _png(data):
    kept, dropped, spot, at, size = [data[:8]], [], None, 8, len(data)
    while at < size:
        kind = data[at + 4:at + 8]
        end = min(at + 12 + int.from_bytes(data[at:at + 4], "big"), size)
        piece = data[at:end]
        if kind == b"IDAT" and spot is None:
            spot = len(kept)
        must_stay = len(kind) < 4 or not kind[0] & 0x20
        (kept if must_stay or kind in PNG_KEEP or piece in OWN_CHUNKS else dropped).append(piece)
        at = end
        if kind == b"IEND":
            if at < size:
                dropped.append(data[at:])
            break
    return kept, dropped, len(kept) if spot is None else spot


def _split(data):
    if data.startswith(JPEG_START):
        return _jpeg(data)
    if data.startswith(PNG_START):
        return _png(data)
    return [data], [], 0


def details(data):
    """The pieces strip() takes out of a PNG or JPEG."""
    return _split(data)[1]


def _orientation(data):
    """The way up as Pillow, and so wallrender, reads it: from the EXIF, else the XMP."""
    try:
        with Image.open(io.BytesIO(data), formats=PHOTO_FORMATS) as img:
            if img.width * img.height > MAX_PIXELS:  # refused later; a PNG would be unpacked here
                return None
            return img.getexif().get(ORIENTATION)
    except Exception:  # Pillow raises several types for broken EXIF
        return None


def strip(data):
    """A PNG's or JPEG's bytes without its details; data itself when it has none."""
    kept, dropped, spot = _split(data)
    if not dropped:
        return data
    value = _orientation(data)
    if value in range(2, 9):
        own = _exif_segment(value) if data.startswith(JPEG_START) else _exif_chunk(value)
        if own not in kept:
            kept.insert(spot, own)
    return b"".join(kept)


def _exif_has_place(block):
    try:
        tags = Image.Exif()
        tags.load(block)
        place = tags.get_ifd(GPS_IFD)
        return LATITUDE in place and LONGITUDE in place
    except Exception:  # broken EXIF: Pillow raises several types
        return False


def _unpacked(body):
    """A zTXt's or iTXt's words, wherever they start in the chunk."""
    at = body.find(b"\x78")
    while 0 <= at < 400:
        try:
            return zlib.decompressobj().decompress(body[at:], TEXT_MAX)
        except zlib.error:
            at = body.find(b"\x78", at + 1)
    return b""


def _text_has_place(body):
    for words in (body, _unpacked(body)):
        if PLACE.search(words):
            return True
        # ImageMagick keeps a photo's EXIF in a PNG as lines of hex.
        packed = re.sub(rb"\s", b"", words)
        for start in itertools.islice(re.finditer(rb"457869660000|49492a00|4d4d002a", packed, re.I), TRIES):
            digits = re.match(rb"(?:[0-9a-f]{2})+", packed[start.start():start.start() + 2 * EXIF_MAX], re.I)
            if _exif_has_place(bytes.fromhex(digits[0].decode("ascii"))):
                return True
    return False


def holds_position(data):
    """Whether a PNG or JPEG says where it was taken, in anything strip() takes out."""
    png = data.startswith(PNG_START)
    for piece in _split(data)[1]:
        kind = piece[4:8] if png else b""
        if kind in PNG_TEXT:
            if _text_has_place(piece[8:-4]):
                return True
            continue
        if kind == b"eXIf" and _exif_has_place(piece[8:-4]):
            return True
        if PLACE.search(piece):
            return True
        # A second picture after the first has its own.
        for start in itertools.islice(re.finditer(EXIF, piece), TRIES):
            if _exif_has_place(piece[start.start():start.start() + EXIF_MAX]):
                return True
    return False


def looks_same(before, after):
    """Whether two files draw the same picture, the right way up and to the pixel."""
    def drawn(data):
        with Image.open(io.BytesIO(data), formats=PHOTO_FORMATS) as img:
            up = ImageOps.exif_transpose(img)
        return up.mode, up.size, up.tobytes()

    try:
        return drawn(before) == drawn(after)
    except Exception:  # not readable: nobody can say it is the same
        return False
