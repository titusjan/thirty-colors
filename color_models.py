"""Color conversions between sRGB and the color models of the editor, done with ColorAide.

ColorAide documentation: https://facelessuser.github.io/coloraide/

All sRGB values are floats in 0..1. OKLCH uses lightness in 0..1, chroma >= 0 and hue in degrees.
In COLOR_MODELS, every model has three channels; the first one is the hue, except for RGB.
"""
import functools
from dataclasses import dataclass
from typing import NamedTuple

from coloraide import Color as _BaseColor
from coloraide.spaces.hwb import HWB
from coloraide.spaces.munsell import Munsell
from coloraide.spaces.okhsl import Okhsl
from coloraide.spaces.okhsv import Okhsv

type RGB = tuple[float, float, float]
type Triplet = tuple[float, float, float]

# The goal is a palette that lies entirely inside sRGB, so by default the editor does no gamut
# mapping: a color outside sRGB is reported as such and keeps its exact OKLCH values, and only the
# OKLCH sliders can edit it. With True, colors outside sRGB are shown, plotted and edited in the
# other color models as their gamut-mapped version (see gamut_map_oklch); editing one of them in a
# model other than OKLCH then stores that chroma-reduced color.
USE_GAMUT_MAPPING = False

# Largest difference (ΔEOK, the Euclidean distance in OkLab) between a color and the color that
# its channel values in a model convert back to, for which ColorModel.can_reach() calls them
# the same color. The conversions that work are exact to about 1e-9.
ROUND_TRIP_TOLERANCE = 1e-6


class OkHWB(HWB):
    """OkHWB: HWB built on Okhsv instead of HSV, as defined by Björn Ottosson in
    https://bottosson.github.io/posts/colorpicker/ (section "Okhwb"):
    whiteness = (1 - s) * v, blackness = 1 - v, and the inverse s = 1 - w / (1 - b), v = 1 - b.

    These are the formulas of ColorAide's HWB, so we only swap its base space from HSV to Okhsv.
    For whiteness + blackness >= 1, which the inverse above does not cover, ColorAide returns
    the grey with v = w / (w + b)."""
    BASE = 'okhsv'
    NAME = 'okhwb'
    SERIALIZE = ('--okhwb',)
    GAMUT_CHECK = None  # like Okhsv: no gamut of its own; we check sRGB after converting


class Color(_BaseColor):
    """Our own subclass, so the extra color spaces are registered without changing ColorAide's
    global Color class."""


Color.register([Okhsl(), Okhsv(), OkHWB(), Munsell()])


class Channel(NamedTuple):
    """One channel of a color model, with the range, step and shown decimals of its slider."""
    name: str
    minimum: float
    maximum: float
    step: float
    decimals: int


