import itertools

import pytest

from color_models import MODELS, oklch_to_rgb, rgb_to_oklch, to_hex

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
    # The published OKLab matrices are rounded to 10 digits, so they are not exact inverses;
    # 1e-5 is still far below one 8-bit step (1/255).
    assert back == pytest.approx(rgb, abs=1e-5)


def test_out_of_gamut_is_none():
    assert oklch_to_rgb(150, 0.37, 50) is None


def test_to_hex():
    assert to_hex((1, 0.5, 0)) == '#ff8000'
    assert to_hex(None) is None
