import tomllib
from pathlib import Path

import pytest

import color_models
import palette as palette_module
from color_models import COLOR_MODELS, Color
from palette import NUM_COLUMNS, ROW_NAMES, Palette, all_squares, squares_in_column, squares_in_row


@pytest.fixture
def palette() -> Palette:
    """A palette where every square has a different, in-gamut color."""
    new_palette = Palette({square: (0.45 + 0.015 * index, 0.03 + 0.001 * index, (37 * index) % 360)
                           for index, square in enumerate(all_squares())})
    assert all(new_palette.in_gamut(*square) for square in all_squares())
    return new_palette


@pytest.fixture(autouse=True)
def no_gamut_mapping(monkeypatch) -> None:
    """Run every test with USE_GAMUT_MAPPING off, whatever it is set to in color_models.py."""
    monkeypatch.setattr(color_models, 'USE_GAMUT_MAPPING', False)


@pytest.fixture
def gamut_mapping(monkeypatch) -> None:
    """Run a test with USE_GAMUT_MAPPING switched on."""
    monkeypatch.setattr(color_models, 'USE_GAMUT_MAPPING', True)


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


def test_num_out_of_gamut(palette):
    assert palette.num_out_of_gamut() == 0
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    assert palette.num_out_of_gamut() == 1


@pytest.mark.parametrize('color_model',
                         [name for name in COLOR_MODELS if name not in ('OKLCH', 'Munsell')])
def test_other_models_leave_out_of_gamut_square_alone(palette, color_model):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    palette.color_model = color_model
    assert not palette.has_channel_values('Vivid', 0, color_model)
    with pytest.raises(ValueError):
        palette.channel_values('Vivid', 0, color_model)
    before = palette.oklch('Vivid', 1)
    palette.set_channel([('Vivid', 0), ('Vivid', 1)], 0, 200)
    assert palette.oklch('Vivid', 0) == (0.5, 0.37, 150)
    assert palette.oklch('Vivid', 1) != before


def test_munsell_edits_out_of_gamut_square_exactly(palette):
    palette.color_model = 'Munsell'
    palette.set_channel_values('Vivid', 0, (150, 30, 5))  # far outside sRGB
    assert not palette.in_gamut('Vivid', 0)
    assert palette.has_channel_values('Vivid', 0, 'Munsell')
    palette.set_channel([('Vivid', 0)], 0, 200)
    assert palette.channel_values('Vivid', 0, 'Munsell') == pytest.approx((200, 30, 5), abs=1e-3)


def test_munsell_does_not_reach_extreme_color(palette):
    # OKLCH chroma 0.2 beyond the sRGB boundary; ColorAide's Munsell does not convert it back
    palette.set_oklch('Vivid', 0, (0.136, 0.234, 120.583))
    assert not palette.has_channel_values('Vivid', 0, 'Munsell')


EDGE_COLORS = [('Okhsv', (255.5, 100, 100)), ('OkHWB', (255.5, 0, 0))]  # 0.0002 outside sRGB


@pytest.mark.parametrize('color_model, values', EDGE_COLORS)
def test_edge_color_is_clipped_to_srgb(palette, color_model, values):
    palette.color_model = color_model
    palette.set_channel_values('Vivid', 0, values)
    assert palette.in_gamut('Vivid', 0)
    # clipping moves the color by at most 0.0002 per RGB channel, which is about 0.004 here
    assert palette.channel_values('Vivid', 0, color_model) == pytest.approx(values, abs=0.01)


@pytest.mark.parametrize('color_model, values', EDGE_COLORS)
def test_stored_edge_color_just_outside_srgb_is_reached(palette, color_model, values):
    model = COLOR_MODELS[color_model]
    lightness, chroma, hue = Color(model.space, [values[0], values[1] / 100, values[2] / 100]) \
        .convert('oklch').coords(nans=False)
    palette.set_oklch('Vivid', 0, (lightness, chroma, hue))  # as if made in OKLCH
    assert not palette.in_gamut('Vivid', 0)  # by at most 0.0002 per RGB channel
    assert palette.has_channel_values('Vivid', 0, color_model)
    assert palette.channel_values('Vivid', 0, color_model) == pytest.approx(values, abs=1e-3)


def test_hsl_edit_of_out_of_gamut_square_maps_it_with_gamut_mapping(palette, gamut_mapping):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    palette.color_model = 'HSL'
    assert palette.has_channel_values('Vivid', 0, 'HSL')
    palette.set_channel([('Vivid', 0)], 0, 200)
    assert palette.in_gamut('Vivid', 0)


def test_oklch_edit_of_out_of_gamut_square_is_not_clipped(palette):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    assert palette.has_channel_values('Vivid', 0, 'OKLCH')
    palette.set_channel([('Vivid', 0)], 0, 200)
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


@pytest.mark.parametrize('color_model', [name for name, model in COLOR_MODELS.items()
                                         if not model.can_leave_srgb and model.has_hue])
