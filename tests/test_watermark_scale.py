"""The watermark is sized as a share of the image, so one setting looks the
same on a phone canvas and on a 6K display."""

import pytest
from PIL import Image

from utils.image_processing import (WATERMARK_PERCENT_DEFAULT, add_watermark,
                                    watermark_font_size)

TEXT = "© Example School 2026"
SIZES = [(1290, 2796), (6016, 3384), (4032, 3024)]


def drawn_box(size, **settings):
    img = Image.new("RGBA", size, (0, 0, 0, 255))
    config = {"type": "text", "text": TEXT, "position": "bottom-right",
              "color": "#FFFFFF", "opacity": 100, **settings}
    out = add_watermark(img, config).convert("L")
    return out.point(lambda p: 255 if p > 60 else 0).getbbox()


@pytest.mark.parametrize("percent", [3, 6])
def test_the_same_setting_covers_the_same_share_of_each_image(percent):
    shares = []
    for size in SIZES:
        left, top, right, bottom = drawn_box(size, size_percent=percent)
        shares.append((right - left) / size[0])
    assert max(shares) - min(shares) <= 0.02, shares


def test_the_margin_is_a_share_of_the_image_too():
    gaps = []
    for width, height in SIZES:
        left, top, right, bottom = drawn_box((width, height), size_percent=4)
        gaps.append((width - right) / min(width, height))
    assert max(gaps) - min(gaps) <= 0.01, gaps
    assert all(gap > 0 for gap in gaps)


def test_a_bigger_setting_draws_a_bigger_watermark():
    small = drawn_box((1290, 2796), size_percent=3)
    big = drawn_box((1290, 2796), size_percent=6)
    assert big[2] - big[0] > 1.6 * (small[2] - small[0])


def test_the_watermark_stays_inside_the_image_at_the_largest_setting():
    left, top, right, bottom = drawn_box((1290, 2796), size_percent=15)
    assert left >= 0 and right <= 1290


@pytest.mark.parametrize("bad", ["big", None, -5, float("nan"), True])
def test_a_bad_size_falls_back_to_the_default(bad):
    assert drawn_box((1290, 2796), size_percent=bad) == drawn_box(
        (1290, 2796), size_percent=WATERMARK_PERCENT_DEFAULT)


def test_the_size_field_says_it_is_a_share_of_the_width(client):
    html = client.get("/").get_data(as_text=True)
    assert 'id="watermarkSize"' in html
    assert "% of width" in html


@pytest.mark.parametrize("size, pixels", [
    (100000, 250), (1e308, 250), (float("inf"), 250), (24, 24), (0, 1), (float("-inf"), 1),
])
def test_a_bare_pixel_size_is_held_to_the_percent_range(size, pixels):
    """EWOK-200: a hand-made request can't ask for any size it likes."""
    assert watermark_font_size(Image.new("L", (1000, 500)), {"size": size}) == pixels


def test_the_api_draws_a_huge_bare_size_clamped(client):
    from tests.test_photo_limits import process, upload

    reply = process(client, upload(client), watermark={"type": "text", "text": "Hi",
                                                       "size": 100000})
    assert reply.status_code == 200
