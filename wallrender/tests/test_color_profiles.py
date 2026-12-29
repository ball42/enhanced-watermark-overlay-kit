"""Every asset is drawn as sRGB: one with another colour profile is converted
when it is opened, a 16-bit grey keeps its level, and nothing else changes."""

import io
import random
import struct
import sys
import zlib
from unittest import mock

import pytest
from PIL import Image, ImageOps

from icc_profiles import DISPLAY_P3, PLAIN_SRGB, cmyk, grey
from wallrender import AssetCache, render

engine = sys.modules["wallrender.render"]  # wallrender.render is the function
BOX = {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.3}


def encode(img, fmt="PNG", **save):
    buffer = io.BytesIO()
    img.save(buffer, fmt, **save)
    return buffer.getvalue()


def background(data, cache=None, layers=()):
    template = {"schema_version": 1, "canvas": {"width": 40, "height": 40}, "background": {"asset": "photo"},
                "layers": list(layers)}
    return render(template, {}, lambda _id: data, cache=cache)


def near(got, wanted, by=2):
    return all(abs(a - b) <= by for a, b in zip(got, wanted))


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_a_display_p3_background_is_drawn_as_srgb_and_carries_no_profile(fmt):
    photo = encode(Image.new("RGB", (40, 40), (200, 80, 60)), fmt, icc_profile=DISPLAY_P3)
    img = background(photo)
    assert "icc_profile" not in img.info
    assert near(img.getpixel((20, 20)), (216, 69, 50))
    assert Image.open(io.BytesIO(encode(img))).info.get("icc_profile") is None


def test_a_display_p3_logo_is_drawn_as_srgb_and_keeps_its_alpha():
    logo = Image.new("RGBA", (40, 40), (200, 80, 60, 255))
    logo.paste((200, 80, 60, 0), (0, 0, 20, 40))
    data = encode(logo, icc_profile=DISPLAY_P3)
    template = {"schema_version": 1, "canvas": {"width": 40, "height": 40}, "background": {"color": "#0000FF"},
                "layers": [{"type": "image", "asset": "logo", "box": {"x": 0, "y": 0, "w": 1, "h": 1}}]}
    img = render(template, {}, lambda _id: data)
    assert img.getpixel((5, 20)) == (0, 0, 255)
    assert near(img.getpixel((35, 20)), (216, 69, 50))


def test_a_palette_picture_with_a_profile_is_converted_too():
    photo = Image.new("RGB", (40, 40), (200, 80, 60)).quantize(4)
    assert near(background(encode(photo, icc_profile=DISPLAY_P3)).getpixel((20, 20)), (216, 69, 50))


def test_a_grey_picture_with_a_grey_profile_is_converted():
    photo = encode(Image.new("L", (40, 40), 128), icc_profile=grey(1.0))  # linear light: far lighter in sRGB
    assert near(background(photo).getpixel((20, 20)), (188, 188, 188))


def test_a_cmyk_photo_is_drawn_through_its_profile():
    photo = encode(Image.new("CMYK", (40, 40), (255, 0, 0, 0)), "JPEG", icc_profile=cmyk(), quality=95)
    red, green, blue = background(photo).getpixel((20, 20))
    assert red < 60 and 110 < green < 170 and 180 < blue < 240  # the profile's cyan, not (0, 255, 255)


def test_the_converted_picture_is_kept_in_the_cache():
    photo = encode(Image.new("RGB", (40, 40), (200, 80, 60)), icc_profile=DISPLAY_P3)
    cache = AssetCache()
    first = background(photo, cache)
    with mock.patch.object(engine, "_open", side_effect=AssertionError("opened again")):
        assert background(photo, cache).tobytes() == first.tobytes()


def test_the_callers_own_picture_is_left_alone():
    photo = Image.new("RGBA", (40, 40), (200, 80, 60, 255))
    photo.info["icc_profile"] = DISPLAY_P3
    assert near(background(photo).getpixel((20, 20)), (216, 69, 50))
    assert photo.info["icc_profile"] == DISPLAY_P3 and photo.getpixel((0, 0)) == (200, 80, 60, 255)


@pytest.mark.parametrize("profile", [b"not a profile", DISPLAY_P3[:200], cmyk(), grey(1.0)],
                         ids=["junk", "cut short", "cmyk", "grey"])
def test_a_profile_that_is_broken_or_for_another_kind_of_picture_is_ignored(profile):
    img = background(encode(Image.new("RGB", (40, 40), (200, 80, 60)), icc_profile=profile))
    assert img.getpixel((20, 20)) == (200, 80, 60)
    assert "icc_profile" not in img.info


# --- 16-bit greys --------------------------------------------------------------


