"""27-color palette editor (NiceGUI).

Palette logic lives in palette.py, color math in color_models.py.

Install:  uv sync
Run:      uv run thirty-colors.py   (opens http://localhost:8080)
"""
import math
import random
import time
from pathlib import Path

import plotly.graph_objects as go
from nicegui import ui

from color_models import MODELS
from palette import NCOL, ROWS, Palette

SAVE = Path(__file__).with_name('palette.json')
PLOT_DELAY = 0.3  # seconds without changes before the plots are redrawn
HATCH = 'repeating-linear-gradient(45deg,#bbb 0 4px,#eee 4px 8px)'
GRID = 'grid-template-columns: 5rem repeat(9, minmax(0, 1fr)) 9rem 9rem'


def _initial_palette():
    if SAVE.exists():
        try:
            return Palette.load(SAVE)
        except (ValueError, KeyError) as e:
            print(f'Could not read {SAVE} ({e}); starting with placeholder colors.')
    return Palette()


# The palette lives at module level, so it survives a browser refresh. Every browser tab
# shows the same palette; a tab only redraws when you use it.
PALETTE = _initial_palette()


def css_gradient(stops):
    parts = [f'{h or "transparent"} {100 * a:.2f}% {100 * b:.2f}%' for a, b, h in stops]
    return f'background: linear-gradient(90deg,{",".join(parts)}), {HATCH};'


def number_format(step):
    return '%.3f' if step < 0.1 else '%.1f'


def confirm(question, action_label, on_yes):
    """Show a dialog and call on_yes only when the user confirms."""
    with ui.dialog() as dialog, ui.card():
        ui.label(question)
        with ui.row().classes('w-full justify-end'):
            ui.button('Cancel', on_click=dialog.close).props('flat')

            def yes():
                dialog.close()
                on_yes()
            ui.button(action_label, on_click=yes)
    dialog.on('hide', dialog.delete)  # don't keep old dialogs around
    dialog.open()


