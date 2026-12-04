"""BlurHash encoder (https://blurha.sh): a photo as a ~28 character blur.

The app draws it while the real photo loads. Only encoding is needed here, and
only on a tiny copy of the photo, so plain Python is fast enough.
"""

import math

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz#$%*+,-.:;=?@[]^_{|}~"


def _base83(value: int, length: int) -> str:
    return "".join(ALPHABET[(value // 83 ** (length - i)) % 83] for i in range(1, length + 1))


def _to_linear(value: int) -> float:
    v = value / 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _to_srgb(value: float) -> int:
    v = min(1.0, max(0.0, value))
    return int((v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055) * 255 + 0.5)


def _signed_sqrt(value: float) -> float:
    return math.copysign(math.sqrt(abs(value)), value)


def encode(rgb: bytes, width: int, height: int, components_x: int = 4, components_y: int = 3) -> str:
    """`rgb` is width * height pixels, three bytes each, row by row."""
    table = [_to_linear(i) for i in range(256)]
    linear = [table[b] for b in rgb]
    cos_x = [[math.cos(math.pi * i * x / width) for x in range(width)] for i in range(components_x)]
    cos_y = [[math.cos(math.pi * j * y / height) for y in range(height)] for j in range(components_y)]

    factors = []
    for j in range(components_y):
        for i in range(components_x):
            total = [0.0, 0.0, 0.0]
            for y in range(height):
                for x in range(width):
                    basis = cos_x[i][x] * cos_y[j][y]
                    at = 3 * (y * width + x)
                    for c in range(3):
                        total[c] += basis * linear[at + c]
            scale = (1 if i == j == 0 else 2) / (width * height)
            factors.append([t * scale for t in total])

    dc, ac = factors[0], factors[1:]
    largest = max((abs(v) for factor in ac for v in factor), default=0.0)
    quantised = min(82, max(0, math.floor(largest * 166 - 0.5)))
    ac_scale = (quantised + 1) / 166

    out = _base83((components_x - 1) + (components_y - 1) * 9, 1) + _base83(quantised, 1)
    r, g, b = (_to_srgb(v) for v in dc)
    out += _base83((r << 16) + (g << 8) + b, 4)
    for factor in ac:
        r, g, b = (min(18, max(0, math.floor(_signed_sqrt(v / ac_scale) * 9 + 9.5))) for v in factor)
        out += _base83(r * 19 * 19 + g * 19 + b, 2)
    return out
