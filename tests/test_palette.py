import json
from pathlib import Path

import pytest

from color_models import COLOR_MODELS
from palette import NUM_COLUMNS, ROW_NAMES, Palette


@pytest.fixture
def palette() -> Palette:
    """A palette where every square has a different, in-gamut color."""
    new_palette = Palette()
    for index, square in enumerate(new_palette.squares()):
        new_palette.oklch_by_square[square] = [0.45 + 0.015 * index, 0.03 + 0.001 * index, (37 * index) % 360]
    assert all(new_palette.in_gamut(*square) for square in new_palette.squares())
    return new_palette


def test_squares():
    assert len(Palette.squares()) == len(ROW_NAMES) * NUM_COLUMNS
    assert Palette.squares(row='Vivid') == [('Vivid', col) for col in range(NUM_COLUMNS)]
    assert Palette.squares(col=2) == [(row, 2) for row in ROW_NAMES]


def test_switching_model_never_changes_colors(palette):
    before = dict(palette.oklch_by_square)
    for color_model in ['HSL', 'HSV', 'OKLCH', 'HSL']:
        palette.color_model = color_model
        for row, col in palette.squares():
            palette.channel_values(row, col)
    assert palette.oklch_by_square == before
    assert not palette.dirty


@pytest.mark.parametrize('color_model', list(COLOR_MODELS))
def test_writing_back_shown_values_keeps_color(palette, color_model):
    palette.color_model = color_model
    hex_before = {square: palette.hex(*square) for square in palette.squares()}
    for square in palette.squares():
        palette.set_channel_values(*square, palette.channel_values(*square))
    assert {square: palette.hex(*square) for square in palette.squares()} == hex_before


@pytest.mark.parametrize('color_model', list(COLOR_MODELS))
def test_row_edit_changes_only_that_row(palette, color_model):
    palette.color_model = color_model
    before = dict(palette.oklch_by_square)
    palette.set_channel(palette.squares(row='Earth'), 2, 40)
    changed = {square for square in palette.oklch_by_square if palette.oklch_by_square[square] != before[square]}
    assert changed == {('Earth', col) for col in range(NUM_COLUMNS)}
    assert all(palette.channel_values('Earth', col)[2] == pytest.approx(40, abs=0.05) for col in range(NUM_COLUMNS))
    assert palette.dirty


def test_column_hue_edit(palette):
    palette.set_channel(palette.squares(col=4), 0, 123)
    assert all(palette.oklch(row, 4)[2] == pytest.approx(123) for row in ROW_NAMES)


def test_hsl_edit_of_out_of_gamut_square_is_reported(palette):
    palette.oklch_by_square['Vivid', 0] = [0.5, 0.37, 150]
    assert not palette.in_gamut('Vivid', 0)
    palette.color_model = 'HSL'
    assert palette.set_channel([('Vivid', 0), ('Vivid', 1)], 0, 200) == 1
    assert palette.in_gamut('Vivid', 0)


def test_oklch_edit_of_out_of_gamut_square_is_not_clipped(palette):
    palette.oklch_by_square['Vivid', 0] = [0.5, 0.37, 150]
    assert palette.set_channel([('Vivid', 0)], 0, 200) == 0
    assert palette.oklch('Vivid', 0)[1] == pytest.approx(0.37)


def test_grey_keeps_hue_when_edited_in_hsl(palette):
    palette.oklch_by_square['Pastel', 0] = [0.5, 0.0, 77]
    palette.color_model = 'HSL'
    palette.set_channel([('Pastel', 0)], 2, 60)
    assert palette.oklch('Pastel', 0)[2] == 77


def test_gradient_hatches_where_any_square_leaves_gamut(palette):
    palette.color_model = 'OKLCH'
    row_squares = palette.squares(row='Vivid')
    own = palette.gradient(('Vivid', 0), [('Vivid', 0)], 1)
    shared = palette.gradient(('Vivid', 0), row_squares, 1)
    assert len(shared) == len(own) == 48
    # chroma steps that fit all nine hues are a subset of those that fit the selected square
    assert all(own_hex is not None for (_, _, shared_hex), (_, _, own_hex) in zip(shared, own)
               if shared_hex is not None)
    assert sum(hex_code is None for *_, hex_code in shared) >= sum(hex_code is None for *_, hex_code in own)
    assert shared[0][2] is not None  # zero chroma is always in gamut


def test_save_and_load(palette, tmp_path: Path):
    palette.oklch_by_square['Vivid', 0] = [0.5, 0.37, 150]
    palette.color_model = 'HSV'
    palette.dirty = True
    path = tmp_path / 'palette.json'
    palette.save(path)
    assert not palette.dirty
    data = json.loads(path.read_text())
    assert data['oklch']['Vivid'][0] == [0.5, 0.37, 150]
    assert data['out_of_gamut']['Vivid'] == [True] + [False] * (NUM_COLUMNS - 1)
    assert data['hex']['Vivid'][0] == palette.mapped_hex('Vivid', 0)  # never null
    loaded = Palette.load(path)
    assert loaded.oklch_by_square == palette.oklch_by_square
    assert loaded.color_model == 'HSV' and not loaded.dirty


def test_load_rejects_incomplete_file(tmp_path: Path):
    path = tmp_path / 'palette.json'
    path.write_text(json.dumps({'oklch': {'Vivid': [[0.5, 0.1, 0]]}}))
    with pytest.raises(ValueError):
        Palette.load(path)


def test_replace_with(palette):
    other = Palette(color_model='HSL')
    palette.dirty = True
    palette.replace_with(other)
    assert palette.oklch_by_square == other.oklch_by_square
    assert palette.color_model == 'HSL' and not palette.dirty
