"""Color conversions between sRGB, OKLCH, HSL and HSV, done with ColorAide.

ColorAide documentation: https://facelessuser.github.io/coloraide/

All sRGB values are floats in 0..1. OKLCH uses lightness in 0..1, chroma >= 0 and hue in degrees.
In COLOR_MODELS, every model has three channels and the first one is always the hue.
"""
from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple

from coloraide import Color as _BaseColor

type RGB = tuple[float, float, float]
type Triplet = tuple[float, float, float]


class Color(_BaseColor):
    """Our own subclass, so that color spaces can be registered on it later (e.g. Okhsl/Okhsv)
    without changing ColorAide's global Color class."""


class Channel(NamedTuple):
    """One channel of a color model, with the range and step of its slider."""
    name: str
    minimum: float
    maximum: float
    step: float


@dataclass(frozen=True)
class ColorModel:
    """A color model as shown in the UI: three channels (hue first) and conversions to/from sRGB.

    to_rgb returns None when the color is outside the sRGB gamut."""
    channels: tuple[Channel, Channel, Channel]
    to_rgb: Callable[[float, float, float], RGB | None]
    from_rgb: Callable[[float, float, float], Triplet]


def rgb_to_oklch(r: float, g: float, b: float) -> Triplet:
    """sRGB to OKLCH (lightness 0..1, chroma, hue degrees).

    Greys have no hue; their hue is returned as 0."""
    lightness, chroma, hue = Color('srgb', [r, g, b]).convert('oklch').coords(nans=False)
    return lightness, chroma, hue


def oklch_to_rgb(hue: float, chroma: float, lightness_percent: float) -> RGB | None:
    """OKLCH in channel order (hue, chroma, lightness 0..100) to sRGB, or None if out of gamut.

    "In gamut" uses ColorAide's default tolerance of 0.000075 per sRGB channel, which absorbs
    floating-point round-off (ColorAide docs, "Gamut Mapping" page, section "Tolerance")."""
    rgb = Color('oklch', [lightness_percent / 100, chroma, hue]).convert('srgb')
    if not rgb.in_gamut():
        return None
    return tuple(rgb.clip().coords())


# ColorAide uses 0..1 for saturation, lightness and value; the UI uses 0..100.
def hsl_to_rgb(hue: float, saturation: float, lightness: float) -> RGB:
    """HSL (hue degrees, saturation and lightness 0..100) to sRGB."""
    hsl = Color('hsl', [hue, saturation / 100, lightness / 100])
    return tuple(hsl.convert('srgb').clip().coords())


def hsv_to_rgb(hue: float, saturation: float, value: float) -> RGB:
    """HSV (hue degrees, saturation and value 0..100) to sRGB."""
    hsv = Color('hsv', [hue, saturation / 100, value / 100])
    return tuple(hsv.convert('srgb').clip().coords())


def rgb_to_hsl(r: float, g: float, b: float) -> Triplet:
    """sRGB to HSL (hue degrees, saturation and lightness 0..100). Greys get hue 0."""
    hue, saturation, lightness = Color('srgb', [r, g, b]).convert('hsl').coords(nans=False)
    return hue, saturation * 100, lightness * 100


def rgb_to_hsv(r: float, g: float, b: float) -> Triplet:
    """sRGB to HSV (hue degrees, saturation and value 0..100). Greys get hue 0."""
    hue, saturation, value = Color('srgb', [r, g, b]).convert('hsv').coords(nans=False)
    return hue, saturation * 100, value * 100


def rgb_to_oklch_channels(r: float, g: float, b: float) -> Triplet:
    """sRGB to OKLCH in channel order (hue, chroma, lightness 0..100)."""
    lightness, chroma, hue = rgb_to_oklch(r, g, b)
    return hue, chroma, lightness * 100


COLOR_MODELS: dict[str, ColorModel] = {
    'HSL': ColorModel(
        channels=(Channel('Hue', 0, 360, 1),
                  Channel('Saturation', 0, 100, 1),
                  Channel('Lightness', 0, 100, 1)),
        to_rgb=hsl_to_rgb, from_rgb=rgb_to_hsl),
    'HSV': ColorModel(
        channels=(Channel('Hue', 0, 360, 1),
                  Channel('Saturation', 0, 100, 1),
                  Channel('Value', 0, 100, 1)),
        to_rgb=hsv_to_rgb, from_rgb=rgb_to_hsv),
    'OKLCH': ColorModel(
        channels=(Channel('Hue', 0, 360, 1),
                  Channel('Chroma', 0, 0.37, 0.005),
                  Channel('Lightness', 0, 100, 0.5)),
        to_rgb=oklch_to_rgb, from_rgb=rgb_to_oklch_channels),
}


def to_hex(rgb: RGB) -> str:
    """sRGB (0..1) to a '#rrggbb' string."""
    return '#%02x%02x%02x' % tuple(round(min(max(x, 0), 1) * 255) for x in rgb)


def gamut_map_oklch(lightness: float, chroma: float, hue: float) -> RGB:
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
    rgb = Color('oklch', [lightness, chroma, hue]).convert('srgb')
    if not rgb.in_gamut():
        rgb.fit(method='oklch-chroma', jnd=0)  # without a space argument it fits to sRGB itself
    return tuple(rgb.clip().coords())
