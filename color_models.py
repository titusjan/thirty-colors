"""Color conversions between sRGB, OKLCH, HSL and HSV, done with ColorAide.

ColorAide documentation: https://facelessuser.github.io/coloraide/

All sRGB values are floats in 0..1. OKLCH uses L in 0..1, C >= 0 and H in degrees.
In MODELS, every model has three channels and the first one is always the hue.
"""
from coloraide import Color as _BaseColor


class Color(_BaseColor):
    """Our own subclass, so that color spaces can be registered on it later (e.g. Okhsl/Okhsv)
    without changing ColorAide's global Color class."""


def rgb_to_oklch(r, g, b):
    """sRGB to OKLCH (L 0..1, C, H degrees). Greys have no hue; their hue is returned as 0."""
    L, C, H = Color('srgb', [r, g, b]).convert('oklch').coords(nans=False)
    return L, C, H


def oklch_to_rgb(h, c, l):
    """OKLCH in channel order (hue, chroma, lightness 0..100) to sRGB, or None if out of gamut.

    "In gamut" uses ColorAide's default tolerance of 0.000075 per sRGB channel, which absorbs
    floating-point round-off (ColorAide docs, "Gamut Mapping" page, section "Tolerance")."""
    rgb = Color('oklch', [l / 100, c, h]).convert('srgb')
    if not rgb.in_gamut():
        return None
    return tuple(rgb.clip().coords())


# Each model: three channels (first one is always the hue = column channel).
# "to" returns sRGB in 0..1, or None if outside the sRGB gamut; "frm" converts sRGB back.
# ColorAide uses 0..1 for saturation, lightness and value; the UI uses 0..100.
def _hsl(h, s, l):
    return tuple(Color('hsl', [h, s / 100, l / 100]).convert('srgb').clip().coords())


def _hsv(h, s, v):
    return tuple(Color('hsv', [h, s / 100, v / 100]).convert('srgb').clip().coords())


def _from_hsl(r, g, b):
    h, s, l = Color('srgb', [r, g, b]).convert('hsl').coords(nans=False)
    return h, s * 100, l * 100


def _from_hsv(r, g, b):
    h, s, v = Color('srgb', [r, g, b]).convert('hsv').coords(nans=False)
    return h, s * 100, v * 100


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


def gamut_map_oklch(L, C, H):
    """Bring an OKLCH color into sRGB by lowering only its chroma (hue and lightness are kept).
    Returns sRGB in 0..1. Colors that are already inside sRGB are returned unchanged.

    Uses ColorAide's 'oklch-chroma' method, which implements the gamut mapping of the CSS Color
    Level 4 specification: a binary search on OKLCH chroma.
      - CSS Color 4: https://www.w3.org/TR/css-color-4/#binsearch
      - ColorAide docs, "Gamut Mapping" page, sections "MINDE Chroma Reduction" and
        "OkLCh Chroma": https://facelessuser.github.io/coloraide/
        (source: https://github.com/facelessuser/coloraide/blob/main/docs/src/markdown/gamut.md)

    We pass jnd=0, which makes it a pure chroma reduction. With the default JND (a ΔEOK of 0.02,
    a "just noticeable difference") the search stops early at a chroma that is still slightly
    outside sRGB and clips that color per RGB channel; this keeps a little more chroma, but
    lightness and hue can then shift by up to about 0.02. With jnd=0 the search goes on until
    the chroma is within 0.0001 of the sRGB boundary, and only that negligible remainder is
    clipped. Lightness at or above white gives white; at or below black gives black.
    """
    rgb = Color('oklch', [L, C, H]).convert('srgb')
    if not rgb.in_gamut():
        rgb.fit(method='oklch-chroma', jnd=0)  # without a space argument it fits to sRGB itself
    return tuple(rgb.clip().coords())
