import math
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


def hatched(gradient) -> list[bool]:
    """Per band: True where it is hatched as outside sRGB (not as clipped)."""
    return [band.hex_code is None and not band.clipped for band in gradient]


def test_grid_gradient_hatches_where_any_baseline_leaves_gamut(palette):
    palette.color_model = 'OKLCH'
    own = palette.grid_gradient(('Vivid', 0), [('Vivid', 0)], 1)
    shared = palette.grid_gradient(('Vivid', 0), squares_in_row('Vivid'), 1)
    assert len(shared) == len(own) == 48
    # chroma steps that fit all nine baselines are a subset of those that fit the drawn one
    assert all(own_band.hex_code is not None for shared_band, own_band in zip(shared, own)
               if shared_band.hex_code is not None)
    assert sum(hatched(shared)) >= sum(hatched(own)) > 0
    assert shared[0].hex_code is not None  # zero chroma is always in gamut


def test_grid_gradient_is_drawn_from_the_baseline(palette):
    palette.color_model = 'HSV'
    palette.set_offset('Vivid', 0, 2, -20)
    with_offset = palette.grid_gradient(('Vivid', 0), squares_in_row('Vivid'), 1)
    palette.set_offset('Vivid', 0, 2, 0)
    assert palette.grid_gradient(('Vivid', 0), squares_in_row('Vivid'), 1) == with_offset


@pytest.mark.parametrize('color_model', [name for name, model in COLOR_MODELS.items()
                                         if not model.can_leave_srgb and model.has_hue])
def test_gradients_of_models_that_cannot_leave_srgb_are_never_hatched(palette, color_model):
    palette.color_model = color_model
    for col in range(NUM_COLUMNS):  # the edges of the ranges, where Ok* models overshoot sRGB
        palette.set_channel_values('Vivid', col, (255.5 + col, 100, 100))
        palette.set_channel_values('Earth', col, (255.5 + col, 0, 0))
    palette.set_row_value('Vivid', 1, 100)
    palette.set_row_value('Vivid', 2, 100)
    gradients = []
    for row in ('Vivid', 'Earth'):
        for col in range(NUM_COLUMNS):
            gradients += [palette.absolute_gradient((row, col), channel_index)
                          for channel_index in range(3)]
            gradients += [palette.offset_gradient((row, col), channel_index)
                          for channel_index in range(3)]
        gradients += [palette.grid_gradient((row, 0), squares_in_row(row), channel_index)
                      for channel_index in (1, 2)]  # row sliders
        gradients += [palette.grid_gradient((row, col), squares_in_column(col), 0)
                      for col in range(NUM_COLUMNS)]  # column (hue) sliders
    assert not any(any(hatched(gradient)) for gradient in gradients)


def test_gradients_of_out_of_gamut_square_are_all_hatched(palette):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    palette.color_model = 'HSL'
    assert all(hatched(palette.absolute_gradient(('Vivid', 0), 0)))
    assert all(hatched(palette.offset_gradient(('Vivid', 0), 0)))
    # the out-of-gamut square is not changed by a row slider, so it does not hatch the others
    assert not any(hatched(palette.grid_gradient(('Vivid', 1), squares_in_row('Vivid'), 1)))


def test_saved_hex_with_gamut_mapping(palette, gamut_mapping, tmp_path: Path):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    path = tmp_path / 'state.toml'
    palette.save(path)
    data = tomllib.loads(path.read_text())
    assert data['derived']['hex']['Vivid'][0] == palette.mapped_hex('Vivid', 0)


