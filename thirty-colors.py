"""27-color palette editor (NiceGUI). Color math lives in color_models.py.

Install:  uv sync
Run:      uv run thirty-colors.py   (opens http://localhost:8080)
"""
import json
import math
import random
import time
from pathlib import Path

import plotly.graph_objects as go
from nicegui import ui

from color_models import MODELS, gamut_map_oklch, oklch_to_rgb, rgb_to_oklch, to_hex

ROWS = ['Pastel', 'Vivid', 'Earth']
NCOL = 9
SAVE = Path(__file__).with_name('palette.json')
STEPS = 48  # gradient resolution

# ---------------------------------------------------------------- state
# Reference storage: every square is stored as OKLCH [L (0..1), C, H (deg)].
# The selected color model only changes how values are shown and edited.
def default_state():
    # Neutral placeholders only (evenly spaced hues, one L and C) -- tune them yourself.
    return dict(model='OKLCH',
                colors={f'{r},{c}': [0.6, 0.1, c * 360 / NCOL] for r in ROWS for c in range(NCOL)})

def _load():
    if SAVE.exists():
        data = json.loads(SAVE.read_text())
        if 'colors' in data:
            return dict(model=data.get('model', 'OKLCH'), colors=data['colors'])
    return default_state()

state = _load()
sel = {'row': 'Vivid', 'col': 0}
ui_refs = {}
busy = {'on': False}  # suppresses change events while controls are being filled in
plots_due = {'dirty': False, 't': 0.0}  # plots are redrawn once edits pause (see plot_timer)
PLOT_DELAY = 0.3  # seconds without changes before the plots are redrawn

def oklch(r, c):
    return state['colors'][f'{r},{c}']

def rgb_of(r, c):
    """sRGB 0..1, or None when outside the sRGB gamut."""
    L, C, H = oklch(r, c)
    return oklch_to_rgb(H, C, L * 100)

def mapped_rgb(r, c):
    """sRGB of the square, brought into gamut by lowering chroma if needed."""
    return gamut_map_oklch(*oklch(r, c))

def values(r, c):
    """(hue, a, b) of a square in the current model."""
    L, C, H = oklch(r, c)
    if state['model'] == 'OKLCH':
        return (H, C, L * 100)
    v = MODELS[state['model']]['frm'](*mapped_rgb(r, c))
    return v

def set_values(r, c, v):
    """Store (hue, a, b) given in the current model, converted to OKLCH."""
    old = oklch(r, c)
    if state['model'] == 'OKLCH':
        H, C, L = v
        new = [L / 100, C, H % 360]
    else:
        L, C, H = rgb_to_oklch(*MODELS[state['model']]['to'](*v))
        new = [L, C, H if C > 1e-4 else old[2]]  # keep hue of greys
    state['colors'][f'{r},{c}'] = [round(x, 6) for x in new]

def set_channel(squares, i, val):
    if state['model'] != 'OKLCH':
        n = sum(rgb_of(r, c) is None for r, c in squares)
        if n:
            ui.notify(f'{n} square(s) were outside sRGB; editing in {state["model"]} brought them '
                      'into gamut (chroma reduced).', type='warning')
    for r, c in squares:
        v = list(values(r, c)); v[i] = val
        set_values(r, c, v)

def color_of(r, c):
    return to_hex(rgb_of(r, c))

def palette():
    return {r: [color_of(r, c) for c in range(NCOL)] for r in ROWS}

def gradient(base, idx):
    """CSS gradient varying channel idx of `base`; out-of-gamut parts are left transparent."""
    m = MODELS[state['model']]
    _, lo, hi, _ = m['ch'][idx]
    stops = []
    for k in range(STEPS):
        v = list(base)
        a, b = lo + (hi - lo) * k / STEPS, lo + (hi - lo) * (k + 1) / STEPS
        v[idx] = (a + b) / 2
        col = to_hex(m['to'](*v)) or 'transparent'
        stops.append(f'{col} {100 * k / STEPS:.2f}% {100 * (k + 1) / STEPS:.2f}%')
    return f'background: linear-gradient(90deg,{",".join(stops)}), {HATCH};'

HATCH = 'repeating-linear-gradient(45deg,#bbb 0 4px,#eee 4px 8px)'

