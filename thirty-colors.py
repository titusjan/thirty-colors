"""27-color palette editor (NiceGUI).

Palette logic lives in palette.py, color math in color_models.py.

Install:  uv sync
Run:      uv run thirty-colors.py   (opens http://localhost:8080)
"""
import math
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import plotly.graph_objects as go
from nicegui import events, ui

from color_models import COLOR_MODELS
from palette import NUM_COLUMNS, ROW_NAMES, Gradient, Palette, Square

SAVE_PATH = Path(__file__).with_name('palette.json')
PLOT_DELAY = 0.3  # seconds without changes before the plots are redrawn
OUT_OF_GAMUT_PATTERN = 'repeating-linear-gradient(45deg,#bbb 0 4px,#eee 4px 8px)'
GRID_STYLE = 'grid-template-columns: 5rem repeat(9, minmax(0, 1fr)) 9rem 9rem'


def _initial_palette() -> Palette:
    """The saved palette if there is a readable one, otherwise placeholder colors."""
    if SAVE_PATH.exists():
        try:
            return Palette.load(SAVE_PATH)
        except (ValueError, KeyError) as error:
            print(f'Could not read {SAVE_PATH} ({error}); starting with placeholder colors.')
    return Palette()


# The palette lives at module level, so it survives a browser refresh. Every browser tab
# shows the same palette; a tab only redraws when you use it.
PALETTE = _initial_palette()


def css_gradient(gradient: Gradient) -> str:
    """CSS background for a slider bar: the gradient's colors over a hatch for out-of-gamut steps."""
    parts = [f'{hex_code or "transparent"} {100 * start:.2f}% {100 * end:.2f}%'
             for start, end, hex_code in gradient]
    return f'background: linear-gradient(90deg,{",".join(parts)}), {OUT_OF_GAMUT_PATTERN};'


def number_format(step: float) -> str:
    """printf-style format for a number box, with more decimals for small steps."""
    return '%.3f' if step < 0.1 else '%.1f'


def confirm(question: str, action_label: str, on_yes: Callable[[], None]) -> None:
    """Show a dialog and call on_yes only when the user confirms."""
    with ui.dialog() as dialog, ui.card():
        ui.label(question)
        with ui.row().classes('w-full justify-end'):
            ui.button('Cancel', on_click=dialog.close).props('flat')

            def yes() -> None:
                """Close the dialog and do the action."""
                dialog.close()
                on_yes()
            ui.button(action_label, on_click=yes)
    dialog.on('hide', dialog.delete)  # don't keep old dialogs around
    dialog.open()


@dataclass
class ChannelControl:
    """Number box + slider + gradient bar for one channel of one or more squares."""
    number_input: ui.number
    gradient_bar: ui.element
    channel_index: int
    edited_squares: Callable[[], list[Square]]  # the squares this control changes


