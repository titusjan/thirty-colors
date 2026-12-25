"""Palette state and editing logic, independent of the user interface.

Every square has two colors, both stored as OKLCH [lightness (0..1), chroma, hue (degrees)]:
  - its color, also called the absolute color: the color of the palette;
  - its baseline color, which the grid sliders set: per column a hue and per row two other
    channels (for instance saturation and value in HSV).
The offset of a square is the difference between the two, in the channels of the selected color
model. The color is baseline + offset, clipped to the slider ranges of that model.

Why the baseline is stored per square, in OKLCH, and not as one value per grid slider: the grid
sliders work in the selected model, and one value in one model is not one value in another. A
column's HSV hue, for example, gives the three squares of the column three different OKLCH hues,
which depend on their saturation and value. Storing every color in OKLCH also means that
switching models changes nothing that is stored: a model only changes how colors are shown and
edited. The offsets are kept in the selected model while it is selected (see _offset_by_square)
and computed again from the two colors when the model changes.
"""
import math
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, Self

import tomlkit
import tomlkit.items

import color_models
from color_models import COLOR_MODELS, RGB, Channel, Triplet, gamut_map_oklch, oklch_to_rgb, to_hex

ROW_NAMES = ('Pastel', 'Vivid', 'Earth')
NUM_COLUMNS = 9
# A color with an OKLCH chroma up to this is treated as a grey: it keeps the hue it had (see
# _oklch_from_values), because the other color models give greys no hue.
GREY_CHROMA = 1e-4
NUM_GRADIENT_STEPS = 48  # number of flat color bands in a slider's gradient bar

type Square = tuple[str, int]  # (row name, column index 0..NUM_COLUMNS-1)


class GradientStep(NamedTuple):
    """One band of a slider's gradient bar."""
    start: float  # 0..1 along the bar
    end: float  # 0..1 along the bar
    hex_code: str | None  # None when the color is outside sRGB or clipped
    clipped: bool = False  # True when the value lies beyond the slider range (offset bars only)


type Gradient = list[GradientStep]


def all_squares() -> list[Square]:
    """All squares, row by row."""
    return [(row, col) for row in ROW_NAMES for col in range(NUM_COLUMNS)]


def squares_in_row(row: str) -> list[Square]:
    """The squares of one row, from left to right."""
    return [(row, col) for col in range(NUM_COLUMNS)]


def squares_in_column(col: int) -> list[Square]:
    """The squares of one column, from top to bottom."""
    return [(row, col) for row in ROW_NAMES]


# ---------------------------------------------------------------- conversions of one OKLCH color
def _rounded(oklch: Triplet) -> Triplet:
    """An OKLCH color as it is stored: 6 decimals, hue in 0..360."""
    lightness, chroma, hue = oklch
    return round(lightness, 6), round(chroma, 6), round(hue % 360, 6)


def _has_values(oklch: Triplet, color_model: str) -> bool:
    """True when an OKLCH color can be shown and edited in the given color model.

    OKLCH can show every color, and with USE_GAMUT_MAPPING every model can. Otherwise a color
    outside sRGB is only shown in the models whose sliders can make it (see
    ColorModel.can_reach): in practice Munsell, and OKLCH for the rest."""
    if (color_model == 'OKLCH' or color_models.USE_GAMUT_MAPPING
            or oklch_to_rgb(*oklch) is not None):
        return True
    return COLOR_MODELS[color_model].can_reach(*oklch)