# ---------------------------------------------------------------- UI helpers
def channel_control(label, idx, setter):
    """Number box + slider with gamut-aware gradient. Returns (number, slider, bar)."""
    _, lo, hi, step = MODELS[state['model']]['ch'][idx]
    with ui.column().classes('gap-0 w-40'):
        num = ui.number(label, min=lo, max=hi, step=step, format='%.3f' if step < 1 else '%.1f') \
            .props('dense').classes('w-full')
        bar = ui.element('div').classes('w-full h-3 rounded')
        sld = ui.slider(min=lo, max=hi, step=step).props('dense').classes('w-full')
    sld.bind_value(num)

    def changed(e):
        if e.value is None or busy['on']:
            return
        setter(e.value)
        refresh()
    num.on_value_change(changed)
    return num, sld, bar

def fill(ctl, v, i):
    num, _, bar = ctl
    num.set_value(round(v[i], 3))
    bar.style(replace=gradient(v, i))

# ---------------------------------------------------------------- refresh
def refresh():
    if not ui_refs:
        return
    busy['on'] = True
    pal = palette()
    for r in ROWS:
        for c in range(NCOL):
            hx = pal[r][c]
            ring = 'outline: 3px solid #2563eb;' if (r, c) == (sel['row'], sel['col']) else ''
            ui_refs['sq'][r, c].style(replace=f'background:{hx or HATCH};{ring}').props(f'title="{hx or 'outside sRGB'}"')
    # Column hue controls show the selected row; row controls show the selected column.
    for c in range(NCOL):
        fill(ui_refs['hue'][c], values(sel['row'], c), 0)
    for r in ROWS:
        for i in (1, 2):
            fill(ui_refs['row'][r][i], values(r, sel['col']), i)
    update_panel()
    busy['on'] = False
    plots_due.update(dirty=True, t=time.monotonic())

def plot_timer():
    """Redraw the plots only when the values have not changed for PLOT_DELAY seconds."""
    if plots_due['dirty'] and time.monotonic() - plots_due['t'] >= PLOT_DELAY and ui_refs:
        plots_due['dirty'] = False
        update_plots(palette())

def update_panel():
    p = ui_refs['panel']
    r, c = sel['row'], sel['col']
    v = values(r, c)
    rgb = rgb_of(r, c)
    hx = to_hex(rgb)
    p['title'].set_text(f'Selected: {r}, column {c + 1}')
    p['swatch'].style(replace=f'background:{hx or HATCH}')
    L, C, H = oklch(r, c)
    lines = [f'**Hex** `{hx}`' if hx else f'**Outside the sRGB gamut**, shown in plots as `{to_hex(mapped_rgb(r, c))}` (chroma reduced)',
             f'**OKLCH (stored)** L {L * 100:.1f}, C {C:.3f}, H {H:.1f}']
    crgb = rgb or mapped_rgb(r, c)
    lines.append(f'**RGB** {", ".join(str(round(x * 255)) for x in crgb)}')
    for name in ('HSL', 'HSV'):
        m = MODELS[name]
        lines.append(f'**{name}** ' + ', '.join(f'{ch[0][0]} {x:.1f}' for ch, x in zip(m['ch'], m['frm'](*crgb))))
    p['info'].set_content('  \n'.join(lines))
    for i, ctl in enumerate(p['ctl']):
        fill(ctl, v, i)

