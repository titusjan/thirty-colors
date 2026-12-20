import itertools

import pytest

from color_models import MODELS, gamut_map_oklch, oklch_to_rgb, rgb_to_oklch, to_hex

# Sample sRGB colors: a grid over the cube, avoiding pure greys (undefined hue).
SAMPLES = [c for c in itertools.product((0.05, 0.3, 0.6, 0.95), repeat=3) if len(set(c)) > 1]


def test_oklch_reference_white():
    L, C, _ = rgb_to_oklch(1, 1, 1)
    assert L == pytest.approx(1.0, abs=1e-4)
    assert C == pytest.approx(0.0, abs=1e-4)


def test_oklch_reference_red():
    # sRGB red in OKLab is (0.62796, 0.22486, 0.12585) according to Ottosson's reference.
    L, C, H = rgb_to_oklch(1, 0, 0)
    assert L == pytest.approx(0.62796, abs=1e-4)
    assert C == pytest.approx(0.25768, abs=1e-4)
    assert H == pytest.approx(29.234, abs=1e-2)


@pytest.mark.parametrize('name', list(MODELS))
@pytest.mark.parametrize('rgb', SAMPLES)
def test_round_trip(name, rgb):
    m = MODELS[name]
    back = m['to'](*m['frm'](*rgb))
    assert back is not None
    # Floating-point round-off only; 1e-5 is far below one 8-bit step (1/255).
    assert back == pytest.approx(rgb, abs=1e-5)


def test_out_of_gamut_is_none():
    assert oklch_to_rgb(150, 0.37, 50) is None


def test_to_hex():
    assert to_hex((1, 0.5, 0)) == '#ff8000'
    assert to_hex(None) is None


@pytest.mark.parametrize('L, C, H', [(0.5, 0.37, 150), (0.9, 0.3, 260), (0.2, 0.25, 30), (0.7, 0.2, 100)])
def test_gamut_map_keeps_hue_and_lightness(L, C, H):
    rgb = gamut_map_oklch(L, C, H)
    assert all(0 <= x <= 1 for x in rgb)
    L2, C2, H2 = rgb_to_oklch(*rgb)
    assert L2 == pytest.approx(L, abs=1e-3)
    assert C2 < C
    assert H2 == pytest.approx(H, abs=0.5)


def test_gamut_map_leaves_in_gamut_colors_alone():
    rgb = (0.2, 0.6, 0.4)
    assert gamut_map_oklch(*rgb_to_oklch(*rgb)) == pytest.approx(rgb, abs=1e-5)


def test_gamut_map_extremes():
    assert gamut_map_oklch(1.2, 0.1, 0) == pytest.approx((1.0, 1.0, 1.0), abs=1e-9)
    assert gamut_map_oklch(-0.1, 0.1, 0) == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)


@pytest.mark.parametrize('L, C, H', [(0.5, 0.37, 150), (0.9, 0.3, 260), (0.2, 0.25, 30), (0.7, 0.2, 100)])
def test_gamut_map_reaches_the_boundary(L, C, H):
    # With jnd=0 the chroma is reduced only as far as needed: a bit more chroma is out of gamut.
    L2, C2, H2 = rgb_to_oklch(*gamut_map_oklch(L, C, H))
    assert oklch_to_rgb(H, C2 - 0.002, L * 100) is not None
    assert oklch_to_rgb(H, C2 + 0.002, L * 100) is None