def test_gradients_of_models_that_cannot_leave_srgb_are_never_hatched(palette, color_model):
    palette.color_model = color_model
    for col in range(NUM_COLUMNS):  # the edges of the ranges, where Ok* models overshoot sRGB
        palette.set_channel_values('Vivid', col, (255.5 + col, 100, 100))
        palette.set_channel_values('Earth', col, (255.5 + col, 0, 0))
    gradients = []
    for row in ('Vivid', 'Earth'):
        gradients += [palette.gradient((row, col), [(row, col)], channel_index)
                      for col in range(NUM_COLUMNS) for channel_index in range(3)]  # absolute
        gradients += [palette.gradient((row, 0), squares_in_row(row), channel_index)
                      for channel_index in (1, 2)]  # row sliders
        gradients += [palette.gradient((row, col), squares_in_column(col), 0)
                      for col in range(NUM_COLUMNS)]  # column (hue) sliders
    assert all(hex_code is not None for gradient in gradients for *_, hex_code in gradient)


def test_gradient_of_out_of_gamut_square_is_all_hatched(palette):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    palette.color_model = 'HSL'
    assert all(hex_code is None for *_, hex_code in palette.gradient(('Vivid', 0),
                                                                     [('Vivid', 0)], 0))
    # the out-of-gamut square is not changed by a row slider, so it does not hatch the others
    row_gradient = palette.gradient(('Vivid', 1), squares_in_row('Vivid'), 1)
    assert any(hex_code is not None for *_, hex_code in row_gradient)


def test_saved_hex_with_gamut_mapping(palette, gamut_mapping, tmp_path: Path):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    path = tmp_path / 'state.toml'
    palette.save(path)
    assert tomllib.loads(path.read_text())['hex']['Vivid'][0] == palette.mapped_hex('Vivid', 0)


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
    assert data['hex']['Vivid'][0] == ''  # TOML has no null
    assert data['hex']['Vivid'][1] == palette.hex('Vivid', 1)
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


# Per model with a hue: channel values of a grey, and of a saturated color (the hue is set apart).
# Hues are compared with abs=1e-4, because stored OKLCH hues are rounded to 6 decimals.
GREY_AND_SATURATED = {
    'Okhsl': ((0, 50), (60, 50)), 'Okhsv': ((0, 50), (60, 50)),
    'OkHWB': ((50, 50), (20, 20)), 'Munsell': ((0, 5), (6, 5)),
    'HSL': ((0, 50), (60, 50)), 'HSV': ((0, 50), (60, 50)), 'HWB': ((50, 50), (20, 20)),
}


@pytest.mark.parametrize('color_model', GREY_AND_SATURATED)
def test_grey_keeps_hue_set_in_its_model(palette, color_model):
    grey, saturated = GREY_AND_SATURATED[color_model]
    palette.color_model = color_model
    palette.set_channel_values('Vivid', 0, (10, *grey))
    palette.set_channel([('Vivid', 0)], 0, 200)  # the hue of a grey
    assert palette.oklch('Vivid', 0)[1] <= palette_module.GREY_CHROMA
    assert palette.channel_values('Vivid', 0, color_model)[0] == pytest.approx(200, abs=1e-4)
    palette.set_channel([('Vivid', 0)], 1, saturated[0])  # saturate it again
    palette.set_channel([('Vivid', 0)], 2, saturated[1])
    assert palette.channel_values('Vivid', 0, color_model) == \
        pytest.approx((200, *saturated), abs=1e-3)


@pytest.mark.parametrize('color_model', ['HSV', 'Munsell'])
def test_grey_keeps_hue_when_its_lightness_changes(palette, color_model):
    grey, _ = GREY_AND_SATURATED[color_model]
    palette.color_model = color_model
    palette.set_channel_values('Vivid', 0, (200, *grey))
    for value in (1, 3, 7, 9):
        palette.set_channel([('Vivid', 0)], 2, value * (10 if color_model == 'HSV' else 1))
        assert palette.channel_values('Vivid', 0, color_model)[0] == pytest.approx(200, abs=1e-4)


def test_grey_hue_from_hsv_is_shown_in_hsl_and_hwb(palette):
    palette.color_model = 'HSV'
    palette.set_channel_values('Vivid', 0, (200, 0, 50))
    for color_model in ('HSL', 'HWB'):  # these share the hue of HSV
        assert palette.channel_values('Vivid', 0, color_model)[0] == pytest.approx(200, abs=1e-4)


def test_grey_hue_in_okhsv_is_the_oklch_hue(palette):
    palette.color_model = 'Okhsv'
    palette.set_channel_values('Vivid', 0, (200, 0, 50))
    assert palette.oklch('Vivid', 0)[2] == pytest.approx(200, abs=1e-4)


def test_column_slider_sets_hue_of_greys(palette):
    palette.color_model = 'HSV'
    for row in ROW_NAMES:
        palette.set_channel_values(row, 4, (10, 0, 30))
    palette.set_channel(squares_in_column(4), 0, 120)
    assert all(palette.channel_values(row, 4, 'HSV')[0] == pytest.approx(120, abs=1e-4)
               for row in ROW_NAMES)