@dataclass(frozen=True)
class ColorModel:
    """A color model as shown in the UI: three channels and conversions to/from sRGB.

    UI channel i is ColorAide coordinate `coordinate_indices[i]` of `space`, multiplied by
    `scales[i]` (e.g. 0..1 in ColorAide is shown as 0..100). `display_order` gives the order of
    the channels in the info panel, which follows the model's name (e.g. L, C, H for OKLCH)."""
    space: str
    channels: tuple[Channel, Channel, Channel]
    coordinate_indices: tuple[int, int, int]
    scales: tuple[float, float, float]
    display_order: tuple[int, int, int]
    panel_column: int  # column of the info panel: 0 (OkLab-based models and Munsell) or 1
    has_hue: bool  # False for RGB: then the column (hue) and row sliders are not used
    # True when slider positions can give colors outside sRGB: only OKLCH and Munsell. The other
    # models are meant to cover exactly sRGB, so their colors are clipped to it (see to_rgb).
    can_leave_srgb: bool = False

    def _coordinates(self, values: Triplet) -> list[float]:
        """Channel values (in UI order and units) to ColorAide coordinates of `space`."""
        coordinates = [0.0, 0.0, 0.0]
        for value, index, scale in zip(values, self.coordinate_indices, self.scales):
            coordinates[index] = value / scale
        return coordinates

    def _srgb(self, values: Triplet) -> Color:
        """Channel values (in UI order and units) as an sRGB Color, clipped to sRGB for models
        that can't leave it (can_leave_srgb False).

        Those models are meant to cover exactly sRGB. HSL, HSV, HWB and RGB stay inside it, apart
        from floating-point round-off. Okhsl, Okhsv and OkHWB give a few colors up to 0.0002 (per
        RGB channel, 0..1) outside sRGB, at saturation 100 (whiteness and blackness 0 in OkHWB),
        mostly around hue 255 (see can_reach); clipping moves those onto the sRGB boundary."""
        rgb = Color(self.space, self._coordinates(values)).convert('srgb')
        return rgb if self.can_leave_srgb else rgb.clip()

    def to_rgb(self, *values: float) -> RGB | None:
        """Channel values (in UI order and units) to sRGB, or None if outside the sRGB gamut.

        Only OKLCH and Munsell return None (see can_leave_srgb). "In gamut" uses ColorAide's
        default tolerance of 0.000075 per sRGB channel, which absorbs floating-point round-off
        (ColorAide docs, "Gamut Mapping" page, section "Tolerance")."""
        rgb = self._srgb(values)
        if not rgb.in_gamut():
            return None
        return tuple(rgb.clip().coords())

    def to_oklch(self, *values: float) -> Triplet:
        """Channel values (in UI order and units) to OKLCH (lightness 0..1, chroma, hue degrees).

        Gives colors outside sRGB only for OKLCH and Munsell; the other models are clipped to
        sRGB (see to_rgb). Greys get hue 0."""
        lightness, chroma, hue = self._srgb(values).convert('oklch').coords(nans=False)
        return lightness, chroma, hue

    def _unclipped_oklch(self, values: Triplet) -> Triplet:
        """Like to_oklch, but without clipping to sRGB; used by can_reach."""
        lightness, chroma, hue = Color(self.space, self._coordinates(values)) \
            .convert('oklch').coords(nans=False)
        return lightness, chroma, hue

    def from_oklch(self, lightness: float, chroma: float, hue: float) -> Triplet:
        """OKLCH (lightness 0..1, chroma, hue degrees) to channel values (in UI order and units).

        Works for colors outside sRGB too, but the values can then be outside the slider ranges,
        and some models don't convert them back to the same color; see can_reach()."""
        coordinates = Color('oklch', [lightness, chroma, hue]).convert(self.space) \
            .coords(nans=False)
        first, second, third = (coordinates[index] * scale
                                for index, scale in zip(self.coordinate_indices, self.scales))
        return first, second, third

    @functools.lru_cache(maxsize=4096)  # called for every control at every refresh
    def can_reach(self, lightness: float, chroma: float, hue: float) -> bool:
        """True when the sliders of this model can make the OKLCH color: its channel values lie
        within the slider ranges and convert back to the same color (see ROUND_TRIP_TOLERANCE).

        This matters for colors outside sRGB (the editor shows colors inside sRGB in every model).
        We measured with ColorAide 8.17.3, using random colors and slider positions:
          - HSL, HSV, HWB and RGB never reach them: their slider ranges cover only sRGB.
          - Okhsl, Okhsv and OkHWB are designed to cover exactly sRGB, yet a few slider positions
            at saturation 100 (whiteness and blackness 0 in OkHWB), mostly around hue 255, give
            colors up to 0.0002 (per RGB channel, 0..1) outside sRGB. Those are reached, so such
            a color (for instance made in OKLCH) can be shown and edited in these models. Editing
            it there stores the clipped color, which is inside sRGB (see to_oklch).
          - Munsell covers much more than sRGB, and reaches most colors outside it. It does not
            reach colors outside its slider ranges (Munsell chroma above 35, or a value below 0
            for some very dark colors), nor some colors far outside sRGB that ColorAide does not
            convert back to the same color. Of about 15,000 random OKLCH colors outside sRGB, the
            unreached color closest to sRGB had an OKLCH chroma 0.06 beyond the sRGB boundary
            (at the same lightness and hue) for lightness 0.1 to 0.9, and 0.02 beyond it for
            near-black colors (lightness below 0.1).
        So for a palette that is meant to lie inside sRGB, a color that only OKLCH can edit is
        not expected in practice."""
        values = self.from_oklch(lightness, chroma, hue)
        for value, channel in zip(values, self.channels):
            margin = 1e-6 * (channel.maximum - channel.minimum)  # floating-point round-off
            if not channel.minimum - margin <= value <= channel.maximum + margin:
                return False
        round_trip = Color('oklch', list(self._unclipped_oklch(values)))
        difference = Color('oklch', [lightness, chroma, hue]).delta_e(round_trip, method='ok')
        return difference <= ROUND_TRIP_TOLERANCE

    def from_rgb(self, r: float, g: float, b: float) -> Triplet:
        """sRGB to channel values (in UI order and units). Greys get hue 0."""
        coordinates = Color('srgb', [r, g, b]).convert(self.space).coords(nans=False)
        first, second, third = (coordinates[index] * scale
                                for index, scale in zip(self.coordinate_indices, self.scales))
        return first, second, third

    def format_values(self, values: Triplet) -> str:
        """Channel values as text for the info panel, e.g. 'H 40.0, S 80.0, L 50.0'.

        Munsell colors are shown in Munsell notation, e.g. '2.8Y 6.95/2.3'."""
        if self.space == 'munsell':
            # precision per part of the notation: hue within its family, value, chroma
            return Color('munsell', self._coordinates(values)).to_string(
                notation=True, precision=[1, 2, 1], rounding='decimal')
        parts = []
        for index in self.display_order:
            channel = self.channels[index]
            value = round(values[index], channel.decimals) + 0.0  # + 0.0 turns -0.0 into 0.0
            parts.append(f'{channel.name[0]} {value:.{channel.decimals}f}')
        return ', '.join(parts)