def test_save_and_load(palette, tmp_path: Path):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    palette.color_model = 'HSV'
    assert palette.dirty
    path = tmp_path / 'state.toml'
    palette.save(path)
    assert not palette.dirty
    data = tomllib.loads(path.read_text())
    assert data['state']['selected_color_model'] == 'HSV'
    assert data['derived']['absolute']['Vivid'][0] == [0.5, 0.37, 150]
    assert data['derived']['out_of_gamut']['Vivid'] == [True] + [False] * (NUM_COLUMNS - 1)
    assert data['derived']['hex']['Vivid'][0] == ''  # TOML has no null
    assert data['derived']['hex']['Vivid'][1] == palette.hex('Vivid', 1)
    loaded = Palette.load(path)
    # the colors are computed as baseline + offset, both rounded to 6 decimals
    assert all(loaded.oklch(*square) == pytest.approx(palette.oklch(*square), abs=2e-6)
               for square in all_squares())
    assert loaded.color_model == 'HSV' and not loaded.dirty


def test_saved_file_has_comments(palette, tmp_path: Path):
    path = tmp_path / 'state.toml'
    palette.save(path)
    assert '# Per row, the color of each column' in path.read_text()


def test_load_rejects_incomplete_file(tmp_path: Path):
    path = tmp_path / 'state.toml'
    path.write_text('[state.baseline]\nVivid = [[0.5, 0.1, 0]]\n')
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


# ---------------------------------------------------------------- baselines and offsets
def color_is_baseline_plus_offset(palette, square, abs_tolerance=1e-3) -> bool:
    """True when the square's color equals baseline + offset (no clipping), hue modulo 360."""
    color = palette.channel_values(*square, palette.color_model)
    baseline, offset = palette.baseline_values(*square), palette.offset(*square)
    expected = ((baseline[0] + offset[0]) % 360, baseline[1] + offset[1], baseline[2] + offset[2])
    hue_error = (color[0] - expected[0] + 180) % 360 - 180
    return abs(hue_error) < abs_tolerance and color[1:] == pytest.approx(expected[1:],
                                                                         abs=abs_tolerance)


@pytest.mark.parametrize('color_model', ['OKLCH', 'Okhsv', 'HSV', 'Munsell'])
def test_every_square_is_baseline_plus_offset(palette, color_model):
    palette.color_model = color_model
    assert all(color_is_baseline_plus_offset(palette, square) for square in all_squares())


def test_offset_ranges_per_model():
    assert [channel.maximum for channel in COLOR_MODELS['OKLCH'].offset_channels()] == \
        [30, 0.15, 30]
    assert [channel.maximum for channel in COLOR_MODELS['HSV'].offset_channels()] == [30, 30, 30]
    assert [channel.maximum for channel in COLOR_MODELS['Munsell'].offset_channels()] == \
        [30, 10, 3]
    assert [channel.name for channel in COLOR_MODELS['HSV'].offset_channels()] == \
        ['ΔHue', 'ΔSaturation', 'ΔValue']


def test_offset_slider_changes_only_its_square(palette):
    palette.color_model = 'HSV'
    before = {square: palette.oklch(*square) for square in all_squares()}
    palette.set_offset('Vivid', 2, 1, 7)
    assert palette.offset('Vivid', 2)[1] == 7
    assert color_is_baseline_plus_offset(palette, ('Vivid', 2))
    assert [square for square in all_squares()
            if palette.oklch(*square) != before[square]] == [('Vivid', 2)]


def test_clipped_offset_keeps_its_value_until_the_model_changes(palette):
    palette.color_model = 'HSV'
    palette.set_row_value('Vivid', 2, 16)
    palette.set_offset('Vivid', 0, 2, -20)
    assert palette.channel_values('Vivid', 0, 'HSV')[2] == pytest.approx(0, abs=1e-6)  # clipped
    assert palette.offset('Vivid', 0)[2] == -20
    palette.set_row_value('Vivid', 2, 50)  # the offset still counts
    assert palette.channel_values('Vivid', 0, 'HSV')[2] == pytest.approx(30, abs=1e-3)
    palette.set_row_value('Vivid', 2, 16)
    palette.color_model = 'HSL'
    palette.color_model = 'HSV'  # computed again from the colors
    assert palette.offset('Vivid', 0)[2] == pytest.approx(-16, abs=1e-3)


