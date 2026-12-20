"""Palette state and editing logic, independent of the user interface.

Every square is stored as OKLCH [L (0..1), C, H (degrees)]. The color model (HSL, HSV, OKLCH)
only changes how values are shown and edited, so switching models never changes a color.
"""
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

from color_models import COLOR_MODELS, RGB, Triplet, gamut_map_oklch, oklch_to_rgb, rgb_to_oklch, to_hex

ROW_NAMES = ('Pastel', 'Vivid', 'Earth')
NUM_COLUMNS = 9

type Square = tuple[str, int]  # (row name, column index 0..NUM_COLUMNS-1)
type Gradient = list[tuple[float, float, str | None]]  # (start 0..1, end 0..1, hex or None)


class Palette:
    """The colors of all squares (stored as OKLCH) plus the color model used to edit them."""

    def __init__(self, oklch_by_square: dict[Square, list[float]] | None = None, color_model: str = 'OKLCH'):
        if color_model not in COLOR_MODELS:
            raise ValueError(f'Unknown color model: {color_model}')
        self.color_model = color_model
        # Neutral placeholders only (evenly spaced hues, one L and C) -- tune them yourself.
        self.oklch_by_square: dict[Square, list[float]] = oklch_by_square or {
            (row, col): [0.6, 0.1, col * 360 / NUM_COLUMNS] for row in ROW_NAMES for col in range(NUM_COLUMNS)}
        self.dirty = False  # True when there are unsaved changes

    # ------------------------------------------------------------ squares
    @staticmethod
    def squares(row: str | None = None, col: int | None = None) -> list[Square]:
        """All squares, or those of one row and/or one column."""
        return [(row_name, col_index) for row_name in ROW_NAMES for col_index in range(NUM_COLUMNS)
                if (row is None or row_name == row) and (col is None or col_index == col)]

    def oklch(self, row: str, col: int) -> Triplet:
        """The stored OKLCH color (L 0..1, C, H degrees) of a square."""
        lightness, chroma, hue = self.oklch_by_square[row, col]
        return lightness, chroma, hue

    def rgb(self, row: str, col: int) -> RGB | None:
        """sRGB 0..1, or None when outside the sRGB gamut."""
        lightness, chroma, hue = self.oklch(row, col)
        return oklch_to_rgb(hue, chroma, lightness * 100)

    def mapped_rgb(self, row: str, col: int) -> RGB:
        """sRGB 0..1, brought into gamut by lowering chroma if needed."""
        return gamut_map_oklch(*self.oklch(row, col))

    def hex(self, row: str, col: int) -> str | None:
        """Hex code, or None when outside the sRGB gamut."""
        return to_hex(self.rgb(row, col))

    def mapped_hex(self, row: str, col: int) -> str:
        """Hex code, brought into gamut by lowering chroma if needed."""
        return to_hex(self.mapped_rgb(row, col))

    def in_gamut(self, row: str, col: int) -> bool:
        """True when the square's color is inside sRGB."""
        return self.rgb(row, col) is not None

    # ------------------------------------------------------------ values in the current model
    def channel_values(self, row: str, col: int, color_model: str | None = None) -> Triplet:
        """(hue, a, b) of a square in `color_model` (default: the current model)."""
        color_model = color_model or self.color_model
        lightness, chroma, hue = self.oklch(row, col)
        if color_model == 'OKLCH':
            return hue, chroma, lightness * 100
        return COLOR_MODELS[color_model].from_rgb(*self.mapped_rgb(row, col))

    def set_channel_values(self, row: str, col: int, values: Triplet) -> None:
        """Store (hue, a, b), given in the current model, as OKLCH."""
        old_hue = self.oklch(row, col)[2]
        if self.color_model == 'OKLCH':
            hue, chroma, lightness_percent = values
            new_oklch = [lightness_percent / 100, chroma, hue % 360]
        else:
            lightness, chroma, hue = rgb_to_oklch(*COLOR_MODELS[self.color_model].to_rgb(*values))
            new_oklch = [lightness, chroma, hue if chroma > 1e-4 else old_hue]  # greys have no hue: keep the old one
        self.oklch_by_square[row, col] = [round(x, 6) for x in new_oklch]
        self.dirty = True

    def set_channel(self, squares: list[Square], channel_index: int, value: float) -> int:
        """Set one channel (0 = hue) of the given squares to `value`. Returns the number of squares
        that were outside sRGB and were brought into gamut because the model is not OKLCH."""
        num_clipped = 0
        if self.color_model != 'OKLCH':
            num_clipped = sum(not self.in_gamut(row, col) for row, col in squares)
        for row, col in squares:
            values = list(self.channel_values(row, col))
            values[channel_index] = value
            self.set_channel_values(row, col, tuple(values))
        return num_clipped

    # ------------------------------------------------------------ gradients
    def gradient(self, drawn_square: Square, edited_squares: list[Square], channel_index: int,
                 num_steps: int = 48) -> Gradient:
        """Colors along one channel, for drawing a slider background.

        `drawn_square` is the square whose color is drawn; `edited_squares` are all squares the
        slider changes. A step is None when setting the channel to that value would put *any* of
        `edited_squares` outside sRGB.
        """
        model = COLOR_MODELS[self.color_model]
        channel = model.channels[channel_index]
        values_by_square = {square: list(self.channel_values(*square))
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
            hex_code = to_hex(model.to_rgb(*values)) if all_in_gamut else None
            steps.append((step / num_steps, (step + 1) / num_steps, hex_code))
        return steps

    # ------------------------------------------------------------ saving
    def to_dict(self) -> dict[str, Any]:
        """The palette as a JSON-serializable dict; see save()."""
        def per_row(func: Callable[[str, int], Any]) -> dict[str, list[Any]]:
            """func(row, col) for every square, as a list per row."""
            return {row: [func(row, col) for col in range(NUM_COLUMNS)] for row in ROW_NAMES}
        return {
            'color_model': self.color_model,
            'oklch_channels': ['lightness (0..1)', 'chroma', 'hue (degrees)'],
            'oklch': per_row(lambda row, col: self.oklch_by_square[row, col]),
            'hex_note': 'sRGB; colors outside sRGB are brought into gamut by reducing chroma',
            'hex': per_row(self.mapped_hex),
            'out_of_gamut': per_row(lambda row, col: not self.in_gamut(row, col)),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Create a palette from a dict made by to_dict(). Only 'oklch' and 'color_model' are read."""
        oklch_rows = data['oklch']
        bad_rows = [row for row in ROW_NAMES if len(oklch_rows.get(row, [])) != NUM_COLUMNS]
        if bad_rows:
            raise ValueError(f'Palette file needs {NUM_COLUMNS} colors for row(s): {", ".join(bad_rows)}')
        oklch_by_square = {(row, col): list(oklch_rows[row][col])
                           for row in ROW_NAMES for col in range(NUM_COLUMNS)}
        return cls(oklch_by_square, data.get('color_model', 'OKLCH'))

    def save(self, path: Path | str) -> None:
        """Write the palette to a JSON file and mark it as saved.

        The OKLCH colors (per row) and the color model are the reference values; the hex codes
        and out-of-gamut flags are only written for convenience and are not read back.
        """
        text = json.dumps(self.to_dict(), indent=2)
        # Put lists without nested lists/dicts (one color, one row of hex codes) on a single line.
        text = re.sub(r'\[[^\[\]{}]*\]', lambda match: ' '.join(match.group().split()), text)
        Path(path).write_text(text + '\n')
        self.dirty = False

    @classmethod
    def load(cls, path: Path | str) -> Self:
        """Read a palette from a JSON file written by save()."""
        return cls.from_dict(json.loads(Path(path).read_text()))

    def replace_with(self, other: 'Palette') -> None:
        """Take over the colors and model of another palette (used by Load)."""
        self.oklch_by_square, self.color_model, self.dirty = other.oklch_by_square, other.color_model, False
