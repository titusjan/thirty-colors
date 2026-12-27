import itertools

import pytest

from color_models import COLOR_MODELS, gamut_map_oklch, oklch_to_rgb, rgb_to_oklch, to_hex

# Sample sRGB colors: a grid over the cube, avoiding pure greys (undefined hue).
SAMPLES = [rgb for rgb in itertools.product((0.05, 0.3, 0.6, 0.95), repeat=3) if len(set(rgb)) > 1]


def test_oklch_reference_white():
    lightness, chroma, _ = rgb_to_oklch(1, 1, 1)
    assert lightness == pytest.approx(1.0, abs=1e-4)
    assert chroma == pytest.approx(0.0, abs=1e-4)


def test_oklch_reference_red():
    # sRGB red in OKLab is (0.62796, 0.22486, 0.12585) according to Ottosson's reference.
    lightness, chroma, hue = rgb_to_oklch(1, 0, 0)
    assert lightness == pytest.approx(0.62796, abs=1e-4)
    assert chroma == pytest.approx(0.25768, abs=1e-4)
    assert hue == pytest.approx(29.234, abs=1e-2)


@pytest.mark.parametrize('model_name', list(COLOR_MODELS))
@pytest.mark.parametrize('rgb', SAMPLES)
def test_round_trip(model_name, rgb):
    model = COLOR_MODELS[model_name]
    back = model.to_rgb(*model.from_rgb(*rgb))
    assert back is not None
    # Floating-point round-off only; 1e-5 is far below one 8-bit step (1/255).
    assert back == pytest.approx(rgb, abs=1e-5)


def test_out_of_gamut_is_none():
    assert oklch_to_rgb(0.5, 0.37, 150) is None


def test_to_hex():
    assert to_hex((1, 0.5, 0)) == '#ff8000'


OUT_OF_GAMUT_OKLCH = [(0.5, 0.37, 150), (0.9, 0.3, 260), (0.2, 0.25, 30), (0.7, 0.2, 100)]


@pytest.mark.parametrize('lightness, chroma, hue', OUT_OF_GAMUT_OKLCH)
def test_gamut_map_keeps_hue_and_lightness(lightness, chroma, hue):
    rgb = gamut_map_oklch(lightness, chroma, hue)
    assert all(0 <= x <= 1 for x in rgb)
    mapped_lightness, mapped_chroma, mapped_hue = rgb_to_oklch(*rgb)
    assert mapped_lightness == pytest.approx(lightness, abs=1e-3)
    assert mapped_chroma < chroma
    assert mapped_hue == pytest.approx(hue, abs=0.5)


def test_gamut_map_leaves_in_gamut_colors_alone():
    rgb = (0.2, 0.6, 0.4)
    assert gamut_map_oklch(*rgb_to_oklch(*rgb)) == pytest.approx(rgb, abs=1e-5)


def test_gamut_map_extremes():
    assert gamut_map_oklch(1.2, 0.1, 0) == pytest.approx((1.0, 1.0, 1.0), abs=1e-9)
    assert gamut_map_oklch(-0.1, 0.1, 0) == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)


@pytest.mark.parametrize('lightness, chroma, hue', OUT_OF_GAMUT_OKLCH)
def test_gamut_map_reaches_the_boundary(lightness, chroma, hue):
    # With jnd=0 the chroma is reduced only as far as needed: a bit more chroma is out of gamut.
    mapped_chroma = rgb_to_oklch(*gamut_map_oklch(lightness, chroma, hue))[1]
    assert oklch_to_rgb(lightness, mapped_chroma - 0.002, hue) is not None
    assert oklch_to_rgb(lightness, mapped_chroma + 0.002, hue) is None


def test_dropdown_order():
    assert list(COLOR_MODELS) == ['OKLCH', 'Okhsl', 'Okhsv', 'OkHWB', 'Munsell', 'HSL', 'HSV',
                                  'HWB', 'RGB']
    assert [name for name, model in COLOR_MODELS.items() if model.panel_column == 0] == \
        ['OKLCH', 'Okhsl', 'Okhsv', 'OkHWB', 'Munsell']
    assert [name for name, model in COLOR_MODELS.items() if not model.has_hue] == ['RGB']