def test_hue_wraps_around(palette):
    palette.color_model = 'HSV'
    palette.set_column_hue(4, 350)
    palette.set_offset('Pastel', 4, 0, 20)
    assert palette.channel_values('Pastel', 4, 'HSV')[0] == pytest.approx(10, abs=1e-3)


def test_grid_slider_keeps_offsets(palette):
    palette.color_model = 'HSV'
    offsets = {square: palette.offset(*square) for square in squares_in_column(3)}
    palette.set_column_hue(3, 123)
    for square in squares_in_column(3):
        assert palette.baseline_values(*square)[0] == pytest.approx(123, abs=1e-3)
        assert palette.offset(*square) == pytest.approx(offsets[square], abs=1e-3)
        assert color_is_baseline_plus_offset(palette, square)


def test_absolute_slider_changes_offset_of_its_channel_only(palette):
    palette.color_model = 'HSV'
    palette.set_row_value('Earth', 2, 16)
    palette.set_offset('Earth', 1, 2, -20)  # clipped
    baseline = palette.baseline_values('Earth', 1)
    palette.set_channel([('Earth', 1)], 1, 50)
    assert palette.baseline_values('Earth', 1) == pytest.approx(baseline, abs=1e-6)
    assert palette.offset('Earth', 1)[1] == pytest.approx(50 - baseline[1], abs=1e-6)
    assert palette.offset('Earth', 1)[2] == -20  # kept, though clipped


def test_absolute_hue_can_give_offset_beyond_the_slider_range(palette):
    palette.color_model = 'HSV'
    baseline_hue = palette.baseline_values('Vivid', 5)[0]
    palette.set_channel([('Vivid', 5)], 0, (baseline_hue + 90) % 360)
    assert palette.offset('Vivid', 5)[0] == pytest.approx(90, abs=1e-6)


def test_offset_gradient_marks_clipped_values(palette):
    palette.color_model = 'HSV'
    palette.set_row_value('Vivid', 2, 16)
    gradient = palette.offset_gradient(('Vivid', 0), 2)  # ΔValue from -30 to 30
    deltas = [-30 + 60 * (step + 0.5) / 48 for step in range(48)]
    assert [band.clipped for band in gradient] == [delta < -16 for delta in deltas]
    assert all(band.hex_code is not None for band in gradient if not band.clipped)
    assert not any(band.clipped for band in palette.offset_gradient(('Vivid', 0), 0))  # hue


def test_square_outside_srgb_has_no_offset_and_is_not_changed_by_grid(palette):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))
    palette.color_model = 'HSV'
    assert not palette.has_offset('Vivid', 0)
    with pytest.raises(ValueError):
        palette.offset('Vivid', 0)
    palette.set_row_value('Vivid', 1, 40)
    palette.set_offset('Vivid', 0, 1, 10)
    assert palette.oklch('Vivid', 0) == (0.5, 0.37, 150)


def test_switching_models_keeps_colors_and_converts_grid_to_averages(palette):
    palette.color_model = 'HSV'
    for row, saturation, value in (('Pastel', 30, 100), ('Vivid', 90, 80), ('Earth', 55, 40)):
        palette.set_row_value(row, 1, saturation)
        palette.set_row_value(row, 2, value)
    palette.set_offset('Vivid', 2, 1, 7)
    palette.set_column_hue(5, 340)
    colors = {square: palette.oklch(*square) for square in all_squares()}
    okhsl_hues = [COLOR_MODELS['Okhsl'].from_oklch(*palette.baseline_oklch(row, 5))[0]
                  for row in ROW_NAMES]
    assert max(okhsl_hues) - min(okhsl_hues) > 1  # one HSV hue gives different Okhsl hues
    palette.color_model = 'Okhsl'
    average = math.degrees(math.atan2(sum(math.sin(math.radians(hue)) for hue in okhsl_hues),
                                      sum(math.cos(math.radians(hue)) for hue in okhsl_hues)))
    assert (palette.column_hue(5) - average + 180) % 360 - 180 == pytest.approx(0, abs=1e-5)
    assert all(palette.baseline_values(row, 5)[0] == palette.column_hue(5) for row in ROW_NAMES)
    for color_model in ('OKLCH', 'Munsell', 'RGB', 'HSL', 'HSV'):
        palette.color_model = color_model
        assert all(palette.oklch(*square) == colors[square] for square in all_squares())
        assert all(color_is_baseline_plus_offset(palette, square) for square in all_squares()
                   if palette.has_offset(*square))


