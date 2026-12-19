import json

import pytest

from color_models import MODELS
from palette import NCOL, ROWS, Palette


@pytest.fixture
def pal():
    p = Palette()
    # give every square a different, in-gamut color
    for i, (r, c) in enumerate(p.squares()):
        p.colors[f'{r},{c}'] = [0.45 + 0.015 * i, 0.03 + 0.001 * i, (37 * i) % 360]
    assert all(p.in_gamut(*sq) for sq in p.squares())
    return p


def test_squares():
    assert len(Palette.squares()) == len(ROWS) * NCOL
    assert Palette.squares(row='Vivid') == [('Vivid', c) for c in range(NCOL)]
    assert Palette.squares(col=2) == [(r, 2) for r in ROWS]


def test_switching_model_never_changes_colors(pal):
    before = dict(pal.colors)
    for model in ['HSL', 'HSV', 'OKLCH', 'HSL']:
        pal.model = model
        for r, c in pal.squares():
            pal.values(r, c)
    assert pal.colors == before
    assert not pal.dirty


@pytest.mark.parametrize('model', list(MODELS))
def test_writing_back_shown_values_keeps_color(pal, model):
    pal.model = model
    hex_before = {sq: pal.hex(*sq) for sq in pal.squares()}
    for sq in pal.squares():
        pal.set_values(*sq, pal.values(*sq))
    assert {sq: pal.hex(*sq) for sq in pal.squares()} == hex_before


@pytest.mark.parametrize('model', list(MODELS))
def test_row_edit_changes_only_that_row(pal, model):
    pal.model = model
    before = dict(pal.colors)
    pal.set_channel(pal.squares(row='Earth'), 2, 40)
    changed = {k for k in pal.colors if pal.colors[k] != before[k]}
    assert changed == {f'Earth,{c}' for c in range(NCOL)}
    assert all(pal.values('Earth', c)[2] == pytest.approx(40, abs=0.05) for c in range(NCOL))
    assert pal.dirty


def test_column_hue_edit(pal):
    pal.set_channel(pal.squares(col=4), 0, 123)
    assert all(pal.oklch(r, 4)[2] == pytest.approx(123) for r in ROWS)


def test_hsl_edit_of_out_of_gamut_square_is_reported(pal):
    pal.colors['Vivid,0'] = [0.5, 0.37, 150]
    assert not pal.in_gamut('Vivid', 0)
    pal.model = 'HSL'
    assert pal.set_channel([('Vivid', 0), ('Vivid', 1)], 0, 200) == 1
    assert pal.in_gamut('Vivid', 0)


def test_oklch_edit_of_out_of_gamut_square_is_not_clipped(pal):
    pal.colors['Vivid,0'] = [0.5, 0.37, 150]
    assert pal.set_channel([('Vivid', 0)], 0, 200) == 0
    assert pal.oklch('Vivid', 0)[1] == pytest.approx(0.37)


def test_grey_keeps_hue_when_edited_in_hsl(pal):
    pal.colors['Pastel,0'] = [0.5, 0.0, 77]
    pal.model = 'HSL'
    pal.set_channel([('Pastel', 0)], 2, 60)
    assert pal.oklch('Pastel', 0)[2] == 77


def test_gradient_hatches_where_any_square_leaves_gamut(pal):
    pal.model = 'OKLCH'
    row = pal.squares(row='Vivid')
    own = pal.gradient(('Vivid', 0), [('Vivid', 0)], 1)
    shared = pal.gradient(('Vivid', 0), row, 1)
    assert len(shared) == len(own) == 48
    # chroma steps that fit all nine hues are a subset of those that fit the selected square
    assert all(o is not None for (_, _, s), (_, _, o) in zip(shared, own) if s is not None)
    assert sum(s is None for *_, s in shared) >= sum(o is None for *_, o in own)
    assert shared[0][2] is not None  # zero chroma is always in gamut


def test_save_and_load(pal, tmp_path):
    pal.colors['Vivid,0'] = [0.5, 0.37, 150]
    pal.model = 'HSV'
    pal.dirty = True
    f = tmp_path / 'palette.json'
    pal.save(f)
    assert not pal.dirty
    data = json.loads(f.read_text())
    assert data['out_of_gamut'] == ['Vivid,0']
    assert data['hex']['Vivid'][0] == pal.mapped_hex('Vivid', 0)  # never null
    loaded = Palette.load(f)
    assert loaded.colors == pal.colors and loaded.model == 'HSV' and not loaded.dirty


def test_load_rejects_incomplete_file(tmp_path):
    f = tmp_path / 'palette.json'
    f.write_text(json.dumps({'colors': {'Vivid,0': [0.5, 0.1, 0]}}))
    with pytest.raises(ValueError):
        Palette.load(f)


def test_replace_with(pal):
    other = Palette(model='HSL')
    pal.dirty = True
    pal.replace_with(other)
    assert pal.colors == other.colors and pal.model == 'HSL' and not pal.dirty
