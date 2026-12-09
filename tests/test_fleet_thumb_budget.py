"""The device check's thumbnail step: a budget, and it still looks the same."""

import statistics
import time

from PIL import Image, ImageChops, ImageStat

from views.template_api import THUMB_WIDTH, _thumb
from wallrender.render import _render

TEMPLATE = {
    "schema_version": 1, "canvas": {"width": 1290, "height": 2796}, "background": {"color": "#0B2545"},
    "layers": [
        {"type": "text", "text": "{{device_name}}", "box": {"x": 0.1, "y": 0.4, "w": 0.8, "h": 0.1},
         "size": 0.04, "color": "#FFFFFF"},
        {"type": "qr", "data": "jamf-device:{{jss_id}}", "box": {"x": 0.3, "y": 0.6, "w": 0.4, "h": 0.2}},
    ],
}


def full_render():
    return _render(TEMPLATE, {"device_name": "Front Desk iPhone", "jss_id": 42}, lambda _id: None)[0]


# The budget: 4 ms per device, where Pillow's thumbnail() took 11.6 ms.
# A fixed number of milliseconds trips when the suite shares the machine,
# since even CPU time stretches under contention (caches, clock speed). So
# the step is timed against thumbnail() itself, interleaved, in thread CPU
# time: load slows both alike and the ratio holds. _thumb runs at about 0.28.
BUDGET_RATIO = 0.4


def cpu_ms(step):
    start = time.thread_time()
    step()
    return (time.thread_time() - start) * 1000


def test_the_thumbnail_step_takes_at_most_4_ms_per_device():
    image = full_render()
    ours, pillows = [], []
    for _ in range(21):
        ours.append(cpu_ms(lambda: _thumb(image)))
        copy = image.copy()
        pillows.append(cpu_ms(lambda: copy.thumbnail((THUMB_WIDTH, THUMB_WIDTH * 8))))
    ratio = statistics.median(ours) / statistics.median(pillows)
    assert ratio <= BUDGET_RATIO, (
        f"_thumb {statistics.median(ours):.1f} ms is {ratio:.2f} of thumbnail()'s "
        f"{statistics.median(pillows):.1f} ms (budget {BUDGET_RATIO})")


def test_the_thumbnail_is_about_240_px_and_looks_like_the_old_one():
    image = full_render()
    thumb = _thumb(image)
    assert 200 <= thumb.width <= THUMB_WIDTH
    assert abs(thumb.height / thumb.width - image.height / image.width) < 0.01
    old = image.copy()
    old.thumbnail((THUMB_WIDTH, THUMB_WIDTH * 8))
    # At the size the sheet shows it (160 px tall), the two match.
    shown = (round(160 * image.width / image.height), 160)
    a, b = (t.convert("RGB").resize(shown, Image.LANCZOS) for t in (thumb, old))
    assert max(ImageStat.Stat(ImageChops.difference(a, b)).mean) < 3


def test_a_small_canvas_is_not_shrunk_past_its_width():
    small = Image.new("RGB", (200, 400))
    assert _thumb(small).size == (200, 400)