def test_grid_values_are_one_per_slider(palette):
    palette.color_model = 'HSV'
    palette.set_row_value('Earth', 1, 44)
    palette.set_column_hue(2, 111)
    assert palette.row_value('Earth', 1) == 44 and palette.column_hue(2) == 111
    assert all(palette.baseline_values('Earth', col)[1] == 44 for col in range(NUM_COLUMNS))
    assert all(palette.baseline_values(row, 2)[0] == 111 for row in ROW_NAMES)


def test_baselines_and_offsets_are_saved_in_oklch(palette, tmp_path: Path):
    palette.color_model = 'HSV'
    palette.set_column_hue(5, 222)
    palette.set_offset('Vivid', 2, 1, 7)
    path = tmp_path / 'state.toml'
    palette.save(path)
    data = tomllib.loads(path.read_text())
    for row, col in all_squares():
        assert tuple(data['state']['baseline'][row][col]) == palette.baseline_oklch(row, col)
        lightness, chroma, hue = palette.oklch(row, col)
        base_lightness, base_chroma, base_hue = palette.baseline_oklch(row, col)
        assert data['state']['offset'][row][col] == pytest.approx(
            [lightness - base_lightness, chroma - base_chroma,
             (hue - base_hue + 180) % 360 - 180], abs=1e-6)
    loaded = Palette.load(path)
    assert all(loaded.oklch(*square) == pytest.approx(palette.oklch(*square), abs=2e-6)
               for square in all_squares())
    assert all(loaded.baseline_oklch(*square) == pytest.approx(palette.baseline_oklch(*square),
                                                               abs=1e-4)
               for square in all_squares())
    assert loaded.column_hue(5) == pytest.approx(222, abs=1e-4)
    assert loaded.offset('Vivid', 2)[1] == pytest.approx(7, abs=1e-3)


def test_state_file_without_offsets_has_colors_equal_to_baselines(palette):
    data = tomllib.loads(palette.to_toml())
    del data['state']['offset']
    loaded = Palette.from_dict(data)
    assert all(loaded.oklch(*square) == tuple(data['state']['baseline'][square[0]][square[1]])
               for square in all_squares())
    assert all(loaded.offset(*square) == pytest.approx((0, 0, 0), abs=1e-3)
               for square in all_squares())


def test_palette_without_baselines_gets_averages(palette):
    loaded = Palette({square: palette.oklch(*square) for square in all_squares()}, 'HSV')
    for col in range(NUM_COLUMNS):  # one hue per column: the average of the column
        hues = [loaded.channel_values(row, col, 'HSV')[0] for row in ROW_NAMES]
        baseline_hues = {round(loaded.baseline_values(row, col)[0], 3) for row in ROW_NAMES}
        assert len(baseline_hues) == 1
        average = math.degrees(math.atan2(sum(math.sin(math.radians(hue)) for hue in hues),
                                          sum(math.cos(math.radians(hue)) for hue in hues)))
        assert (baseline_hues.pop() - average + 180) % 360 - 180 == pytest.approx(0, abs=1e-2)
    for row in ROW_NAMES:  # the average saturation of the row
        saturations = [loaded.channel_values(row, col, 'HSV')[1] for col in range(NUM_COLUMNS)]
        assert loaded.baseline_values(row, 0)[1] == pytest.approx(
            sum(saturations) / NUM_COLUMNS, abs=1e-3)
    assert all(loaded.oklch(*square) == palette.oklch(*square) for square in all_squares())