@pytest.mark.parametrize("level,drawn", [(0, 0), (255, 0), (4000, 15), (32768, 128), (65535, 255)])
def test_a_16_bit_grey_is_drawn_at_its_level(level, drawn):
    data = encode(Image.new("I;16", (40, 40), level))
    assert background(data).getpixel((20, 20)) == (drawn,) * 3


def test_a_16_bit_greys_see_through_level_is_only_that_level():
    levels = [32769] * 20 + [32768] * 20  # the same 8-bit grey, one step apart
    img = Image.frombytes("I;16", (40, 40), struct.pack("<40H", *levels) * 40)
    template = {"schema_version": 1, "canvas": {"width": 40, "height": 40}, "background": {"color": "#0000FF"},
                "layers": [{"type": "image", "asset": "logo", "box": {"x": 0, "y": 0, "w": 1, "h": 1}}]}
    out = render(template, {}, lambda _id: encode(img, transparency=32768))
    assert out.getpixel((5, 20)) == (128, 128, 128)
    assert out.getpixel((35, 20)) == (0, 0, 255)


@pytest.mark.parametrize("mode", ["I", "I;16B"])
def test_the_other_names_pillow_has_for_a_16_bit_grey_are_drawn_the_same(mode):
    assert background(Image.new("I;16", (40, 40), 4000).convert("I").convert(mode)).getpixel((20, 20)) == (15,) * 3


def test_a_16_bit_grey_with_a_profile_gets_both():
    data = encode(Image.new("I;16", (40, 40), 32768), icc_profile=grey(1.0))
    assert near(background(data).getpixel((20, 20)), (188, 188, 188))


def test_a_16_bit_grey_with_alpha_and_a_profile_is_converted():
    def chunk(name, body):
        return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))

    row = b"\0" + struct.pack(">HH", 32768, 65535) * 40  # Pillow writes no such PNG, but reads one as RGBA
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 40, 16, 4, 0, 0, 0))
            + chunk(b"iCCP", b"grey\0\0" + zlib.compress(grey(1.0))) + chunk(b"IDAT", zlib.compress(row * 40))
            + chunk(b"IEND", b""))
    assert near(background(data).getpixel((20, 20)), (188, 188, 188))


# --- everything else is as it was -------------------------------------------------


def _open_before(asset_id, data):
    """How wallrender 0.15.3 turned an asset into pixels."""
    img = ImageOps.exif_transpose(data if isinstance(data, Image.Image) else Image.open(io.BytesIO(data)))
    opaque = not img.has_transparency_data
    img = img.convert("RGBA")
    return img, opaque or img.getchannel("A").getextrema()[0] == 255


def grain(mode, size=(60, 90)):
    rng = random.Random(7)
    return Image.frombytes(mode, size, bytes(rng.randrange(256) for _ in range(size[0] * size[1] * len(mode))))


UNCHANGED = {
    "rgb png": lambda: encode(grain("RGB")),
    "rgb jpeg": lambda: encode(grain("RGB"), "JPEG"),
    "rgba png": lambda: encode(grain("RGBA")),
    "grey png": lambda: encode(grain("L")),
    "grey png with a see-through level": lambda: encode(grain("L"), transparency=40),
    "grey and alpha png": lambda: encode(grain("LA")),
    "1-bit png": lambda: encode(grain("L").convert("1")),
    "palette png": lambda: encode(grain("RGB").quantize(16)),
    "palette png with alpha": lambda: encode(grain("RGBA").quantize(16)),
    "cmyk jpeg": lambda: encode(grain("CMYK"), "JPEG"),
    "rgb png that says it is sRGB": lambda: encode(grain("RGB"), icc_profile=PLAIN_SRGB),
    "rgb jpeg that says it is sRGB": lambda: encode(grain("RGB"), "JPEG", icc_profile=PLAIN_SRGB),
}


@pytest.mark.parametrize("name", UNCHANGED)
def test_text_shapes_and_other_pictures_are_the_same_pixels_as_before(name):
    data = UNCHANGED[name]()
    template = {
        "schema_version": 1, "canvas": {"width": 300, "height": 600}, "background": {"asset": "photo"},
        "layers": [
            {"type": "panel", "box": BOX, "color": "#E4002B", "opacity": 0.6, "radius": 0.2},
            {"type": "text", "text": "Front Desk {{serial_number}}", "box": BOX, "size": 0.05, "color": "#FFFFFF",
             "weight": "bold"},
            {"type": "qr", "data": "id:{{serial_number}}", "box": {"x": 0.3, "y": 0.5, "w": 0.4, "h": 0.2}},
            {"type": "image", "asset": "logo", "box": {"x": 0.2, "y": 0.75, "w": 0.6, "h": 0.2}},
        ],
    }
    now = render(template, {"serial_number": "TEST0001"}, lambda _id: data)
    with mock.patch.object(engine, "_open", _open_before):
        before = render(template, {"serial_number": "TEST0001"}, lambda _id: data)
    assert now.tobytes() == before.tobytes()
