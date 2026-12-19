"""Palette state and editing logic, independent of the user interface.

Every square is stored as OKLCH [L (0..1), C, H (degrees)]. The color model (HSL, HSV, OKLCH)
only changes how values are shown and edited, so switching models never changes a color.
"""
import json
from pathlib import Path

from color_models import MODELS, gamut_map_oklch, oklch_to_rgb, rgb_to_oklch, to_hex

ROWS = ('Pastel', 'Vivid', 'Earth')
NCOL = 9


def _key(row, col):
    return f'{row},{col}'


class Palette:
    def __init__(self, colors=None, model='OKLCH'):
        if model not in MODELS:
            raise ValueError(f'Unknown color model: {model}')
        self.model = model
        # Neutral placeholders only (evenly spaced hues, one L and C) -- tune them yourself.
        self.colors = colors or {_key(r, c): [0.6, 0.1, c * 360 / NCOL] for r in ROWS for c in range(NCOL)}
        self.dirty = False  # True when there are unsaved changes

    # ------------------------------------------------------------ squares
    @staticmethod
    def squares(row=None, col=None):
        """All squares, or those of one row and/or one column, as (row, col) tuples."""
        return [(r, c) for r in ROWS for c in range(NCOL)
                if (row is None or r == row) and (col is None or c == col)]

    def oklch(self, r, c):
        return tuple(self.colors[_key(r, c)])

    def rgb(self, r, c):
        """sRGB 0..1, or None when outside the sRGB gamut."""
        L, C, H = self.oklch(r, c)
        return oklch_to_rgb(H, C, L * 100)

    def mapped_rgb(self, r, c):
        """sRGB 0..1, brought into gamut by lowering chroma if needed."""
        return gamut_map_oklch(*self.oklch(r, c))

    def hex(self, r, c):
        """Hex code, or None when outside the sRGB gamut."""
        return to_hex(self.rgb(r, c))

    def mapped_hex(self, r, c):
        return to_hex(self.mapped_rgb(r, c))

    def in_gamut(self, r, c):
        return self.rgb(r, c) is not None

    # ------------------------------------------------------------ values in the current model
    def values(self, r, c, model=None):
        """(hue, a, b) of a square in `model` (default: the current model)."""
        model = model or self.model
        L, C, H = self.oklch(r, c)
        if model == 'OKLCH':
            return (H, C, L * 100)
        return MODELS[model]['frm'](*self.mapped_rgb(r, c))

    def set_values(self, r, c, v):
        """Store (hue, a, b), given in the current model, as OKLCH."""
        old = self.oklch(r, c)
        if self.model == 'OKLCH':
            H, C, L = v
            new = [L / 100, C, H % 360]
        else:
            L, C, H = rgb_to_oklch(*MODELS[self.model]['to'](*v))
            new = [L, C, H if C > 1e-4 else old[2]]  # greys have no hue: keep the old one
        self.colors[_key(r, c)] = [round(x, 6) for x in new]
        self.dirty = True

    def set_channel(self, squares, i, val):
        """Set channel i (0 = hue) of the given squares to val. Returns the number of squares that
        were outside sRGB and were brought into gamut because the model is not OKLCH."""
        clipped = 0
        if self.model != 'OKLCH':
            clipped = sum(not self.in_gamut(r, c) for r, c in squares)
        for r, c in squares:
            v = list(self.values(r, c))
            v[i] = val
            self.set_values(r, c, v)
        return clipped

    # ------------------------------------------------------------ gradients
    def gradient(self, base, squares, i, steps=48):
        """Colors along channel i, for drawing a slider background.

        `base` is the square whose color is drawn; `squares` are all squares the slider changes.
        A step is None when setting channel i to that value would put *any* of `squares` outside
        sRGB. Returns a list of (start, end, hex or None) with start/end in 0..1.
        """
        m = MODELS[self.model]
        _, lo, hi, _ = m['ch'][i]
        bases = {sq: list(self.values(*sq)) for sq in set(squares) | {base}}
        out = []
        for k in range(steps):
            val = lo + (hi - lo) * (k + 0.5) / steps
            ok = True
            for sq in squares:
                v = bases[sq][:]
                v[i] = val
                if m['to'](*v) is None:
                    ok = False
                    break
            v = bases[base][:]
            v[i] = val
            out.append((k / steps, (k + 1) / steps, to_hex(m['to'](*v)) if ok else None))
        return out

    # ------------------------------------------------------------ saving
    def to_dict(self):
        return {
            'model': self.model,
            'colors': self.colors,  # OKLCH [L 0..1, C, H degrees], the reference values
            'hex': {r: [self.mapped_hex(r, c) for c in range(NCOL)] for r in ROWS},
            'out_of_gamut': [_key(r, c) for r, c in self.squares() if not self.in_gamut(r, c)],
        }

    @classmethod
    def from_dict(cls, data):
        colors = data['colors']
        missing = [_key(r, c) for r in ROWS for c in range(NCOL) if _key(r, c) not in colors]
        if missing:
            raise ValueError(f'Palette file is missing squares: {", ".join(missing)}')
        return cls({k: list(colors[k]) for k in colors}, data.get('model', 'OKLCH'))

    def save(self, path):
        Path(path).write_text(json.dumps(self.to_dict(), indent=2))
        self.dirty = False

    @classmethod
    def load(cls, path):
        return cls.from_dict(json.loads(Path(path).read_text()))

    def replace_with(self, other):
        """Take over the colors and model of another palette (used by Load)."""
        self.colors, self.model, self.dirty = other.colors, other.model, False
