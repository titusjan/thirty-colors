# Palette editor

A local NiceGUI app for building a palette of 30 colors for plots. It now has 27 squares: the rows
Pastel, Vivid and Earth, with 9 columns each. Neutral colors are left out for now.

Pepijn picks the colors. Don't suggest color values, and don't change `state.toml`: it holds the
actual palette.

## Commands

- Run the app: `uv run thirty-colors.py` (opens http://localhost:8080)
- Run the tests: `uv run pytest`
- Add a package: `uv add <package>`, with a minimum version (`>=`) in `pyproject.toml`

## Git

Don't commit unless Pepijn asks for it. Never push.

## Files

- `color_models.py`: color conversions with ColorAide, and the definitions of the color models
- `palette.py`: palette state, editing logic, and reading and writing `state.toml`; no UI code
- `thirty-colors.py`: the user interface
- `tests/`: tests for `color_models.py` and `palette.py`; the user interface has no tests

## Design decisions

### Colors and gamut

- Colors are stored in OKLCH. The selected color model only determines how they are shown and
  edited, so switching models never changes a color.
- The final palette must lie entirely inside sRGB. The app doesn't map or clip a stored color that
  is outside sRGB; it only reports it (hatched square, "outside sRGB" in the info panel, a count at
  the top, gray dotted lines and open circles in the plots).
- Only OKLCH and Munsell can make colors outside sRGB. The other models are clipped to sRGB, which
  only removes tiny overshoots of Okhsl, Okhsv and OkHWB.
- The gamut mapping code stays available behind `USE_GAMUT_MAPPING = False` in `color_models.py`.
  It reduces only the OKLCH chroma (`jnd=0`).

### Sliders

- Grid sliders set the baselines: one hue per column and the other two channels per row.
- Offset sliders set the difference between the selected square and its baseline.
  Color = baseline + offset, clipped to the slider ranges.
- Absolute sliders set the color of the selected square directly; its offset changes along.
- Grid values are kept in the selected model. Switching models converts them by averaging, which is
  inexact; the offsets absorb the difference.
- RGB has no hue, so it has only the absolute sliders.
- The bar of a grid slider is drawn with the square in the selected row or column, not an average.
- An offset beyond its slider's range is allowed and shown in orange.

### User interface

- Slider edits are queued and only the latest is applied. Gradient bars and plots are redrawn once
  the values stop changing. This keeps dragging smooth.
- Text next to the sliders has a fixed width, so the sliders never move.
- Avoid `ui.notify` for warnings. Tell Pepijn if you do use it for one.
- Every color has a name, edited in the info panel in place of a title. It starts as, for example,
  "Vivid 1". Each square shows its name (at most two lines, "Show names") at the left and its
  values in the selected model (one line per channel, "Show HWB" etc., off by default) at the
  right. Hiding the values leaves room for the names in a narrow window.
- Column 1 is repeated after column 9 (dashed border), because hue is circular: this puts column 9
  next to column 1. Clicking the copy selects column 1.
- "Show distances" writes the distance between neighboring squares (left/right, column 9 to the
  copy of column 1, and between rows) in the gaps of the grid, which then get wider. The distance
  is ΔE OK (Euclidean in OKLab), shown × 100 with one decimal. Pepijn chose ΔE OK over CAM16-LCD
  because the app already works with OKLab-based models.

### State file

- `[state]` in `state.toml` is read back when loading: the color model, the rows in the plots, the
  names, whether names, values and distances are shown, and the baselines and offsets in OKLCH.
  Missing names get the default ones.
- `[derived]` is only written, never read: the absolute colors, hex codes and out-of-gamut flags.
- Older layouts of the file are not supported.

## Code style

- Maximum line length: 100 characters.
- Descriptive names. No single-character variables outside comprehensions, unless obvious, such as
  `r`, `g`, `b`.
- Lowercase variable names; capitals only for constants.
- Type hints everywhere, and a docstring of at least one sentence on every non-private function.
- No public class members, except in dataclasses. Use private members, with a property getter or
  setter where needed.
- Avoid `None` as a parameter or return value. Where it is needed, explain it in the docstring.
