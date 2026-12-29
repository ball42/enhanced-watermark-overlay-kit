"""Small ICC profiles made in code, so no test needs a system's own files."""

import struct

SRGB_CURVE = (2.4, 1 / 1.055, 0.055 / 1.055, 1 / 12.92, 0.04045)
SRGB = ((0.43607, 0.22249, 0.01392), (0.38515, 0.71687, 0.09708), (0.14307, 0.06061, 0.71410))
P3 = ((0.51512, 0.24120, -0.00105), (0.29198, 0.69225, 0.04189), (0.15710, 0.06657, 0.78407))


def _fixed(*numbers):
    return b"".join(struct.pack(">i", round(n * 65536)) for n in numbers)


def _xyz(values):
    return b"XYZ " + bytes(4) + _fixed(*values)


def _curve(numbers):
    """A single gamma, or the five numbers of sRGB's curve."""
    if isinstance(numbers, float):
        return b"para" + bytes(4) + struct.pack(">HH", 0, 0) + _fixed(numbers)
    return b"para" + bytes(4) + struct.pack(">HH", 3, 0) + _fixed(*numbers)


def _profile(kind, space, pcs, tags):
    white = (0.9642, 1.0, 0.8249)
    tags = {b"wtpt": _xyz(white), **tags}
    at = 128 + 4 + 12 * len(tags)
    table, data = struct.pack(">I", len(tags)), b""
    for name, body in tags.items():
        body += bytes(-len(body) % 4)
        table += name + struct.pack(">II", at + len(data), len(body))
        data += body
    header = (struct.pack(">I", at + len(data)) + bytes(4) + bytes([4, 0x20, 0, 0]) + kind + space + pcs
              + struct.pack(">6H", 2026, 1, 1, 0, 0, 0) + b"acsp" + bytes(28) + _fixed(*white))
    return header.ljust(128, b"\0") + table + data


def rgb(primaries, curve=SRGB_CURVE):
    names = ((b"rXYZ", b"rTRC"), (b"gXYZ", b"gTRC"), (b"bXYZ", b"bTRC"))
    tags = {}
    for (colour, tone), xyz in zip(names, primaries):
        tags[colour], tags[tone] = _xyz(xyz), _curve(curve)
    return _profile(b"mntr", b"RGB ", b"XYZ ", tags)


def grey(gamma):
    return _profile(b"mntr", b"GRAY", b"XYZ ", {b"kTRC": _curve(gamma)})


def cmyk():
    """No ink is white, any black is black, any other ink a mid cyan."""
    nodes = b""
    for node in range(16):  # C, M, Y, K, the last changing fastest
        nodes += bytes((0, 128, 128) if node & 1 else (255, 128, 128) if node == 0 else (140, 91, 78))
    ramp = bytes(range(256))
    lut = (b"mft1" + bytes(4) + bytes([4, 3, 2, 0]) + _fixed(1, 0, 0, 0, 1, 0, 0, 0, 1) + ramp * 4 + nodes + ramp * 3)
    return _profile(b"prtr", b"CMYK", b"Lab ", {b"A2B0": lut})


DISPLAY_P3 = rgb(P3)
PLAIN_SRGB = rgb(SRGB)
