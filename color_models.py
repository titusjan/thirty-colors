"""Color conversions between sRGB, OKLCH, HSL and HSV.

All sRGB values are floats in 0..1. OKLCH uses L in 0..1, C >= 0 and H in degrees.
In MODELS, every model has three channels and the first one is always the hue.
"""
import colorsys
import math

def _lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

def _gam(c):
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055

def oklch_to_lrgb(L, C, H):
    a, b = C * math.cos(math.radians(H)), C * math.sin(math.radians(H))
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_ ** 3, m_ ** 3, s_ ** 3
    return (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)

def rgb_to_oklch(r, g, b):
    r, g, b = _lin(r), _lin(g), _lin(b)
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
    A = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    B = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return L, math.hypot(A, B), math.degrees(math.atan2(B, A)) % 360

# Each model: three channels (first one is always the hue = column channel).
# "to" returns sRGB in 0..1, or None if outside the sRGB gamut; "frm" converts sRGB back.
def _hsl(h, s, l):
    return colorsys.hls_to_rgb(h / 360, l / 100, s / 100)

def _hsv(h, s, v):
    return colorsys.hsv_to_rgb(h / 360, s / 100, v / 100)

def oklch_to_rgb(h, c, l):
    """OKLCH in channel order (hue, chroma, lightness 0..100) to sRGB, or None if out of gamut."""
    lr = oklch_to_lrgb(l / 100, c, h)
    if any(x < -1e-4 or x > 1 + 1e-4 for x in lr):
        return None
    return tuple(_gam(min(max(x, 0.0), 1.0)) for x in lr)

def _from_hsl(r, g, b):
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    return h * 360, s * 100, l * 100

def _from_hsv(r, g, b):
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return h * 360, s * 100, v * 100

def _from_oklch(r, g, b):
    L, C, H = rgb_to_oklch(r, g, b)
    return H, C, L * 100

MODELS = {
    'HSL':   dict(ch=[('Hue', 0, 360, 1), ('Saturation', 0, 100, 1), ('Lightness', 0, 100, 1)],
                  to=_hsl, frm=_from_hsl),
    'HSV':   dict(ch=[('Hue', 0, 360, 1), ('Saturation', 0, 100, 1), ('Value', 0, 100, 1)],
                  to=_hsv, frm=_from_hsv),
    'OKLCH': dict(ch=[('Hue', 0, 360, 1), ('Chroma', 0, 0.37, 0.005), ('Lightness', 0, 100, 0.5)],
                  to=oklch_to_rgb, frm=_from_oklch),
}

def to_hex(rgb):
    return None if rgb is None else '#%02x%02x%02x' % tuple(round(min(max(x, 0), 1) * 255) for x in rgb)


def clip_lrgb(lrgb):
    """Clamp linear RGB channels to 0..1 and convert to gamma-encoded sRGB."""
    return tuple(_gam(min(max(x, 0.0), 1.0)) for x in lrgb)


def in_gamut(lrgb, eps=1e-4):
    return all(-eps <= x <= 1 + eps for x in lrgb)


def gamut_map_oklch(L, C, H, tol=1e-5):
    """Bring an OKLCH color into sRGB by lowering only its chroma (hue and lightness are kept).

    This is the chroma-reduction idea of the CSS Color 4 gamut mapping, done with a plain
    bisection on chroma. Returns gamma-encoded sRGB in 0..1.
    """
    if L >= 1:
        return (1.0, 1.0, 1.0)
    if L <= 0:
        return (0.0, 0.0, 0.0)
    lrgb = oklch_to_lrgb(L, C, H)
    if in_gamut(lrgb):
        return clip_lrgb(lrgb)
    lo, hi = 0.0, C
    while hi - lo > tol:
        mid = (lo + hi) / 2
        if in_gamut(oklch_to_lrgb(L, mid, H), eps=0):  # strict, so clamping changes nothing
            lo = mid
        else:
            hi = mid
    return clip_lrgb(oklch_to_lrgb(L, lo, H))
