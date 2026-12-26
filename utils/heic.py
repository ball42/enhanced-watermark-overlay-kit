"""iPhone photos (HEIC), converted on the way in.

Pillow has no HEIC decoder, and wallrender reads PNG and JPEG only, so macOS's
own `sips` turns the photo into one of those before EWOK keeps it. Elsewhere
there is no sips, and the refusal says so in words.

The photo is untrusted. sips runs without a shell, on a file name EWOK chose,
in a temp folder that goes afterwards, with a time limit; the photo's size in
pixels is asked first, so a small file that unpacks to a huge picture is never
unpacked. What comes back is drawn the right way up and saved again without
its details: where it was taken, when and with which phone stay behind.
"""

import io
import logging
import os
import re
import subprocess
import tempfile

from PIL import Image, ImageOps

from config import PHOTO_FORMATS

logger = logging.getLogger(__name__)

SIPS = "/usr/bin/sips"
# iPhone photos are in Display P3. EWOK, like wallrender, reads every picture
# as sRGB, so the colours are converted or the reds and greens would go dull.
SRGB = "/System/Library/ColorSync/Profiles/sRGB Profile.icc"
TIMEOUT = 20  # seconds for each run of sips; a 24 MP photo takes under one
MAX_PIXELS = 40_000_000  # as the photo editor and wallrender allow
JPEG_QUALITY = 92
EXTENSIONS = ("heic", "heif")

# The brands of HEVC pictures in an ISO media file's first box. mif1 and msf1
# only say "a picture": an AVIF has them too.
HEVC_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"hevm", b"hevs"}
PICTURE_BRANDS = {b"mif1", b"msf1"}

NEEDS_MAC = ("This is an iPhone photo (HEIC), and EWOK can open those only on a Mac. "
             "Save it as a JPEG first, then use that.")
UNREADABLE = "That iPhone photo (HEIC) could not be read."
TOO_SLOW = "That iPhone photo (HEIC) took too long to open. Save it as a JPEG first, then use that."
TOO_LARGE = "That image is too large (40 megapixels at most)."


class HeicError(ValueError):
    """Why a HEIC photo was refused, as a sentence for the page."""


def is_heic(data):
    """Whether these bytes (the start of a file will do) are a HEIC picture,
    whatever its name says."""
    if len(data) < 16 or data[4:8] != b"ftyp":
        return False
    end = min(int.from_bytes(data[:4], "big"), len(data))
    major = data[8:12]
    others = {data[at:at + 4] for at in range(16, end - 3, 4)}
    return major in HEVC_BRANDS or (major in PICTURE_BRANDS and bool(others & HEVC_BRANDS))


def _whole(data):
    """Whether the picture's own boxes are all there. sips draws a file that
    was cut short as a black or half picture and calls that a success. Some
    phones add data of their own at the end, which is no box: that is fine."""
    at, described = 0, False
    while at + 8 <= len(data):
        size, kind, head = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8], 8
        if kind not in (b"ftyp", b"meta", b"mdat", b"moov", b"free", b"skip", b"uuid"):
            break
        described = described or kind == b"meta"
        if size == 0:  # the last box, to the end of the file
            break
        if size == 1:
            size, head = int.from_bytes(data[at + 8:at + 16], "big"), 16
        if size < head or at + size > len(data):
            return False
        at += size
    return described


def _sips(folder, *args):
    try:
        done = subprocess.run([SIPS, *args], cwd=folder, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=TIMEOUT, env={"PATH": "/usr/bin:/bin", "TMPDIR": folder})
    except subprocess.TimeoutExpired:
        logger.warning("sips was stopped after %s s", TIMEOUT)
        raise HeicError(TOO_SLOW) from None
    except OSError:
        raise HeicError(UNREADABLE) from None
    if done.returncode:
        logger.warning("sips could not read a photo (exit %s)", done.returncode)
        raise HeicError(UNREADABLE)
    return done.stdout.decode("utf-8", "replace")


def convert(data):
    """(bytes, "jpg" or "png"): the photo the right way up, in sRGB and with
    no details in it. A PNG only when part of it is see-through."""
    if not os.access(SIPS, os.X_OK):
        raise HeicError(NEEDS_MAC)
    if not _whole(data):
        raise HeicError(UNREADABLE)
    with tempfile.TemporaryDirectory(prefix="ewok-heic-") as folder:
        photo = os.path.join(folder, "photo.heic")
        with open(photo, "wb") as handle:
            handle.write(data)
        about = _sips(folder, "-g", "pixelWidth", "-g", "pixelHeight", "-g", "hasAlpha", photo)
        sides = re.findall(r"^\s*pixel(?:Width|Height): (\d+)\s*$", about, re.M)
        if len(sides) != 2:
            raise HeicError(UNREADABLE)
        if int(sides[0]) * int(sides[1]) > MAX_PIXELS:
            raise HeicError(TOO_LARGE)
        see_through = re.search(r"^\s*hasAlpha: yes\s*$", about, re.M) is not None
        out = os.path.join(folder, "photo.png" if see_through else "photo.jpg")
        how = ["png"] if see_through else ["jpeg", "-s", "formatOptions", "100"]
        _sips(folder, "-s", "format", *how, "--matchTo", SRGB, photo, "--out", out)
        try:
            with Image.open(out, formats=PHOTO_FORMATS) as img:
                if img.width * img.height > MAX_PIXELS:
                    raise HeicError(TOO_LARGE)
                # sips leaves the pixels as stored and the way up in the details.
                upright = ImageOps.exif_transpose(img).convert("RGBA" if see_through else "RGB")
        except (OSError, SyntaxError, Image.DecompressionBombError):
            raise HeicError(UNREADABLE) from None
    upright.info = {}  # Pillow would write some of it back (a comment, a profile)
    buffer = io.BytesIO()
    if see_through:
        upright.save(buffer, "PNG")
        return buffer.getvalue(), "png"
    upright.save(buffer, "JPEG", quality=JPEG_QUALITY)
    return buffer.getvalue(), "jpg"
