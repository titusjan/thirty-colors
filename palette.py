"""Palette state and editing logic, independent of the user interface.

Every square is stored as OKLCH [lightness (0..1), chroma, hue (degrees)]. The color model (HSL,
HSV, OKLCH) only changes how values are shown and edited, so switching models never changes a color.
"""
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

import tomlkit
import tomlkit.items

import color_models
from color_models import COLOR_MODELS, RGB, Triplet, gamut_map_oklch, oklch_to_rgb, to_hex

ROW_NAMES = ('Pastel', 'Vivid', 'Earth')
NUM_COLUMNS = 9
# A color with an OKLCH chroma up to this is treated as a grey: it keeps the hue it had (see
# Palette.set_channel_values), because the other color models give greys no hue.
GREY_CHROMA = 1e-4

type Square = tuple[str, int]  # (row name, column index 0..NUM_COLUMNS-1)
# Slider background: (start 0..1, end 0..1, hex code or None when out of gamut) per step
type Gradient = list[tuple[float, float, str | None]]


def all_squares() -> list[Square]:
    """All squares, row by row."""
    return [(row, col) for row in ROW_NAMES for col in range(NUM_COLUMNS)]


def squares_in_row(row: str) -> list[Square]:
    """The squares of one row, from left to right."""
    return [(row, col) for col in range(NUM_COLUMNS)]


def squares_in_column(col: int) -> list[Square]:
    """The squares of one column, from top to bottom."""
    return [(row, col) for row in ROW_NAMES]