class Editor:
    """The user interface of one browser tab."""

    def __init__(self, pal: Palette):
        self.pal = pal
        self.sel = ('Vivid', 0)
        self.busy = False  # suppresses change events while controls are being filled in
        self.plots_dirty, self.plots_t = True, 0.0
        self.build = ui.refreshable(self._build)
        self.build()
        ui.timer(0.1, self._plot_timer)

    # ------------------------------------------------------------ controls
    def channel_control(self, label, i, squares_fn, width='w-full'):
        """Number box + slider + gamut-aware gradient bar. squares_fn() gives the squares it edits."""
        _, lo, hi, step = MODELS[self.pal.model]['ch'][i]
        with ui.column().classes(f'gap-0 min-w-0 {width}'):
            num = ui.number(label, min=lo, max=hi, step=step, format=number_format(step)) \
                .props('dense').classes('w-full')
            bar = ui.element('div').classes('w-full h-3 rounded')
            sld = ui.slider(min=lo, max=hi, step=step).props('dense').classes('w-full')
        sld.bind_value(num)

        def changed(e):
            if e.value is None or self.busy:
                return
            clipped = self.pal.set_channel(squares_fn(), i, e.value)
            if clipped:
                ui.notify(f'{clipped} square(s) were outside sRGB; editing in {self.pal.model} '
                          'brought them into gamut (chroma reduced).', type='warning')
            self.refresh()
        num.on_value_change(changed)
        return dict(num=num, bar=bar, i=i, squares=squares_fn)

    def fill(self, ctl, base):
        ctl['num'].set_value(round(self.pal.values(*base)[ctl['i']], 3))
        ctl['bar'].style(replace=css_gradient(self.pal.gradient(base, ctl['squares'](), ctl['i'])))

    # ------------------------------------------------------------ layout
    def _build(self):
        pal = self.pal
        ch = MODELS[pal.model]['ch']
        with ui.row().classes('items-center gap-4'):
            ui.select(list(MODELS), value=pal.model, label='Color model',
                      on_change=self.change_model).classes('w-40')
            ui.button('Save', on_click=self.ask_save)
            ui.button('Load', on_click=self.ask_load).props('outline')
            self.unsaved = ui.label('● Unsaved changes').classes('text-sm text-orange-600')
            ui.label('Hatched = outside sRGB').classes('text-sm text-gray-500')
        self.sq, self.hue, self.row = {}, [], {}
        with ui.element('div').classes('grid gap-2 items-end w-full').style(GRID):
            ui.label('')
            for c in range(NCOL):
                self.hue.append(self.channel_control(f'Hue {c + 1}', 0, lambda c=c: pal.squares(col=c)))
            ui.label('')
            ui.label('')
            for r in ROWS:
                ui.label(r).classes('font-bold self-center')
                for c in range(NCOL):
                    sq = ui.element('div').classes('w-full h-16 rounded cursor-pointer')
                    sq.on('click', lambda r=r, c=c: self.select(r, c))
                    self.sq[r, c] = sq
                self.row[r] = [self.channel_control(ch[i][0], i, lambda r=r: pal.squares(row=r)) for i in (1, 2)]
        with ui.card().classes('w-full'):
            self.title = ui.label().classes('font-bold')
            with ui.row().classes('items-start gap-6'):
                self.swatch = ui.element('div').classes('w-24 h-24 rounded')
                self.info = ui.markdown()
                with ui.column():
                    ui.label('Edit this square only').classes('text-sm text-gray-500')
                    with ui.row():
                        self.single = [self.channel_control(ch[i][0], i, lambda: [self.sel], width='w-40')
                                       for i in range(3)]
        self.plots = {}
        with ui.grid(columns=2).classes('w-full'):
            for mode in ('dark', 'light'):
                for kind in ('line', 'scatter'):
                    self.plots[mode, kind] = ui.plotly(go.Figure()).classes('w-full h-80')
        self.refresh()
        self.plots_t = 0.0  # draw the plots right away

    # ------------------------------------------------------------ refresh
    def refresh(self):
        pal, (sr, sc) = self.pal, self.sel
        self.busy = True
        for (r, c), el in self.sq.items():
            hx = pal.hex(r, c)
            ring = 'outline: 3px solid #2563eb;' if (r, c) == self.sel else ''
            el.style(replace=f'background:{hx or HATCH};{ring}')
            el.props(f'title="{hx or "outside sRGB"}"')
        for c, ctl in enumerate(self.hue):
            self.fill(ctl, (sr, c))
        for r in ROWS:
            for ctl in self.row[r]:
                self.fill(ctl, (r, sc))
        for ctl in self.single:
            self.fill(ctl, self.sel)
        self.update_panel()
        self.unsaved.set_visibility(pal.dirty)
        self.busy = False
        self.plots_dirty, self.plots_t = True, time.monotonic()

    def update_panel(self):
        pal, (r, c) = self.pal, self.sel
        hx, mapped = pal.hex(r, c), pal.mapped_hex(r, c)
        self.title.set_text(f'Selected: {r}, column {c + 1}')
        self.swatch.style(replace=f'background:{hx or HATCH}')
        L, C, H = pal.oklch(r, c)
        rgb = pal.mapped_rgb(r, c)
        lines = [f'**Hex** `{hx}`' if hx else
                 f'**Outside the sRGB gamut**, shown in plots as `{mapped}` (chroma reduced)',
                 f'**OKLCH (stored)** L {L * 100:.1f}, C {C:.3f}, H {H:.1f}',
                 f'**RGB** {", ".join(str(round(x * 255)) for x in rgb)}']
        for name in ('HSL', 'HSV'):
            vals = pal.values(r, c, model=name)
            lines.append(f'**{name}** ' + ', '.join(
                f'{ch[0][0]} {x:.1f}' for ch, x in zip(MODELS[name]['ch'], vals)))
        self.info.set_content('  \n'.join(lines))

    def _plot_timer(self):
        """Redraw the plots only when the values have not changed for PLOT_DELAY seconds."""
        if self.plots_dirty and time.monotonic() - self.plots_t >= PLOT_DELAY:
            self.plots_dirty = False
            self.update_plots()

    def update_plots(self):
        """Line and scatter examples. Traces are shuffled (fixed seed) and overlap, so every color
        ends up next to many others, not only its neighbors in the palette."""
        xs = [i / 10 for i in range(101)]
        for mode, rows, bg, fg in (('dark', ['Pastel', 'Vivid'], '#000000', '#ffffff'),
                                   ('light', ['Earth', 'Vivid'], '#ffffff', '#000000')):
            rnd = random.Random(1)  # same seed every redraw, so the plots don't jump around
            cols = [(f'{r} {c + 1}', self.pal.mapped_hex(r, c)) for r in rows for c in range(NCOL)]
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
            points = []
            for n, h in cols:
                cx, cy = rnd.uniform(0, 3), rnd.uniform(0, 3)  # centers close together: clusters overlap
                points.append(go.Scatter(x=[rnd.gauss(cx, 0.4) for _ in range(25)],
                                         y=[rnd.gauss(cy, 0.4) for _ in range(25)],
                                         mode='markers', name=n, marker=dict(color=h, size=8)))
            title = f'{mode.capitalize()} mode: {" + ".join(rows)}'
            self.plots[mode, 'line'].update_figure(go.Figure(lines, layout=dict(layout, title=title)))
            self.plots[mode, 'scatter'].update_figure(
                go.Figure(points, layout=dict(layout, title=f'{mode.capitalize()} mode: scatter')))

    # ------------------------------------------------------------ actions
    def select(self, r, c):
        self.sel = (r, c)
        self.refresh()

    def change_model(self, e):
        self.pal.model = e.value  # colors are stored in OKLCH, so nothing is converted
        self.build.refresh()

    def ask_save(self):
        q = f'Save the palette to {SAVE.name}?'
        if SAVE.exists():
            q += ' This overwrites the saved palette.'
        confirm(q, 'Save', self.save)

    def save(self):
        self.pal.save(SAVE)
        self.refresh()
        ui.notify(f'Saved to {SAVE}')

    def ask_load(self):
        if not SAVE.exists():
            ui.notify(f'No saved palette yet ({SAVE.name} does not exist)')
            return
        q = f'Load the palette from {SAVE.name}?'
        if self.pal.dirty:
            q += ' Your unsaved changes will be lost.'
        confirm(q, 'Load', self.load)

    def load(self):
        try:
            self.pal.replace_with(Palette.load(SAVE))
        except (ValueError, KeyError) as e:
            ui.notify(f'Could not load {SAVE.name}: {e}', type='negative')
            return
        self.build.refresh()
        ui.notify('Loaded')


def main():
    ui.page_title('Palette editor')
    Editor(PALETTE)


if __name__ in {'__main__', '__mp_main__'}:
    ui.run(main, title='Palette editor', reload=False)