def _values(oklch: Triplet, color_model: str) -> Triplet:
    """The channel values of an OKLCH color in the given color model, in the order of its channels.

    Raises ValueError when _has_values() is False. With USE_GAMUT_MAPPING, colors outside sRGB
    are first brought into gamut by lowering chroma, for all models except OKLCH. A grey (see
    GREY_CHROMA) gets the hue that its OKLCH hue has in the model (see
    ColorModel.grey_hue_from_oklch); otherwise it would always get hue 0."""
    lightness, chroma, hue = oklch
    if color_model == 'OKLCH':
        return hue, chroma, lightness * 100
    if not _has_values(oklch, color_model):
        raise ValueError(f'The color is outside sRGB, so it has no {color_model} values')
    model = COLOR_MODELS[color_model]
    if color_models.USE_GAMUT_MAPPING or oklch_to_rgb(*oklch) is not None:
        values = model.from_rgb(*gamut_map_oklch(*oklch))
    else:
        values = model.from_oklch(lightness, chroma, hue)
    if model.has_hue and chroma <= GREY_CHROMA:
        return model.grey_hue_from_oklch(hue, lightness), values[1], values[2]
    return values


def _oklch_from_values(values: Triplet, color_model: str, old_hue: float) -> Triplet:
    """Channel values in the given color model as OKLCH.

    For a grey (see GREY_CHROMA), the hue channel is converted to the OKLCH hue that has this hue
    in the model (see ColorModel.grey_hue_to_oklch), so the grey keeps it when its saturation is
    raised again. In RGB, which has no hue, a grey keeps `old_hue` (an OKLCH hue)."""
    if color_model == 'OKLCH':
        hue, chroma, lightness_percent = values
        return lightness_percent / 100, chroma, hue
    model = COLOR_MODELS[color_model]
    lightness, chroma, hue = model.to_oklch(*values)
    if chroma <= GREY_CHROMA:
        hue = model.grey_hue_to_oklch(values[0], lightness) if model.has_hue else old_hue
    return lightness, chroma, hue


def _hue_difference(hue: float, other_hue: float) -> float:
    """hue - other_hue in degrees, wrapped to -180..180."""
    return (hue - other_hue + 180) % 360 - 180


def _average_hue(hues: list[float]) -> float:
    """The circular average of hues in degrees (the direction of the sum of unit vectors)."""
    cos_sum = sum(math.cos(math.radians(hue)) for hue in hues)
    sin_sum = sum(math.sin(math.radians(hue)) for hue in hues)
    return math.degrees(math.atan2(sin_sum, cos_sum)) % 360


def _step_values(channel: Channel) -> list[float]:
    """The values at the centers of the bands of a gradient bar for a channel."""
    span = channel.maximum - channel.minimum
    return [channel.minimum + span * (step + 0.5) / NUM_GRADIENT_STEPS
            for step in range(NUM_GRADIENT_STEPS)]


def _band(step: int, hex_code: str | None, clipped: bool = False) -> GradientStep:
    """Band number `step` of a gradient bar."""
    return GradientStep(step / NUM_GRADIENT_STEPS, (step + 1) / NUM_GRADIENT_STEPS, hex_code,
                        clipped)


def _all_hatched() -> Gradient:
    """A gradient bar without colors, for a square that has no values in the model."""
    return [_band(step, None) for step in range(NUM_GRADIENT_STEPS)]