class Palette:
    """The colors of all squares (stored as OKLCH) plus the color model used to edit them."""

    def __init__(self, oklch_by_square: dict[Square, Triplet], color_model: str = 'OKLCH'):
        missing = [f'{row} {col + 1}' for row, col in all_squares()
                   if (row, col) not in oklch_by_square]
        if missing:
            raise ValueError(f'No color for square(s): {", ".join(missing)}')
        self._oklch_by_square = {square: tuple(oklch_by_square[square]) for square in all_squares()}
        self._color_model = 'OKLCH'
        self.color_model = color_model  # the setter checks the name
        self._dirty = False

    @classmethod
    def with_placeholder_colors(cls) -> Self:
        """A palette with neutral placeholders (evenly spaced hues, one lightness and chroma)."""
        return cls({(row, col): (0.6, 0.1, col * 360 / NUM_COLUMNS) for row, col in all_squares()})

    # ------------------------------------------------------------ properties
    @property
    def color_model(self) -> str:
        """Name of the color model (a key of COLOR_MODELS) used to show and edit the colors."""
        return self._color_model

    @color_model.setter
    def color_model(self, color_model: str) -> None:
        """Set the color model; raises ValueError for an unknown name."""
        if color_model not in COLOR_MODELS:
            raise ValueError(f'Unknown color model: {color_model}')
        self._color_model = color_model  # colors are stored in OKLCH, so nothing is converted

    @property
    def dirty(self) -> bool:
        """True when there are unsaved changes."""
        return self._dirty

    # ------------------------------------------------------------ colors of one square
    def oklch(self, row: str, col: int) -> Triplet:
        """The stored OKLCH color (lightness 0..1, chroma, hue degrees) of a square."""
        return self._oklch_by_square[row, col]

    def set_oklch(self, row: str, col: int, oklch: Triplet) -> None:
        """Store a new OKLCH color (lightness 0..1, chroma, hue degrees) for a square."""
        lightness, chroma, hue = oklch
        self._oklch_by_square[row, col] = (round(lightness, 6), round(chroma, 6),
                                           round(hue % 360, 6))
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
        """True when the square can be shown and edited in the given color model.

        OKLCH can show every color, and with USE_GAMUT_MAPPING every model can. Otherwise a color
        outside sRGB is only shown in the models whose sliders can make it (see
        ColorModel.can_reach): in practice Munsell, and OKLCH for the rest."""
        if color_model == 'OKLCH' or color_models.USE_GAMUT_MAPPING or self.in_gamut(row, col):
            return True
        return COLOR_MODELS[color_model].can_reach(*self.oklch(row, col))

    def channel_values(self, row: str, col: int, color_model: str) -> Triplet:
        """The channel values of a square in the given color model, in the order of its channels.

        Raises ValueError when has_channel_values() is False. With USE_GAMUT_MAPPING, colors
        outside sRGB are first brought into gamut by lowering chroma, for all models except
        OKLCH. A grey (see GREY_CHROMA) gets the hue that its stored OKLCH hue has in the model
        (see ColorModel.grey_hue_from_oklch); otherwise it would always get hue 0."""
        lightness, chroma, hue = self.oklch(row, col)
        if color_model == 'OKLCH':
            return hue, chroma, lightness * 100
        if not self.has_channel_values(row, col, color_model):
            raise ValueError(f'{row} {col + 1} is outside sRGB, so it has no {color_model} values')
        model = COLOR_MODELS[color_model]
        if color_models.USE_GAMUT_MAPPING or self.in_gamut(row, col):
            values = model.from_rgb(*self.mapped_rgb(row, col))
        else:
            values = model.from_oklch(lightness, chroma, hue)
        if model.has_hue and chroma <= GREY_CHROMA:
            return model.grey_hue_from_oklch(hue, lightness), values[1], values[2]
        return values

    def set_channel_values(self, row: str, col: int, values: Triplet) -> None:
        """Store channel values, given in the current color model, as OKLCH.

        For a grey (see GREY_CHROMA), the hue channel is converted to the OKLCH hue that has this
        hue in the model (see ColorModel.grey_hue_to_oklch), and stored, so the grey keeps it
        when its saturation is raised again. In RGB, which has no hue, a grey keeps its old
        hue."""
        if self._color_model == 'OKLCH':
            hue, chroma, lightness_percent = values
            self.set_oklch(row, col, (lightness_percent / 100, chroma, hue))
            return
        model = COLOR_MODELS[self._color_model]
        lightness, chroma, hue = model.to_oklch(*values)
        if chroma <= GREY_CHROMA:
            if model.has_hue:
                hue = model.grey_hue_to_oklch(values[0], lightness)
            else:
                hue = self.oklch(row, col)[2]
        self.set_oklch(row, col, (lightness, chroma, hue))

    def set_channel(self, squares: list[Square], channel_index: int, value: float) -> None:
        """Set one channel (0 = hue, except in RGB) of the given squares to `value`, in the current
        color model. Squares that have no values in this model (see has_channel_values) are left
        unchanged."""
        for row, col in squares:
            if not self.has_channel_values(row, col, self._color_model):
                continue
            values = list(self.channel_values(row, col, self._color_model))
            values[channel_index] = value
            self.set_channel_values(row, col, tuple(values))

    # ------------------------------------------------------------ gradients
    def gradient(self, drawn_square: Square, edited_squares: list[Square], channel_index: int,
                 num_steps: int = 48) -> Gradient:
        """Colors along one channel of the current color model, for drawing a slider background.

        `drawn_square` is the square whose color is drawn; `edited_squares` are all squares the
        slider changes. A step's hex is None when setting the channel to that value would put
        `drawn_square` or *any* of `edited_squares` outside sRGB. Squares without values in this
        model (see has_channel_values) are not changed by the slider, so they are left out; when
        `drawn_square` is one of them, every step is None.
        """
        model = COLOR_MODELS[self._color_model]
        channel = model.channels[channel_index]
        if not self.has_channel_values(*drawn_square, self._color_model):
            return [(step / num_steps, (step + 1) / num_steps, None) for step in range(num_steps)]
        edited_squares = [square for square in edited_squares
                          if self.has_channel_values(*square, self._color_model)]
        values_by_square = {square: list(self.channel_values(*square, self._color_model))
                            for square in set(edited_squares) | {drawn_square}}
        steps = []
        for step in range(num_steps):
            value = channel.minimum + (channel.maximum - channel.minimum) * (step + 0.5) / num_steps
            all_in_gamut = True
            for square in edited_squares:
                values = values_by_square[square][:]
                values[channel_index] = value
                if model.to_rgb(*values) is None:
                    all_in_gamut = False
                    break
            values = values_by_square[drawn_square][:]
            values[channel_index] = value
            rgb = model.to_rgb(*values) if all_in_gamut else None
            hex_code = None if rgb is None else to_hex(rgb)
            steps.append((step / num_steps, (step + 1) / num_steps, hex_code))
        return steps

    # ------------------------------------------------------------ saving
    def to_toml(self) -> str:
        """The palette as TOML text, with comments; see save()."""
        document = tomlkit.document()
        document.add(tomlkit.comment('State of the palette editor (thirty-colors.py).'))
        document.add(tomlkit.comment('Only selected_color_model and [oklch] are read back; '
                                     '[hex] and [out_of_gamut]'))
        document.add(tomlkit.comment('are written for convenience.'))
        document.add(tomlkit.nl())
        document.add('selected_color_model', self._color_model)
        document['selected_color_model'].comment(', '.join(COLOR_MODELS))

        def per_row_table(comment: str, func: Callable[[str, int], Any],
                          multiline: bool) -> tomlkit.items.Table:
            """A table with, per row, an array of func(row, col) for all columns."""
            table = tomlkit.table()
            table.add(tomlkit.comment(comment))
            for row in ROW_NAMES:
                array = tomlkit.array()
                array.extend(func(row, col) for col in range(NUM_COLUMNS))
                table.add(row, array.multiline(multiline))
            return table

        document.add('oklch', per_row_table(
            'Per row, the color of each column: [lightness (0..1), chroma, hue (degrees)]',
            lambda row, col: list(self.oklch(row, col)), multiline=True))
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

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Create a palette from the parsed contents of a state file written by save().

        Only 'oklch' and 'selected_color_model' are read."""
        oklch_rows = data['oklch']
        bad_rows = [row for row in ROW_NAMES if len(oklch_rows.get(row, [])) != NUM_COLUMNS]
        if bad_rows:
            raise ValueError(f'State file needs {NUM_COLUMNS} colors for row(s): '
                             f'{", ".join(bad_rows)}')
        oklch_by_square = {(row, col): tuple(oklch_rows[row][col]) for row, col in all_squares()}
        return cls(oklch_by_square, data.get('selected_color_model', 'OKLCH'))

    def save(self, path: Path | str) -> None:
        """Write the palette to a TOML file and mark it as saved.

        The OKLCH colors (per row) and the selected color model are the reference values; the
        hex codes and out-of-gamut flags are only written for convenience and are not read back.
        """
        Path(path).write_text(self.to_toml())
        self._dirty = False

    @classmethod
    def load(cls, path: Path | str) -> Self:
        """Read a palette from a TOML file written by save()."""
        return cls.from_dict(tomllib.loads(Path(path).read_text()))

    def replace_with(self, other: 'Palette') -> None:
        """Take over the colors and color model of another palette (used by Load)."""
        self._oklch_by_square = dict(other._oklch_by_square)
        self._color_model = other._color_model
        self._dirty = False
