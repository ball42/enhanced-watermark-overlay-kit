"""The proof sheet as a PDF: every device's wallpaper by building, on Letter pages.

The page sends the words and the small pictures it already shows
(proofModel() in static/js/template.js); this only sets them on paper. Each
page is one picture, drawn and written before the next, so 300 devices never
hold more than a page in memory. No Flask here.
"""

import io
import math
from importlib import resources

from PIL import Image, ImageDraw, ImageFont

DPI = 200
PAGE = (1700, 2200)  # Letter at DPI
MARGIN = 100
ACROSS = 6  # upright wallpapers in a row; the page's print style uses the same
ACROSS_WIDE = 4
GAP = 30
TALLEST = 440  # a wallpaper taller than this is drawn narrower, so three rows fit a page
FOOT = 50

# roster's tokens, as style.css names them: gray 900 and 600, primary 500, amber 800.
INK = "#1c1917"
MUTED = "#57534e"
FIT = "#0f6498"
WARN = "#92400e"
LINE = "#d6d3d1"
ENDOR = "#2f4a33"


class Type:
    """Noto Sans, the font the wallpapers are drawn in, by size and weight."""

    def __init__(self):
        self._data = (resources.files("wallrender") / "fonts" / "NotoSans.ttf").read_bytes()
        self._fonts = {}

    def __call__(self, px, weight="Regular"):
        if (px, weight) not in self._fonts:
            font = ImageFont.truetype(io.BytesIO(self._data), px, layout_engine=ImageFont.Layout.BASIC)
            font.set_variation_by_name(weight)
            self._fonts[(px, weight)] = font
        return self._fonts[(px, weight)]


def unprintable(texts):
    """Those of these texts with a character Noto Sans has no picture for,
    each once: on paper it is a box (Japanese, Chinese, Hebrew, emoji)."""
    font, known = Type()(48), {}

    def drawn(ch):
        image = Image.new("L", (96, 96))
        ImageDraw.Draw(image).text((16, 16), ch, font=font, fill=255)
        return image.tobytes()

    box = drawn("\U0010fffd")  # no font has this one

    def prints(ch):
        if ch not in known:
            known[ch] = ch.isspace() or drawn(ch) != box
        return known[ch]

    return [text for text in dict.fromkeys(texts) if not all(map(prints, text))]


def names(sheet):
    """Every text on the sheet that someone typed: EWOK's own words all print."""
    found = [sheet["title"]]
    for group in sheet["groups"]:
        found.append(group["name"])
        for device in group["devices"]:
            found += [device["name"], device.get("on") or ""]
    return found


def _cut(text, font, width):
    """text, ending in … when it is too wide."""
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + "…") > width:
        text = text[:-1].rstrip()
    return text + "…"


def wrap(text, font, width, most):
    """text in at most `most` lines, none wider than width. A word that is too
    wide for a line is split; what does not fit ends in …."""
    lines, line = [], ""
    words = text.split()
    while words:
        word = words.pop(0)
        tried = f"{line} {word}".strip()
        if font.getlength(tried) <= width:
            line = tried
        elif line:
            lines.append(line)
            line = ""
            words.insert(0, word)
        else:
            n = len(word) - 1
            while n > 1 and font.getlength(word[:n]) > width:
                n -= 1
            lines.append(word[:n])
            words.insert(0, word[n:])
        if len(lines) == most:
            rest = " ".join(filter(None, [lines.pop(), line, *words]))
            return [*lines, _cut(rest, font, width)]
    return lines + [line] if line else lines


def _mark(draw, x, y, size, ok):
    """A tick, or a warning triangle with its !; drawn, since the font has neither."""
    pen = max(2, round(size / 8))
    if ok:
        draw.line([(x, y + size * .55), (x + size * .36, y + size * .9), (x + size, y + size * .15)],
                  fill=FIT, width=pen + 1, joint="curve")
        return
    draw.polygon([(x + size / 2, y), (x + size, y + size * .92), (x, y + size * .92)], outline=WARN, width=pen)
    draw.line([(x + size / 2, y + size * .36), (x + size / 2, y + size * .6)], fill=WARN, width=pen)
    draw.line([(x + size / 2, y + size * .7), (x + size / 2, y + size * .78)], fill=WARN, width=pen)


def _marked(draw, x, y, font, ok, text, fill):
    """A mark and its words on one line that starts at (x, y)."""
    size = round(font.size * .8)
    _mark(draw, x, y + round(font.size * .32), size, ok)
    draw.text((x + size + round(font.size * .35), y), text, font=font, fill=fill)


def _heading(type_, group, again, rule):
    """A building's name and how its devices did."""
    name, small = type_(38, "Bold"), type_(24)

    def put(page, draw, y):
        if rule:
            draw.line([(MARGIN, y + 8), (PAGE[0] - MARGIN, y + 8)], fill=LINE, width=2)
        count = f"{group['count']} · "
        words = group["summary"] + (" · continued" if again else "")
        room = PAGE[0] - 2 * MARGIN - small.getlength(count + words) - 80
        title = _cut(" ".join(group["name"].split()), name, room)
        draw.text((MARGIN, y + 22), title, font=name, fill=INK)
        x = MARGIN + name.getlength(title) + 24
        draw.text((x, y + 37), count, font=small, fill=MUTED)
        _marked(draw, x + small.getlength(count), y + 37, small, group["ok"], words, MUTED)
    return 92, put