def _hue() -> Channel:
    """The hue channel, in degrees."""
    return Channel('Hue', 0, 360, 1, 1)


def _percent(name: str) -> Channel:
    """A channel shown as 0..100 (0..1 in ColorAide)."""
    return Channel(name, 0, 100, 1, 1)


HUE_FIRST = (0, 1, 2)
PERCENT = (1, 100, 100)

# The order of this dict is the order of the dropdown and of the info panel.
COLOR_MODELS: dict[str, ColorModel] = {
    'OKLCH': ColorModel('oklch', (_hue(), Channel('Chroma', 0, 0.37, 0.005, 3),
                                  Channel('Lightness', 0, 100, 0.5, 1)),
                        coordinate_indices=(2, 1, 0), scales=(1, 1, 100),
                        display_order=(2, 1, 0), panel_column=0, has_hue=True,
                        can_leave_srgb=True),
    'Okhsl': ColorModel('okhsl', (_hue(), _percent('Saturation'), _percent('Lightness')),
                        HUE_FIRST, PERCENT, HUE_FIRST, panel_column=0, has_hue=True),
    'Okhsv': ColorModel('okhsv', (_hue(), _percent('Saturation'), _percent('Value')),
                        HUE_FIRST, PERCENT, HUE_FIRST, panel_column=0, has_hue=True),
    'OkHWB': ColorModel('okhwb', (_hue(), _percent('Whiteness'), _percent('Blackness')),
                        HUE_FIRST, PERCENT, HUE_FIRST, panel_column=0, has_hue=True),
    # Munsell hue is an angle in ColorAide: 3.6 degrees per Munsell hue step. Chroma comes before
    # value, so that the row sliders match OKLCH (chroma, then lightness).
    'Munsell': ColorModel('munsell', (_hue(), Channel('Chroma', 0, 35, 0.1, 1),
                                      Channel('Value', 0, 10, 0.05, 2)),
                          coordinate_indices=(0, 2, 1), scales=(1, 1, 1),
                          display_order=HUE_FIRST, panel_column=0, has_hue=True,
                          can_leave_srgb=True),
    'HSL': ColorModel('hsl', (_hue(), _percent('Saturation'), _percent('Lightness')),
                      HUE_FIRST, PERCENT, HUE_FIRST, panel_column=1, has_hue=True),
    'HSV': ColorModel('hsv', (_hue(), _percent('Saturation'), _percent('Value')),
                      HUE_FIRST, PERCENT, HUE_FIRST, panel_column=1, has_hue=True),
    'HWB': ColorModel('hwb', (_hue(), _percent('Whiteness'), _percent('Blackness')),
                      HUE_FIRST, PERCENT, HUE_FIRST, panel_column=1, has_hue=True),
    'RGB': ColorModel('srgb', (Channel('Red', 0, 255, 1, 0), Channel('Green', 0, 255, 1, 0),
                               Channel('Blue', 0, 255, 1, 0)),
                      HUE_FIRST, (255, 255, 255), HUE_FIRST, panel_column=1, has_hue=False),
}


def rgb_to_oklch(r: float, g: float, b: float) -> Triplet:
    """sRGB to OKLCH (lightness 0..1, chroma, hue degrees).

    Greys have no hue; their hue is returned as 0."""
    lightness, chroma, hue = Color('srgb', [r, g, b]).convert('oklch').coords(nans=False)
    return lightness, chroma, hue


def oklch_to_rgb(lightness: float, chroma: float, hue: float) -> RGB | None:
    """OKLCH (lightness 0..1, chroma, hue degrees) to sRGB, or None if out of gamut."""
    return COLOR_MODELS['OKLCH'].to_rgb(hue, chroma, lightness * 100)


def to_hex(rgb: RGB) -> str:
    """sRGB (0..1) to a '#rrggbb' string."""
    return '#%02x%02x%02x' % tuple(round(min(max(x, 0), 1) * 255) for x in rgb)


def gamut_map_oklch(lightness: float, chroma: float, hue: float) -> RGB:
    """Bring an OKLCH color into sRGB by lowering only its chroma (hue and lightness are kept).
    Returns sRGB in 0..1. Colors that are already inside sRGB are returned unchanged.
    The editor only uses this when USE_GAMUT_MAPPING is True.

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