@pytest.mark.parametrize('rgb', SAMPLES)
def test_okhwb_is_hwb_on_okhsv(rgb):
    hue, saturation, value = COLOR_MODELS['Okhsv'].from_rgb(*rgb)
    okhwb = COLOR_MODELS['OkHWB'].from_rgb(*rgb)
    assert okhwb == pytest.approx((hue, (100 - saturation) * value / 100, 100 - value), abs=1e-6)


def test_hwb_matches_hsv():
    hue, saturation, value = COLOR_MODELS['HSV'].from_rgb(0.8, 0.3, 0.2)
    hwb = COLOR_MODELS['HWB'].from_rgb(0.8, 0.3, 0.2)
    assert hwb == pytest.approx((hue, (100 - saturation) * value / 100, 100 - value), abs=1e-6)


def test_panel_text():
    assert COLOR_MODELS['RGB'].format_values((255, 128, 0)) == 'R 255, G 128, B 0'
    assert COLOR_MODELS['HWB'].format_values((10, -0.00001, 20)) == 'H 10.0, W 0.0, B 20.0'
    assert COLOR_MODELS['OKLCH'].format_values((153.8, 0.37, 75.7)) == 'L 75.7, C 0.370, H 153.8'
    munsell = COLOR_MODELS['Munsell']
    # 5R is 18 degrees in ColorAide's Munsell hue angle
    assert munsell.format_values((18, 14, 4)) == '5R 4/14'
    assert munsell.format_values((18 + 3.6 * 0.123, 14.06, 4.004)) == '5.1R 4/14.1'


def test_munsell_color_outside_srgb():
    munsell = COLOR_MODELS['Munsell']
    assert munsell.to_rgb(18, 34, 5) is None
    lightness, chroma, _ = munsell.to_oklch(18, 34, 5)
    assert 0 < lightness < 1 and chroma > 0.3


@pytest.mark.parametrize('rgb', SAMPLES)
def test_okhwb_inverse_matches_ottosson(rgb):
    # Ottosson: s = 1 - w / (1 - b), v = 1 - b (for w + b < 1)
    hue, whiteness, blackness = COLOR_MODELS['OkHWB'].from_rgb(*rgb)
    _, saturation, value = COLOR_MODELS['Okhsv'].from_rgb(*rgb)
    assert value == pytest.approx(100 - blackness, abs=1e-6)
    assert saturation == pytest.approx(100 * (1 - whiteness / (100 - blackness)), abs=1e-6)


def test_only_oklch_and_munsell_can_leave_srgb():
    assert [name for name, model in COLOR_MODELS.items() if model.can_leave_srgb] == \
        ['OKLCH', 'Munsell']


# Slider positions at the edges of the ranges, where Okhsl, Okhsv and OkHWB overshoot sRGB a bit
EDGE_HUES = [hue / 2 for hue in range(720)]


@pytest.mark.parametrize('name', [name for name, model in COLOR_MODELS.items()
                                  if not model.can_leave_srgb and model.has_hue])
def test_models_that_cannot_leave_srgb_stay_inside_at_the_edges(name):
    model = COLOR_MODELS[name]
    for hue in EDGE_HUES:
        for second, third in ((100, 100), (100, 50), (0, 0), (100, 0), (0, 100)):
            assert model.to_rgb(hue, second, third) is not None
            assert oklch_to_rgb(*model.to_oklch(hue, second, third)) is not None


def test_value_lines():
    assert COLOR_MODELS['HWB'].value_lines((10, 2, 20)) == ['H 10.0', 'W 2.0', 'B 20.0']
    assert COLOR_MODELS['Munsell'].value_lines((18, 14, 4)) == ['H 5R', 'V 4', 'C 14']
    assert COLOR_MODELS['Munsell'].value_lines((18, 0, 4)) == ['H N', 'V 4']


def test_value_letters():
    assert COLOR_MODELS['OkHWB'].value_letters == 'HWB'
    assert COLOR_MODELS['OKLCH'].value_letters == 'LCH'
    assert COLOR_MODELS['Munsell'].value_letters == 'HVC'
    assert COLOR_MODELS['RGB'].value_letters == 'RGB'
