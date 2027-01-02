"""About how a wallpaper looks with red-green colour blindness.

The numbers are the published simulation by Machado, Oliveira and Fernandes,
"A Physiologically-based Model for Simulation of Color Vision Deficiency"
(IEEE Transactions on Visualization and Computer Graphics, 2009), at full
severity: one matrix per kind, applied to linear RGB. Full severity is the
strongest form; most people with red-green colour blindness see a little more.

The designer's view uses the same matrices as an SVG filter over the preview
(templates/template.html), so nothing is rendered again and no template,
render or download changes. The server uses them for one warning: two roles
whose wallpapers differ only in a background colour that the simulation hides.
"""

import itertools

from wallrender.roles import resolve
from wallrender.variables import substitute

KINDS = {
    "deutan": {
        "name": "deuteranopia", "short": "Green-blind", "about": "green-blind, the most common kind",
        "matrix": ((0.367322, 0.860646, -0.227968),
                   (0.280085, 0.672501, 0.047413),
                   (-0.011820, 0.042940, 0.968881)),
    },
    "protan": {
        "name": "protanopia", "short": "Red-blind", "about": "red-blind, where reds also look darker",
        "matrix": ((0.152286, 1.052583, -0.204868),
                   (0.114503, 0.786281, 0.099216),
                   (-0.003882, -0.048116, 1.051998)),
    },
}

# When two backgrounds count as hidden by colour blindness, in CIE Lab
# distance (black to white is 100). Kept to clear cases: plainly different to
# most people, close with the simulation, and closer because of it. A usual
# red and green are about 100 apart, and 16 to 19 with the simulation.
APART = 30  # at least this far apart for most people
ALIKE = 30  # at most this far apart with the simulation
SHARE = 0.5  # and at most this share of what most people see
MAX_PAIRS = 5  # named one by one; the rest are counted


def _linear(rgb):
    return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (c / 255 for c in rgb)]


def _encoded(value):
    value = min(1.0, max(0.0, value))
    return round(255 * (12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055))


def simulate(rgb, kind):
    """An (r, g, b) as someone with this kind sees it, about."""
    linear = _linear(rgb)
    return tuple(_encoded(sum(m * v for m, v in zip(row, linear))) for row in KINDS[kind]["matrix"])


def _lab(rgb):
    r, g, b = _linear(rgb)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    fx, fy, fz = (v ** (1 / 3) if v > 0.008856 else 7.787 * v + 16 / 116 for v in (x, y, z))
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _apart(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def difference(a, b):
    """How far apart two (r, g, b) look: the distance in CIE Lab."""
    return _apart(_lab(a), _lab(b))


def _rgb(color):
    """#RRGGBB, or #RRGGBBAA over the black a device shows behind it."""
    r, g, b, *alpha = bytes.fromhex(color[1:])
    share = alpha[0] / 255 if alpha else 1
    return tuple(round(c * share) for c in (r, g, b))


def _roles(template, values, flat):
    """(name in the warning, words printed, background colour) for each role
    whose background is a colour, or a picture of one colour. Photos are left
    alone: what is in them tells them apart, or not, in ways a colour can't
    answer."""
    pictures = {}  # each asked about once, however many roles show it
    roles = template.get("roles") or {}
    named = [(f"'{key}'", key) for key in roles.get("variants") or {}]
    if (roles.get("empty") or {}).get("background"):
        named.append(("no role set", ""))
    if (roles.get("default") or {}).get("background"):
        other = "another role"
        named.append(("any other role", other))  # no key has a space, so it is never a variant
    for name, role in named:
        resolved, known = resolve(template, {**values, "role": role})
        background = resolved["background"]
        if "asset" in background:
            asset = background["asset"]
            if asset not in pictures:
                pictures[asset] = flat(asset)
            rgb = pictures[asset]
        else:
            rgb = _rgb(background["color"])
        if rgb is None:
            continue
        # A QR code is not a word: nobody tells two apart by eye.
        words = tuple(" ".join(substitute(layer["text"], known).split())
                      for layer in template["layers"] if layer["type"] == "text")
        yield name, words, rgb


def role_warnings(template, values, flat=lambda asset_id: None):
    """A warning for each two roles that print the same words and differ only
    in a background colour that red-green colour blindness hides. Assumes the
    template has validated. flat(asset_id) is the (r, g, b) of a picture that
    is one colour all over, and None for any other."""
    roles = [(name, words, _lab(rgb), {kind: _lab(simulate(rgb, kind)) for kind in KINDS})
             for name, words, rgb in _roles(template, values, flat)]
    pairs = []
    for (a, a_words, a_lab, a_seen), (b, b_words, b_lab, b_seen) in itertools.combinations(roles, 2):
        apart = _apart(a_lab, b_lab)
        if a_words != b_words or apart < APART:
            continue
        hidden = [KINDS[kind]["name"] for kind in KINDS
                  if _apart(a_seen[kind], b_seen[kind]) <= min(ALIKE, SHARE * apart)]
        if hidden:
            pairs.append(f"roles {a} and {b} look alike with red-green color blindness ({' and '.join(hidden)}): "
                         "only their background color differs. Print a different word or symbol on each")
    more = len(pairs) - MAX_PAIRS
    if more > 0:
        pairs[MAX_PAIRS:] = [f"{more} more pair{'s' if more > 1 else ''} of roles look alike with "
                             "red-green color blindness"]
    return pairs