def _row(type_, devices, across):
    """One row of wallpapers with their captions."""
    bold, small = type_(22, "SemiBold"), type_(21)
    width = (PAGE[0] - 2 * MARGIN - (across - 1) * GAP) // across
    tiles = []
    for device in devices:
        w, h = device["image"].size
        scale = min(width / w, TALLEST / h)
        state = wrap(device["state"], small, width - 24, 2)
        tiles.append((device, (max(1, round(w * scale)), max(1, round(h * scale))),
                      wrap(device["name"], bold, width, 4), state,
                      wrap(device.get("on") or "", small, width, 1)))
    tallest = max(size[1] for _, size, *_ in tiles)
    lines = max(len(name) + len(state) + len(on) for _, _, name, state, on in tiles)

    def put(page, draw, y):
        for i, (device, size, name, state, on) in enumerate(tiles):
            x = MARGIN + i * (width + GAP)
            picture = device["image"].convert("RGB").resize(size, Image.LANCZOS)
            radius = round(min(size) * .08)
            mask = Image.new("L", (size[0] * 2, size[1] * 2))
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] * 2 - 1, size[1] * 2 - 1), radius * 2, fill=255)
            page.paste(picture, (x, y), mask.resize(size, Image.BOX))
            # An edge, so a white wallpaper still has a shape on white paper.
            draw.rounded_rectangle((x, y, x + size[0] - 1, y + size[1] - 1), radius, outline=LINE, width=1)
            at = y + size[1] + 10
            for line in name:
                draw.text((x, at), line, font=bold, fill=INK)
                at += 28
            for n, line in enumerate(state):
                if n == 0:
                    _marked(draw, x, at, small, device["ok"], line, MUTED if device["ok"] else WARN)
                else:
                    draw.text((x + 24, at), line, font=small, fill=WARN)
                at += 28
            for line in on:
                draw.text((x, at), line, font=small, fill=MUTED)
    return tallest + 10 + lines * 28 + 26, put


def _cover(type_, sheet):
    big, mid, small = type_(72, "Bold"), type_(34, "SemiBold"), type_(24)
    full = PAGE[0] - 2 * MARGIN
    title = wrap(sheet["title"], big, full, 2)
    notes = [(n == 0, line) for note in sheet["notes"] for n, line in enumerate(wrap(note, small, full - 40, 3))]

    def put(page, draw, y):
        draw.text((MARGIN, y), "Proof sheet", font=small, fill=MUTED)
        y += 34
        for line in title:
            draw.text((MARGIN, y), line, font=big, fill=INK)
            y += 88
        y += 12
        count = f"{sheet['count']} · "
        draw.text((MARGIN, y), count, font=mid, fill=INK)
        _marked(draw, MARGIN + mid.getlength(count), y, mid, sheet["ok"], sheet["summary"], INK)
        facts = sheet["facts"]
        draw.text((PAGE[0] - MARGIN - small.getlength(facts), y + 12), facts, font=small, fill=MUTED)
        y += 58
        for first, line in notes:
            if first:
                _marked(draw, MARGIN, y, small, False, line, WARN)
            else:
                draw.text((MARGIN + 28, y), line, font=small, fill=WARN)
            y += 34
        draw.line([(MARGIN, y + 12), (PAGE[0] - MARGIN, y + 12)], fill=ENDOR, width=6)
    return 34 + 88 * len(title) + 12 + 58 + 34 * len(notes) + 36, put


def _pages(type_, sheet):
    """What goes on each page, as [(y, put)]. A heading never ends a page, and
    a building that runs on is named again."""
    first = next(d["image"] for g in sheet["groups"] for d in g["devices"])
    across = ACROSS_WIDE if first.width > first.height else ACROSS
    bottom = PAGE[1] - MARGIN - FOOT
    height, put = _cover(type_, sheet)
    page, y = [(MARGIN, put)], MARGIN + height
    for group in sheet["groups"]:
        for at in range(0, len(group["devices"]), across):
            tall, put = _row(type_, group["devices"][at:at + across], across)
            rule = group is not sheet["groups"][0]
            head, put_head = _heading(type_, group, at > 0, rule)
            full = y + tall + (0 if at else head) > bottom
            if full:
                yield page
                page, y = [], MARGIN
            if full or at == 0:
                page.append((y, put_head))
                y += head
            page.append((y, put))
            y += tall
    yield page


def make(sheet):
    """(the PDF's bytes, its number of pages). Each device holds its picture,
    an open Pillow image, in "image"; one cut short raises OSError here."""
    type_ = Type()
    pages = list(_pages(type_, sheet))
    small = type_(21)
    out = io.BytesIO()
    for n, parts in enumerate(pages, 1):
        page = Image.new("RGB", PAGE, "white")
        draw = ImageDraw.Draw(page)
        for y, put in parts:
            put(page, draw, y)
        said = f"Page {n} of {len(pages)}"
        y = PAGE[1] - MARGIN - 20
        draw.text((PAGE[0] - MARGIN - small.getlength(said), y), said, font=small, fill=MUTED)
        draw.text((MARGIN, y), _cut(" ".join(sheet["title"].split()), small, math.floor(PAGE[0] * .6)),
                  font=small, fill=MUTED)
        more = {"append": True} if n > 1 else {"title": f"{sheet['title']}: proof sheet"}
        page.save(out, "PDF", resolution=DPI, quality=88, subsampling=0, **more)
    return out.getvalue(), len(pages)
