# Palette editor

A local app for building a palette of colors for plots. The palette has three rows (Pastel, Vivid
and Earth) of 9 colors each. Neutral colors are left out for now.

The goal is a palette that lies entirely inside sRGB. The app reports colors outside sRGB, but it
never maps or clips them for you.

## Running

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.13 and the dependencies itself.

```
uv run thirty-colors.py
```

This opens the editor at http://localhost:8080.

## Using the editor

- **Color model:** choose the model the sliders work in: OKLCH, Okhsl, Okhsv, OkHWB, Munsell, HSL,
  HSV, HWB or RGB. Switching models never changes a color. Colors are stored in OKLCH.
- **Grid sliders:** one hue slider above each column, and two sliders next to each row for the other
  two channels. Together they set the baseline of every square.
- **Offset sliders:** the difference between the selected square and its baseline.
  Color = baseline + offset. "Reset offsets" sets all offsets to zero.
- **Absolute sliders:** set the color of the selected square directly. Its offset changes along.
- **Names:** click a square and type its name in the info panel. Each square shows its name and its
  values in the selected model. "Show names" hides them.
- **Info panel:** the selected color in every color model, and its hex code.
- **Outside sRGB:** such squares are hatched, and a count at the top shows how many there are.
  Only OKLCH and Munsell can make colors outside sRGB.
- **Example plots:** line and scatter plots on a dark and a light background. The checkboxes above
  them choose which rows are shown.
- **Save / Load:** writes or reads `state.toml`.

## State file

`state.toml` holds the palette. Only its `[state]` section is read back: the color model, the rows
in the plots, the names, and the baselines and offsets in OKLCH. The `[derived]` section (absolute
colors, hex codes and out-of-gamut flags) is written for convenience and ignored when loading.

## Files

- `thirty-colors.py`: the user interface (NiceGUI)
- `palette.py`: palette state, editing, and reading and writing `state.toml`
- `color_models.py`: color conversions (ColorAide) and the color models
- `tests/`: tests for `palette.py` and `color_models.py`

## Tests

```
uv run pytest
```