def test_reset_offsets(palette):
    palette.set_oklch('Vivid', 0, (0.5, 0.37, 150))  # outside sRGB: no offset in HSV
    palette.color_model = 'HSV'
    palette.set_offset('Earth', 3, 1, 12)
    palette.reset_offsets()
    assert all(palette.oklch(*square) == palette.baseline_oklch(*square)
               for square in all_squares())
    assert all(palette.offset(*square) == (0, 0, 0) for square in all_squares()
               if palette.has_offset(*square))
    assert palette.has_offset('Vivid', 0) and palette.dirty


def test_plot_rows_are_saved_and_loaded(palette, tmp_path: Path):
    assert palette.plot_rows('dark') == ['Pastel', 'Vivid']
    palette.set_plot_rows('dark', ['Pastel'])
    palette.set_plot_rows('light', ['Earth', 'Pastel'])  # kept in the order of the rows
    assert palette.dirty and palette.plot_rows('light') == ['Pastel', 'Earth']
    path = tmp_path / 'state.toml'
    palette.save(path)
    assert tomllib.loads(path.read_text())['state']['dark_mode_rows'] == ['Pastel']
    loaded = Palette.load(path)
    assert loaded.plot_rows('dark') == ['Pastel'] and not loaded.dirty
    assert loaded.plot_rows('light') == ['Pastel', 'Earth']
    with pytest.raises(ValueError):
        palette.set_plot_rows('dark', ['Neutral'])


def test_plot_rows_default_when_missing_from_file(palette):
    data = tomllib.loads(palette.to_toml())
    del data['state']['dark_mode_rows']
    assert Palette.from_dict(data).plot_rows('dark') == ['Pastel', 'Vivid']


def test_names_are_saved_and_loaded(palette, tmp_path: Path):
    assert palette.name('Vivid', 0) == 'Vivid 1' and palette.show_names
    palette.set_name('Vivid', 0, 'Brick red')
    palette.show_names = False
    assert palette.dirty
    path = tmp_path / 'state.toml'
    palette.save(path)
    state = tomllib.loads(path.read_text())['state']
    assert state['names']['Vivid'][0] == 'Brick red' and state['show_names'] is False
    loaded = Palette.load(path)
    assert loaded.name('Vivid', 0) == 'Brick red' and not loaded.show_names
    assert loaded.name('Earth', 8) == 'Earth 9' and not loaded.dirty


def test_names_default_when_missing_from_file(palette):
    data = tomllib.loads(palette.to_toml())
    del data['state']['names'], data['state']['show_names']
    loaded = Palette.from_dict(data)
    assert loaded.name('Pastel', 2) == 'Pastel 3' and loaded.show_names


def test_set_same_name_keeps_palette_clean(palette):
    palette.set_name('Pastel', 0, palette.name('Pastel', 0))
    assert not palette.dirty


def test_distance_is_delta_e_ok(palette):
    from coloraide import Color
    expected = Color('oklch', palette.oklch('Pastel', 0)).delta_e(
        Color('oklch', palette.oklch('Vivid', 8)), method='ok')
    assert palette.distance(('Pastel', 0), ('Vivid', 8)) == pytest.approx(expected, abs=1e-9)
    assert palette.distance(('Earth', 3), ('Earth', 3)) == 0


def test_show_distances_is_saved_and_loaded(palette, tmp_path: Path):
    assert not palette.show_distances
    palette.show_distances = True
    assert palette.dirty
    path = tmp_path / 'state.toml'
    palette.save(path)
    assert Palette.load(path).show_distances
    data = tomllib.loads(path.read_text())
    del data['state']['show_distances']
    assert not Palette.from_dict(data).show_distances


def test_show_values_is_saved_and_loaded(palette, tmp_path: Path):
    assert not palette.show_values
    palette.show_values = True
    assert palette.dirty
    path = tmp_path / 'state.toml'
    palette.save(path)
    assert Palette.load(path).show_values
    data = tomllib.loads(path.read_text())
    del data['state']['show_values']
    assert not Palette.from_dict(data).show_values