def update_plots(pal):
    """Line and scatter examples. Traces are shuffled (fixed seed) and overlap, so every color
    ends up next to many others, not only its neighbors in the palette."""
    xs = [i / 10 for i in range(101)]
    for mode, rows, bg, fg in (('dark', ['Pastel', 'Vivid'], '#000000', '#ffffff'),
                               ('light', ['Earth', 'Vivid'], '#ffffff', '#000000')):
        rnd = random.Random(1)  # same seed every redraw, so the plots don't jump around
        cols = [(f'{r} {c + 1}', pal[r][c] or to_hex(mapped_rgb(r, c))) for r in rows for c in range(NCOL)]
        rnd.shuffle(cols)
        layout = dict(paper_bgcolor=bg, plot_bgcolor=bg, font=dict(color=fg), showlegend=False,
                      margin=dict(l=40, r=10, t=30, b=30),
                      xaxis=dict(gridcolor='#808080', zeroline=False),
                      yaxis=dict(gridcolor='#808080', zeroline=False))
        lines = []
        for n, h in cols:
            # sum of two sines with random frequency and phase: smooth, crossing curves
            f1, f2 = rnd.uniform(0.3, 0.8), rnd.uniform(0.9, 1.6)
            p1, p2, amp = rnd.uniform(0, 6.3), rnd.uniform(0, 6.3), rnd.uniform(0.5, 1.0)
            ys = [amp * math.sin(f1 * x + p1) + 0.4 * math.sin(f2 * x + p2) for x in xs]
            lines.append(go.Scatter(x=xs, y=ys, mode='lines', name=n, line=dict(color=h, width=2)))
        line = go.Figure(lines, layout=dict(layout, title=f'{mode.capitalize()} mode: {" + ".join(rows)}'))
        points = []
        for n, h in cols:
            cx, cy = rnd.uniform(0, 3), rnd.uniform(0, 3)  # cluster centers close together: clusters overlap
            points.append(go.Scatter(x=[rnd.gauss(cx, 0.4) for _ in range(25)],
                                     y=[rnd.gauss(cy, 0.4) for _ in range(25)],
                                     mode='markers', name=n, marker=dict(color=h, size=8)))
        sc = go.Figure(points, layout=dict(layout, title=f'{mode.capitalize()} mode: scatter'))
        ui_refs['plots'][mode, 'line'].update_figure(line)
        ui_refs['plots'][mode, 'scatter'].update_figure(sc)

# ---------------------------------------------------------------- actions
def select(r, c):
    sel.update(row=r, col=c)
    refresh()

def change_model(e):
    state['model'] = e.value  # colors are stored in OKLCH, so nothing is converted
    build.refresh()

def save():
    out = dict(state, hex=palette())
    SAVE.write_text(json.dumps(out, indent=2))
    ui.notify(f'Saved to {SAVE}')

def load():
    state.clear(); state.update(_load())
    build.refresh()
    ui.notify('Loaded')

# ---------------------------------------------------------------- layout
@ui.refreshable
def build():
    ui_refs.clear()
    ui_refs.update(sq={}, hue=[], row={}, plots={}, panel={})
    with ui.row().classes('items-center gap-4'):
        ui.select(list(MODELS), value=state['model'], label='Color model',
                  on_change=change_model).classes('w-40')
        ui.button('Save', on_click=save)
        ui.button('Load', on_click=load).props('outline')
        ui.label('Hatched = outside sRGB').classes('text-sm text-gray-500')
    with ui.grid(columns=NCOL + 3).classes('items-end gap-2'):
        ui.label('')
        for c in range(NCOL):
            ui_refs['hue'].append(channel_control(f'Hue {c + 1}', 0,
                                                  lambda v, c=c: set_channel([(r, c) for r in ROWS], 0, v)))
        ui.label(''); ui.label('')
        ch = MODELS[state['model']]['ch']
        for r in ROWS:
            ui.label(r).classes('font-bold self-center')
            for c in range(NCOL):
                sq = ui.element('div').classes('w-full h-16 rounded cursor-pointer')
                sq.on('click', lambda r=r, c=c: select(r, c))
                ui_refs['sq'][r, c] = sq
            ui_refs['row'][r] = {i: channel_control(ch[i][0], i,
                                                    lambda v, r=r, i=i: set_channel([(r, c) for c in range(NCOL)], i, v))
                                 for i in (1, 2)}
    with ui.card().classes('w-full'):
        p = ui_refs['panel']
        p['title'] = ui.label().classes('font-bold')
        with ui.row().classes('items-start gap-6'):
            p['swatch'] = ui.element('div').classes('w-24 h-24 rounded')
            p['info'] = ui.markdown()
            with ui.column():
                ui.label('Edit this square only').classes('text-sm text-gray-500')
                with ui.row():
                    p['ctl'] = [channel_control(ch[i][0], i,
                                                lambda v, i=i: set_channel([(sel['row'], sel['col'])], i, v))
                                for i in range(3)]
    with ui.grid(columns=2).classes('w-full'):
        for mode in ('dark', 'light'):
            for kind in ('line', 'scatter'):
                ui_refs['plots'][mode, kind] = ui.plotly(go.Figure()).classes('w-full h-80')
    ui.timer(0.1, plot_timer)
    refresh()
    plots_due['t'] = 0.0  # draw the first plots right away

ui.page_title('Palette editor')
build()
ui.run(title='Palette editor', reload=False)