class Editor:
    """The user interface of one browser tab."""

    def __init__(self, palette: Palette):
        self.palette = palette
        self.selected_square: Square = ('Vivid', 0)
        self.busy = False  # suppresses change events while controls are being filled in
        self.plots_need_redraw = True
        self.last_change_time = 0.0
        self.build = ui.refreshable(self._build)
        self.build()
        ui.timer(0.1, self._plot_timer)

    # ------------------------------------------------------------ controls
    def channel_control(self, label: str, channel_index: int, edited_squares: Callable[[], list[Square]],
                        width: str = 'w-full') -> ChannelControl:
        """Create a number box + slider + gamut-aware gradient bar that edits edited_squares()."""
        channel = COLOR_MODELS[self.palette.color_model].channels[channel_index]
        with ui.column().classes(f'gap-0 min-w-0 {width}'):
            number_input = ui.number(label, min=channel.minimum, max=channel.maximum, step=channel.step,
                                     format=number_format(channel.step)).props('dense').classes('w-full')
            gradient_bar = ui.element('div').classes('w-full h-3 rounded')
            slider = ui.slider(min=channel.minimum, max=channel.maximum, step=channel.step) \
                .props('dense').classes('w-full')
        slider.bind_value(number_input)

        def changed(event: events.ValueChangeEventArguments) -> None:
            """Apply a new value from the number box or slider to the edited squares."""
            if event.value is None or self.busy:
                return
            num_clipped = self.palette.set_channel(edited_squares(), channel_index, event.value)
            if num_clipped:
                ui.notify(f'{num_clipped} square(s) were outside sRGB; editing in {self.palette.color_model} '
                          'brought them into gamut (chroma reduced).', type='warning')
            self.refresh()
        number_input.on_value_change(changed)
        return ChannelControl(number_input, gradient_bar, channel_index, edited_squares)

    def fill_control(self, control: ChannelControl, drawn_square: Square) -> None:
        """Show drawn_square's value in the control and redraw its gradient bar."""
        value = self.palette.channel_values(*drawn_square)[control.channel_index]
        control.number_input.set_value(round(value, 3))
        gradient = self.palette.gradient(drawn_square, control.edited_squares(), control.channel_index)
        control.gradient_bar.style(replace=css_gradient(gradient))

    # ------------------------------------------------------------ layout
    def _build(self) -> None:
        """Create all UI elements; called again (via self.build.refresh) when the model changes."""
        palette = self.palette
        channels = COLOR_MODELS[palette.color_model].channels
        with ui.row().classes('items-center gap-4'):
            ui.select(list(COLOR_MODELS), value=palette.color_model, label='Color model',
                      on_change=self.change_color_model).classes('w-40')
            ui.button('Save', on_click=self.ask_save)
            ui.button('Load', on_click=self.ask_load).props('outline')
            self.unsaved_label = ui.label('● Unsaved changes').classes('text-sm text-orange-600')
            ui.label('Hatched = outside sRGB').classes('text-sm text-gray-500')
        self.square_elements: dict[Square, ui.element] = {}
        self.hue_controls: list[ChannelControl] = []
        self.row_controls: dict[str, list[ChannelControl]] = {}
        with ui.element('div').classes('grid gap-2 items-end w-full').style(GRID_STYLE):
            ui.label('')
            for col in range(NUM_COLUMNS):
                self.hue_controls.append(
                    self.channel_control(f'Hue {col + 1}', 0, lambda col=col: palette.squares(col=col)))
            ui.label('')
            ui.label('')
            for row in ROW_NAMES:
                ui.label(row).classes('font-bold self-center')
                for col in range(NUM_COLUMNS):
                    square_element = ui.element('div').classes('w-full h-16 rounded cursor-pointer')
                    square_element.on('click', lambda row=row, col=col: self.select(row, col))
                    self.square_elements[row, col] = square_element
                self.row_controls[row] = [
                    self.channel_control(channels[index].name, index, lambda row=row: palette.squares(row=row))
                    for index in (1, 2)]
        with ui.card().classes('w-full'):
            self.panel_title = ui.label().classes('font-bold')
            with ui.row().classes('items-start gap-6'):
                self.swatch = ui.element('div').classes('w-24 h-24 rounded')
                self.info_markdown = ui.markdown()
                with ui.column():
                    ui.label('Edit this square only').classes('text-sm text-gray-500')
                    with ui.row():
                        self.square_controls = [
                            self.channel_control(channels[index].name, index, lambda: [self.selected_square],
                                                 width='w-40')
                            for index in range(3)]
        self.plots: dict[tuple[str, str], ui.plotly] = {}
        with ui.grid(columns=2).classes('w-full'):
            for mode in ('dark', 'light'):
                for kind in ('line', 'scatter'):
                    self.plots[mode, kind] = ui.plotly(go.Figure()).classes('w-full h-80')
        self.refresh()
        self.last_change_time = 0.0  # draw the plots right away

    # ------------------------------------------------------------ refresh
    def refresh(self) -> None:
        """Update squares, controls and info panel to the palette; schedule a plot redraw."""
        palette = self.palette
        selected_row, selected_col = self.selected_square
        self.busy = True
        for (row, col), square_element in self.square_elements.items():
            hex_code = palette.hex(row, col)
            outline = 'outline: 3px solid #2563eb;' if (row, col) == self.selected_square else ''
            square_element.style(replace=f'background:{hex_code or OUT_OF_GAMUT_PATTERN};{outline}')
            square_element.props(f'title="{hex_code or "outside sRGB"}"')
        for col, control in enumerate(self.hue_controls):
            self.fill_control(control, (selected_row, col))
        for row in ROW_NAMES:
            for control in self.row_controls[row]:
                self.fill_control(control, (row, selected_col))
        for control in self.square_controls:
            self.fill_control(control, self.selected_square)
        self.update_panel()
        self.unsaved_label.set_visibility(palette.dirty)
        self.busy = False
        self.plots_need_redraw, self.last_change_time = True, time.monotonic()

    def update_panel(self) -> None:
        """Fill the info panel of the selected square."""
        palette = self.palette
        row, col = self.selected_square
        hex_code, mapped_hex_code = palette.hex(row, col), palette.mapped_hex(row, col)
        self.panel_title.set_text(f'Selected: {row}, column {col + 1}')
        self.swatch.style(replace=f'background:{hex_code or OUT_OF_GAMUT_PATTERN}')
        lightness, chroma, hue = palette.oklch(row, col)
        rgb = palette.mapped_rgb(row, col)
        lines = [f'**Hex** `{hex_code}`' if hex_code else
                 f'**Outside the sRGB gamut**, shown in plots as `{mapped_hex_code}` (chroma reduced)',
                 f'**OKLCH (stored)** L {lightness * 100:.1f}, C {chroma:.3f}, H {hue:.1f}',
                 f'**RGB** {", ".join(str(round(x * 255)) for x in rgb)}']
        for model_name in ('HSL', 'HSV'):
            values = palette.channel_values(row, col, color_model=model_name)
            lines.append(f'**{model_name}** ' + ', '.join(
                f'{channel.name[0]} {value:.1f}'
                for channel, value in zip(COLOR_MODELS[model_name].channels, values)))
        self.info_markdown.set_content('  \n'.join(lines))

    def _plot_timer(self) -> None:
        """Redraw the plots only when the values have not changed for PLOT_DELAY seconds."""
        if self.plots_need_redraw and time.monotonic() - self.last_change_time >= PLOT_DELAY:
            self.plots_need_redraw = False
            self.update_plots()

    def update_plots(self) -> None:
        """Line and scatter examples. Traces are shuffled (fixed seed) and overlap, so every color
        ends up next to many others, not only its neighbors in the palette."""
        x_values = [index / 10 for index in range(101)]
        for mode, rows, background, foreground in (('dark', ['Pastel', 'Vivid'], '#000000', '#ffffff'),
                                                   ('light', ['Earth', 'Vivid'], '#ffffff', '#000000')):
            rng = random.Random(1)  # same seed every redraw, so the plots don't jump around
            traces = [(f'{row} {col + 1}', self.palette.mapped_hex(row, col))
                      for row in rows for col in range(NUM_COLUMNS)]
            rng.shuffle(traces)
            layout = dict(paper_bgcolor=background, plot_bgcolor=background, font=dict(color=foreground),
                          showlegend=False, margin=dict(l=40, r=10, t=30, b=30),
                          xaxis=dict(gridcolor='#808080', zeroline=False),
                          yaxis=dict(gridcolor='#808080', zeroline=False))
            lines = []
            for name, hex_code in traces:
                # sum of two sines with random frequency and phase: smooth, crossing curves
                frequency1, frequency2 = rng.uniform(0.3, 0.8), rng.uniform(0.9, 1.6)
                phase1, phase2, amplitude = rng.uniform(0, 6.3), rng.uniform(0, 6.3), rng.uniform(0.5, 1.0)
                y_values = [amplitude * math.sin(frequency1 * x + phase1) + 0.4 * math.sin(frequency2 * x + phase2)
                            for x in x_values]
                lines.append(go.Scatter(x=x_values, y=y_values, mode='lines', name=name,
                                        line=dict(color=hex_code, width=2)))
            points = []
            for name, hex_code in traces:
                center_x, center_y = rng.uniform(0, 3), rng.uniform(0, 3)  # centers close together: clusters overlap
                points.append(go.Scatter(x=[rng.gauss(center_x, 0.4) for _ in range(25)],
                                         y=[rng.gauss(center_y, 0.4) for _ in range(25)],
                                         mode='markers', name=name, marker=dict(color=hex_code, size=8)))
            title = f'{mode.capitalize()} mode: {" + ".join(rows)}'
            self.plots[mode, 'line'].update_figure(go.Figure(lines, layout=dict(layout, title=title)))
            self.plots[mode, 'scatter'].update_figure(
                go.Figure(points, layout=dict(layout, title=f'{mode.capitalize()} mode: scatter')))

    # ------------------------------------------------------------ actions
    def select(self, row: str, col: int) -> None:
        """Make (row, col) the selected square."""
        self.selected_square = (row, col)
        self.refresh()

    def change_color_model(self, event: events.ValueChangeEventArguments) -> None:
        """Switch the color model used for editing and rebuild the UI."""
        self.palette.color_model = event.value  # colors are stored in OKLCH, so nothing is converted
        self.build.refresh()

    def ask_save(self) -> None:
        """Ask for confirmation, then save the palette."""
        question = f'Save the palette to {SAVE_PATH.name}?'
        if SAVE_PATH.exists():
            question += ' This overwrites the saved palette.'
        confirm(question, 'Save', self.save)

    def save(self) -> None:
        """Save the palette to SAVE_PATH."""
        self.palette.save(SAVE_PATH)
        self.refresh()
        ui.notify(f'Saved to {SAVE_PATH}')

    def ask_load(self) -> None:
        """Ask for confirmation, then load the saved palette."""
        if not SAVE_PATH.exists():
            ui.notify(f'No saved palette yet ({SAVE_PATH.name} does not exist)')
            return
        question = f'Load the palette from {SAVE_PATH.name}?'
        if self.palette.dirty:
            question += ' Your unsaved changes will be lost.'
        confirm(question, 'Load', self.load)

    def load(self) -> None:
        """Replace the palette with the one in SAVE_PATH."""
        try:
            self.palette.replace_with(Palette.load(SAVE_PATH))
        except (ValueError, KeyError) as error:
            ui.notify(f'Could not load {SAVE_PATH.name}: {error}', type='negative')
            return
        self.build.refresh()
        ui.notify('Loaded')


def main() -> None:
    """Build the page for one browser tab."""
    ui.page_title('Palette editor')
    Editor(PALETTE)


if __name__ in {'__main__', '__mp_main__'}:
    ui.run(main, title='Palette editor', reload=False)