class Palette:
    """The colors and baseline colors of all squares (stored as OKLCH), the color model used to
    edit them, and the offsets in that model."""

    def __init__(self, oklch_by_square: dict[Square, Triplet], color_model: str = 'OKLCH',
                 baseline_by_square: dict[Square, Triplet] | None = None):
        """Create a palette from the OKLCH colors of all squares.

        With baseline_by_square None, the baselines are averages of the colors (see
        _average_baselines), as for a state file written before baselines existed."""
        missing = [f'{row} {col + 1}' for row, col in all_squares()
                   if (row, col) not in oklch_by_square]
        if missing:
            raise ValueError(f'No color for square(s): {", ".join(missing)}')
        if color_model not in COLOR_MODELS:
            raise ValueError(f'Unknown color model: {color_model}')
        self._oklch_by_square = {square: tuple(oklch_by_square[square]) for square in all_squares()}
        self._color_model = color_model
        if baseline_by_square is None:
            self._baseline_by_square = self._average_baselines()
        else:
            self._baseline_by_square = {square: tuple(baseline_by_square[square])
                                        for square in all_squares()}
        # The offsets in the selected model (see the module docstring), only for squares whose
        # color and baseline both have values in that model (see has_offset). They are kept as
        # set, so an offset whose color is clipped keeps its value until the model changes.
        self._offset_by_square: dict[Square, list[float]] = {}
        self._compute_offsets()
        self._dirty = False

    @classmethod
    def with_placeholder_colors(cls) -> Self:
        """A palette with neutral placeholders (evenly spaced hues, one lightness and chroma)."""
        colors = {(row, col): (0.6, 0.1, col * 360 / NUM_COLUMNS) for row, col in all_squares()}
        return cls(colors, baseline_by_square=colors)

    def _average_baselines(self) -> dict[Square, Triplet]:
        """Baselines from the colors: per column the average hue and per row the average of the
        other two channels, in the selected model.

        Only used for state files without baselines. Hues are averaged on the circle, without
        greys (whose hue is not seen). Squares without values in the model are left out; a
        column or row without any squares left gets the middle of the channel's range. In RGB,
        which has no grid, every baseline is the square's own color."""
        model_name = self._color_model
        model = COLOR_MODELS[model_name]
        if not model.has_hue:
            return dict(self._oklch_by_square)
        values = {square: _values(oklch, model_name)
                  for square, oklch in self._oklch_by_square.items()
                  if _has_values(oklch, model_name)}

        def middle(channel_index: int) -> float:
            """The middle of a channel's range."""
            channel = model.channels[channel_index]
            return (channel.minimum + channel.maximum) / 2

        column_hues = []
        for col in range(NUM_COLUMNS):
            hues = [values[square][0] for square in squares_in_column(col)
                    if square in values and self._oklch_by_square[square][1] > GREY_CHROMA]
            column_hues.append(_average_hue(hues) if hues else middle(0))
        row_values = {}
        for row in ROW_NAMES:
            row_squares = [square for square in squares_in_row(row) if square in values]
            row_values[row] = [sum(values[square][index] for square in row_squares)
                               / len(row_squares) if row_squares else middle(index)
                               for index in (1, 2)]
        return {(row, col): _rounded(_oklch_from_values(
                    (column_hues[col], *row_values[row]), model_name,
                    self._oklch_by_square[row, col][2]))
                for row, col in all_squares()}

    def _compute_offsets(self) -> None:
        """Compute the offsets of all squares in the selected model (see _compute_offset)."""
        for square in all_squares():
            self._compute_offset(square)

    def _compute_offset(self, square: Square) -> None:
        """Compute the offset of one square in the selected model from its color and baseline;
        a square whose color or baseline has no values in the model gets none."""
        model_name = self._color_model
        color, baseline = self._oklch_by_square[square], self._baseline_by_square[square]
        if not (_has_values(color, model_name) and _has_values(baseline, model_name)):
            self._offset_by_square.pop(square, None)
            return
        offset = [value - base for value, base in zip(_values(color, model_name),
                                                      _values(baseline, model_name))]
        if COLOR_MODELS[model_name].has_hue:
            offset[0] = _hue_difference(offset[0], 0)
        self._offset_by_square[square] = offset

    # ------------------------------------------------------------ properties
    @property
    def color_model(self) -> str:
        """Name of the color model (a key of COLOR_MODELS) used to show and edit the colors."""
        return self._color_model

    @color_model.setter
    def color_model(self, color_model: str) -> None:
        """Set the color model; raises ValueError for an unknown name.

        The colors and baselines are stored in OKLCH, so only the offsets are computed again."""
        if color_model not in COLOR_MODELS:
            raise ValueError(f'Unknown color model: {color_model}')
        self._color_model = color_model
        self._compute_offsets()

    @property
    def dirty(self) -> bool:
        """True when there are unsaved changes."""
        return self._dirty

    # ------------------------------------------------------------ colors of one square
    def oklch(self, row: str, col: int) -> Triplet:
        """The stored OKLCH color (lightness 0..1, chroma, hue degrees) of a square."""
        return self._oklch_by_square[row, col]

    def baseline_oklch(self, row: str, col: int) -> Triplet:
        """The stored OKLCH baseline color (lightness 0..1, chroma, hue degrees) of a square."""
        return self._baseline_by_square[row, col]

    def set_oklch(self, row: str, col: int, oklch: Triplet) -> None:
        """Store a new OKLCH color (lightness 0..1, chroma, hue degrees) for a square; the
        baseline stays and the offset is computed again."""
        self._oklch_by_square[row, col] = _rounded(oklch)
        self._compute_offset((row, col))
        self._dirty = True

    def rgb(self, row: str, col: int) -> RGB | None:
        """sRGB 0..1, or None when outside the sRGB gamut."""
        lightness, chroma, hue = self.oklch(row, col)
        return oklch_to_rgb(lightness, chroma, hue)

    def mapped_rgb(self, row: str, col: int) -> RGB:
        """sRGB 0..1, brought into gamut by lowering chroma if needed (see USE_GAMUT_MAPPING)."""
        return gamut_map_oklch(*self.oklch(row, col))

    def hex(self, row: str, col: int) -> str | None:
        """Hex code, or None when outside the sRGB gamut."""
        rgb = self.rgb(row, col)
        return None if rgb is None else to_hex(rgb)

    def mapped_hex(self, row: str, col: int) -> str:
        """Hex code, brought into gamut by lowering chroma if needed."""
        return to_hex(self.mapped_rgb(row, col))

    def in_gamut(self, row: str, col: int) -> bool:
        """True when the square's color is inside sRGB."""
        return self.rgb(row, col) is not None

    def num_out_of_gamut(self) -> int:
        """The number of squares whose color is outside sRGB."""
        return sum(not self.in_gamut(row, col) for row, col in all_squares())

    # ------------------------------------------------------------ channel values in a color model
    def has_channel_values(self, row: str, col: int, color_model: str) -> bool:
        """True when the square's color can be shown and edited in the given color model."""
        return _has_values(self.oklch(row, col), color_model)

    def channel_values(self, row: str, col: int, color_model: str) -> Triplet:
        """The channel values of a square's color in the given color model, in the order of its
        channels. Raises ValueError when has_channel_values() is False; see _values()."""
        return _values(self.oklch(row, col), color_model)

    def has_baseline_values(self, row: str, col: int) -> bool:
        """True when the square's baseline can be shown and edited in the selected model."""
        return _has_values(self.baseline_oklch(row, col), self._color_model)

    def baseline_values(self, row: str, col: int) -> Triplet:
        """The channel values of a square's baseline in the selected model. Raises ValueError
        when has_baseline_values() is False."""
        return _values(self.baseline_oklch(row, col), self._color_model)

    def has_offset(self, row: str, col: int) -> bool:
        """True when the square has an offset in the selected model: its color and baseline both
        have values in it (see has_channel_values). Squares outside sRGB have none, except in
        OKLCH and Munsell."""
        return (row, col) in self._offset_by_square

    def offset(self, row: str, col: int) -> Triplet:
        """The offset of a square in the selected model: color - baseline per channel, with hue
        differences in -180..180, unless the color is clipped (see set_offset). Raises
        ValueError when has_offset() is False."""
        if not self.has_offset(row, col):
            raise ValueError(f'{row} {col + 1} has no offset in {self._color_model}')
        first, second, third = self._offset_by_square[row, col]
        return first, second, third

    def set_channel_values(self, row: str, col: int, values: Triplet) -> None:
        """Store a square's color, given as channel values in the selected model, as OKLCH."""
        self.set_oklch(row, col, _oklch_from_values(values, self._color_model,
                                                    self.oklch(row, col)[2]))

    def set_channel(self, squares: list[Square], channel_index: int, value: float) -> None:
        """Set one channel (0 = hue, except in RGB) of the colors of the given squares to
        `value`, in the selected model (the absolute sliders). The offset changes along, the
        baseline stays. Squares that have no values in this model (see has_channel_values) are
        left unchanged."""
        model = COLOR_MODELS[self._color_model]
        for row, col in squares:
            if not self.has_channel_values(row, col, self._color_model):
                continue
            old_offset = list(self._offset_by_square.get((row, col), []))
            values = list(self.channel_values(row, col, self._color_model))
            values[channel_index] = value
            self.set_channel_values(row, col, tuple(values))
            if old_offset and self.has_offset(row, col):
                # Only this channel's offset changes; the others keep the value they had, also
                # when it is clipped (computing them again from the colors would lose that).
                offset_value = value - self.baseline_values(row, col)[channel_index]
                if model.has_hue and channel_index == 0:
                    offset_value = _hue_difference(offset_value, 0)
                old_offset[channel_index] = offset_value
                self._offset_by_square[row, col] = old_offset

    def set_grid_channel(self, squares: list[Square], channel_index: int, value: float) -> None:
        """Set one channel of the baselines of the given squares to `value`, in the selected model
        (the grid sliders). Each square keeps its offset, so its color moves along. Squares
        without an offset (see has_offset) are left unchanged."""
        for row, col in squares:
            if not self.has_offset(row, col):
                continue
            values = list(self.baseline_values(row, col))
            values[channel_index] = value
            self._baseline_by_square[row, col] = _rounded(_oklch_from_values(
                tuple(values), self._color_model, self.baseline_oklch(row, col)[2]))
            self._apply_offset((row, col))

    def set_offset(self, row: str, col: int, channel_index: int, value: float) -> None:
        """Set one channel of a square's offset, in the selected model (the offset sliders). The
        color becomes baseline + offset; where that lies beyond a slider range it is clipped to
        the range (hues wrap around), while the offset keeps the value that was set. Does nothing
        for a square without an offset (see has_offset)."""
        if not self.has_offset(row, col):
            return
        self._offset_by_square[row, col][channel_index] = value
        self._apply_offset((row, col))

    def _color_values(self, baseline: Triplet, offset: list[float]) -> list[float]:
        """baseline + offset in the selected model, with the hue wrapped to 0..360 and the other
        channels clipped to their slider ranges."""
        model = COLOR_MODELS[self._color_model]
        values = [base + delta for base, delta in zip(baseline, offset)]
        for index, channel in enumerate(model.channels):
            if model.has_hue and index == 0:
                values[index] %= 360
            else:
                values[index] = min(max(values[index], channel.minimum), channel.maximum)
        return values

    def _apply_offset(self, square: Square) -> None:
        """Set a square's color to baseline + offset (see _color_values); the offset stays."""
        offset = self._offset_by_square[square]
        values = self._color_values(self.baseline_values(*square), offset)
        self._oklch_by_square[square] = _rounded(_oklch_from_values(
            tuple(values), self._color_model, self._oklch_by_square[square][2]))
        self._dirty = True

    # ------------------------------------------------------------ gradients
    def absolute_gradient(self, square: Square, channel_index: int) -> Gradient:
        """The background of an absolute slider: the square's color along one channel of the
        selected model. A band is hatched (hex None) where that color is outside sRGB, which
        only happens in OKLCH and Munsell. A square without values in the model is all
        hatched."""
        if not self.has_channel_values(*square, self._color_model):
            return _all_hatched()
        model = COLOR_MODELS[self._color_model]
        values = list(self.channel_values(*square, self._color_model))
        bands = []
        for step, value in enumerate(_step_values(model.channels[channel_index])):
            values[channel_index] = value
            rgb = model.to_rgb(*values)
            bands.append(_band(step, None if rgb is None else to_hex(rgb)))
        return bands

    def grid_gradient(self, drawn_square: Square, edited_squares: list[Square],
                      channel_index: int) -> Gradient:
        """The background of a grid slider: the baseline of `drawn_square` along one channel of
        the selected model. `edited_squares` are the squares of the slider's column or row; a
        band is hatched (hex None) where setting the channel would put the baseline of any of
        them outside sRGB, which only happens in OKLCH and Munsell.

        Why `drawn_square` (the square in the selected row for a column slider, and in the
        selected column for a row slider): a grid slider changes the baselines of a whole column
        or row, which differ in their other channels, but its bar can show only one color per
        band. Squares without an offset are not changed by the slider, so they are left out; a
        `drawn_square` whose baseline has no values in the model gives an all-hatched bar."""
        if not self.has_baseline_values(*drawn_square):
            return _all_hatched()
        model = COLOR_MODELS[self._color_model]
        baselines = [list(self.baseline_values(*square))
                     for square in edited_squares if self.has_offset(*square)]
        drawn = list(self.baseline_values(*drawn_square))
        bands = []
        for step, value in enumerate(_step_values(model.channels[channel_index])):
            all_in_gamut = True
            for values in baselines:
                values[channel_index] = value
                if model.to_rgb(*values) is None:
                    all_in_gamut = False
                    break
            drawn[channel_index] = value
            rgb = model.to_rgb(*drawn) if all_in_gamut else None
            bands.append(_band(step, None if rgb is None else to_hex(rgb)))
        return bands

    def offset_gradient(self, square: Square, channel_index: int) -> Gradient:
        """The background of an offset slider: the square's color (baseline + offset) along one
        channel of the offset (see ColorModel.offset_channels).

        A band is marked as clipped where baseline + offset lies beyond the channel's slider
        range, so that the color would be clipped. Otherwise it is hatched (hex None) where the
        color is outside sRGB, which only happens in OKLCH and Munsell. The other channels are
        clipped as in the color itself. A square without an offset is all hatched."""
        if not self.has_offset(*square):
            return _all_hatched()
        model = COLOR_MODELS[self._color_model]
        channel = model.channels[channel_index]
        baseline = self.baseline_values(*square)
        offset = list(self._offset_by_square[square])
        is_hue = model.has_hue and channel_index == 0
        bands = []
        for step, delta in enumerate(_step_values(model.offset_channels()[channel_index])):
            unclipped = baseline[channel_index] + delta
            if not is_hue and not channel.minimum <= unclipped <= channel.maximum:
                bands.append(_band(step, None, clipped=True))
                continue
            offset[channel_index] = delta
            rgb = model.to_rgb(*self._color_values(baseline, offset))
            bands.append(_band(step, None if rgb is None else to_hex(rgb)))
        return bands

    # ------------------------------------------------------------ saving
    def to_toml(self) -> str:
        """The palette as TOML text, with comments; see save()."""
        document = tomlkit.document()
        document.add(tomlkit.comment('State of the palette editor (thirty-colors.py).'))
        document.add(tomlkit.comment('Only selected_color_model, [oklch] and [baseline] are read '
                                     'back; [offset], [hex] and'))
        document.add(tomlkit.comment('[out_of_gamut] are written for convenience.'))
        document.add(tomlkit.nl())
        document.add('selected_color_model', self._color_model)
        document['selected_color_model'].comment(', '.join(COLOR_MODELS))

        def per_row_table(comment: str, func: Callable[[str, int], Any],
                          multiline: bool) -> tomlkit.items.Table:
            """A table with, per row, an array of func(row, col) for all columns. The comment
            may have several lines."""
            table = tomlkit.table()
            for line in comment.split('\n'):
                table.add(tomlkit.comment(line))
            for row in ROW_NAMES:
                array = tomlkit.array()
                array.extend(func(row, col) for col in range(NUM_COLUMNS))
                table.add(row, array.multiline(multiline))
            return table

        document.add('oklch', per_row_table(
            'Per row, the color of each column: [lightness (0..1), chroma, hue (degrees)]',
            lambda row, col: list(self.oklch(row, col)), multiline=True))
        document.add('baseline', per_row_table(
            'Per row, the baseline color (set by the grid sliders) of each column, in OKLCH like\n'
            '[oklch]. The grid sliders work in the selected color model, where one value per\n'
            'slider gives each square of its column or row a different OKLCH color, so the\n'
            'baselines are stored per square. In OKLCH, switching models changes nothing here.',
            lambda row, col: list(self.baseline_oklch(row, col)), multiline=True))
        document.add('offset', per_row_table(
            'Per row, the offset of each column: [oklch] - [baseline], as [lightness, chroma,\n'
            'hue (-180..180)]',
            self._oklch_offset, multiline=True))
        if color_models.USE_GAMUT_MAPPING:
            document.add('hex', per_row_table(
                'sRGB; colors outside sRGB are brought into gamut by reducing chroma',
                self.mapped_hex, multiline=False))
        else:
            document.add('hex', per_row_table(
                'sRGB; an empty string for colors outside sRGB',
                lambda row, col: self.hex(row, col) or '', multiline=False))
        document.add('out_of_gamut', per_row_table(
            'True where the OKLCH color is outside sRGB',
            lambda row, col: not self.in_gamut(row, col), multiline=False))
        return tomlkit.dumps(document)

    def _oklch_offset(self, row: str, col: int) -> list[float]:
        """The color minus the baseline in OKLCH: [lightness, chroma, hue (-180..180)]."""
        lightness, chroma, hue = self.oklch(row, col)
        base_lightness, base_chroma, base_hue = self.baseline_oklch(row, col)
        return [round(lightness - base_lightness, 6), round(chroma - base_chroma, 6),
                round(_hue_difference(hue, base_hue), 6)]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Create a palette from the parsed contents of a state file written by save().

        Only 'oklch', 'baseline' and 'selected_color_model' are read. Without 'baseline' (files
        written before baselines existed), the baselines are averages of the colors."""

        def per_square(table_name: str) -> dict[Square, Triplet]:
            """The OKLCH triplets of a per-row table."""
            rows = data[table_name]
            bad_rows = [row for row in ROW_NAMES if len(rows.get(row, [])) != NUM_COLUMNS]
            if bad_rows:
                raise ValueError(f'State file needs {NUM_COLUMNS} colors in [{table_name}] for '
                                 f'row(s): {", ".join(bad_rows)}')
            return {(row, col): tuple(rows[row][col]) for row, col in all_squares()}

        baseline_by_square = per_square('baseline') if 'baseline' in data else None
        return cls(per_square('oklch'), data.get('selected_color_model', 'OKLCH'),
                   baseline_by_square)

    def save(self, path: Path | str) -> None:
        """Write the palette to a TOML file and mark it as saved.

        The OKLCH colors and baselines (per row) and the selected color model are the reference
        values; the offsets, hex codes and out-of-gamut flags are only written for convenience
        and are not read back."""
        Path(path).write_text(self.to_toml())
        self._dirty = False

    @classmethod
    def load(cls, path: Path | str) -> Self:
        """Read a palette from a TOML file written by save()."""
        return cls.from_dict(tomllib.loads(Path(path).read_text()))

    def replace_with(self, other: 'Palette') -> None:
        """Take over the colors, baselines and color model of another palette (used by Load)."""
        self._oklch_by_square = dict(other._oklch_by_square)
        self._baseline_by_square = dict(other._baseline_by_square)
        self._color_model = other._color_model
        self._compute_offsets()
        self._dirty = False
