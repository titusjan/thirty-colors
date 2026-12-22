import tomllib
from pathlib import Path

import pytest

from color_models import COLOR_MODELS
from palette import NUM_COLUMNS, ROW_NAMES, Palette, all_squares, squares_in_column, squares_in_row


@pytest.fixture
def palette() -> Palette:
    """A palette where every square has a different, in-gamut color."""
    new_palette = Palette({square: (0.45 + 0.015 * index, 0.03 + 0.001 * index, (37 * index) % 360)
                           for index, square in enumerate(all_squares())})
    assert all(new_palette.in_gamut(*square) for square in all_squares())
    return new_palette


def all_oklch(palette: Palette) -> dict:
    """The OKLCH colors of all squares."""
    return {square: palette.oklch(*square) for square in all_squares()}


def test_squares():
    assert len(all_squares()) == len(ROW_NAMES) * NUM_COLUMNS
    assert squares_in_row('Vivid') == [('Vivid', col) for col in range(NUM_COLUMNS)]
    assert squares_in_column(2) == [(row, 2) for row in ROW_NAMES]


def test_constructor_requires_all_squares():
    with pytest.raises(ValueError):
        Palette({('Vivid', 0): (0.5, 0.1, 0)})


def test_unknown_color_model_is_rejected(palette):
    with pytest.raises(ValueError):
        palette.color_model = 'CMYK'
    assert palette.color_model == 'OKLCH'


def test_switching_model_never_changes_colors(palette):
    before = all_oklch(palette)
    for color_model in ['HSL', 'HSV', 'OKLCH', 'HSL']:
        palette.color_model = color_model
        for row, col in all_squares():
            palette.channel_values(row, col, color_model)
    assert all_oklch(palette) == before
    assert not palette.dirty


@pytest.mark.parametrize('color_model', list(COLOR_MODELS))
def test_writing_back_shown_values_keeps_color(palette, color_model):
    palette.color_model = color_model
    hex_before = {square: palette.hex(*square) for square in all_squares()}
    for square in all_squares():
        palette.set_channel_values(*square, palette.channel_values(*square, color_model))
    assert {square: palette.hex(*square) for square in all_squares()} == hex_before


@pytest.mark.parametrize('color_model', list(COLOR_MODELS))
def test_row_edit_changes_only_that_row(palette, color_model):
    palette.color_model = color_model
    before = all_oklch(palette)
    channel = COLOR_MODELS[color_model].channels[2]
    # 30% of the range: low enough that whiteness + blackness stays below 100 in HWB/OkHWB
    value = channel.minimum + 0.3 * (channel.maximum - channel.minimum)
    palette.set_channel(squares_in_row('Earth'), 2, value)
    changed = {square for square in all_squares() if palette.oklch(*square) != before[square]}
    assert changed == set(squares_in_row('Earth'))
    assert all(palette.channel_values('Earth', col, color_model)[2]
               == pytest.approx(value, abs=0.05) for col in range(NUM_COLUMNS))
    assert palette.dirty


def test_column_hue_edit(palette):
    palette.set_channel(squares_in_column(4), 0, 123)
    assert all(palette.oklch(row, 4)[2] == pytest.approx(123) for row in ROW_NAMES)


def test_hsl_edit_of_out_of_gamut_square_is_reported(palette):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    assert not palette.in_gamut('Vivid', 0)
    palette.color_model = 'HSL'
    assert palette.set_channel([('Vivid', 0), ('Vivid', 1)], 0, 200) == 1
    assert palette.in_gamut('Vivid', 0)


def test_oklch_edit_of_out_of_gamut_square_is_not_clipped(palette):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    assert palette.set_channel([('Vivid', 0)], 0, 200) == 0
    assert palette.oklch('Vivid', 0)[1] == pytest.approx(0.37)


def test_grey_keeps_hue_when_edited_in_hsl(palette):
    palette.set_oklch('Pastel', 0, (0.5, 0.0, 77))
    palette.color_model = 'HSL'
    palette.set_channel([('Pastel', 0)], 2, 60)
    assert palette.oklch('Pastel', 0)[2] == 77


def test_gradient_hatches_where_any_square_leaves_gamut(palette):
    palette.color_model = 'OKLCH'
    row_squares = squares_in_row('Vivid')
    own = palette.gradient(('Vivid', 0), [('Vivid', 0)], 1)
    shared = palette.gradient(('Vivid', 0), row_squares, 1)
    assert len(shared) == len(own) == 48
    # chroma steps that fit all nine hues are a subset of those that fit the selected square
    assert all(own_hex is not None for (_, _, shared_hex), (_, _, own_hex) in zip(shared, own)
               if shared_hex is not None)
    num_hatched_shared = sum(hex_code is None for *_, hex_code in shared)
    num_hatched_own = sum(hex_code is None for *_, hex_code in own)
    assert num_hatched_shared >= num_hatched_own
    assert shared[0][2] is not None  # zero chroma is always in gamut


def test_save_and_load(palette, tmp_path: Path):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    palette.color_model = 'HSV'
    assert palette.dirty
    path = tmp_path / 'state.toml'
    palette.save(path)
    assert not palette.dirty
    data = tomllib.loads(path.read_text())
    assert data['selected_color_model'] == 'HSV'
    assert data['oklch']['Vivid'][0] == [0.5, 0.37, 150]
    assert data['out_of_gamut']['Vivid'] == [True] + [False] * (NUM_COLUMNS - 1)
    assert data['hex']['Vivid'][0] == palette.mapped_hex('Vivid', 0)  # never null
    loaded = Palette.load(path)
    assert all_oklch(loaded) == all_oklch(palette)
    assert loaded.color_model == 'HSV' and not loaded.dirty


def test_saved_file_has_comments(palette, tmp_path: Path):
    path = tmp_path / 'state.toml'
    palette.save(path)
    assert '# Per row, the color of each column' in path.read_text()


def test_load_rejects_incomplete_file(tmp_path: Path):
    path = tmp_path / 'state.toml'
    path.write_text('[oklch]\nVivid = [[0.5, 0.1, 0]]\n')
    with pytest.raises(ValueError):
        Palette.load(path)


def test_replace_with(palette):
    other = Palette.with_placeholder_colors()
    other.color_model = 'HSL'
    palette.set_oklch('Vivid', 0, (0.5, 0.1, 0))
    assert palette.dirty
    palette.replace_with(other)
    assert all_oklch(palette) == all_oklch(other)
    assert palette.color_model == 'HSL' and not palette.dirty
