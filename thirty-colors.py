"""27-color palette editor (NiceGUI).

Palette logic lives in palette.py, color math in color_models.py.

Install:  uv sync
Run:      uv run thirty-colors.py   (opens http://localhost:8080)
"""
import html
import math
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import plotly.graph_objects as go
from nicegui import events, ui

import color_models
from color_models import COLOR_MODELS
from palette import (NUM_COLUMNS, ROW_NAMES, Gradient, Palette, Square, squares_in_column,
                     squares_in_row)

SAVE_PATH = Path(__file__).with_name('state.toml')
PLOT_DELAY = 0.3  # seconds without changes before the plots are redrawn
GRADIENT_DELAY = 0.3  # seconds without changes before the slider gradient bars are redrawn
EDIT_INTERVAL = 0.05  # seconds between applying edits from the sliders and number boxes
OUT_OF_GAMUT_PATTERN = 'repeating-linear-gradient(45deg,#bbb 0 4px,#eee 4px 8px)'
# Laid over OUT_OF_GAMUT_PATTERN where an offset bar's color would be clipped: a darker hatch
CLIPPED_OVERLAY = 'rgba(0,0,0,0.45)'
NAME_LIGHTNESS = 0.7  # text in the squares is black above this OKLCH lightness, else white
# Number box classes of an offset beyond its slider range (see Editor._refresh)
BEYOND_RANGE_PROPS = 'input-class="text-orange-8" label-color="orange-8"'
OUT_OF_GAMUT_PLOT_COLOR = '#808080'  # colors outside sRGB are plotted gray, dotted or open
INFO_COLUMN_WIDTH = '16rem'  # width of each of the two text columns in the info panel
# row names, the columns, a copy of column 1 (to compare it with column 9), two row sliders
GRID_STYLE = 'grid-template-columns: 5rem repeat(10, minmax(0, 1fr)) 9rem 9rem'
COPY_BORDER_WIDTH = '2px'
COPY_BORDER = f'border: {COPY_BORDER_WIDTH} dashed #9ca3af;'  # marks the copy of column 1
# Gaps of the grid; the distances between neighboring squares need wider gaps to fit in
GRID_GAPS = 'column-gap: 0.5rem; row-gap: 0.5rem'
GRID_GAPS_WITH_DISTANCES = 'column-gap: 2rem; row-gap: 1.25rem'
DISTANCE_SCALE = 100  # ΔE OK is shown × 100, with one decimal


def _initial_palette() -> Palette:
    """The saved palette if there is a readable one, otherwise placeholder colors."""
    if SAVE_PATH.exists():
        try:
            return Palette.load(SAVE_PATH)
        except (ValueError, KeyError) as error:
            print(f'Could not read {SAVE_PATH} ({error}); starting with placeholder colors.')
    return Palette.with_placeholder_colors()


# The palette lives at module level, so it survives a browser refresh. Every browser tab
# shows the same palette; a tab only redraws when you use it.
shared_palette = _initial_palette()


def css_gradient(gradient: Gradient) -> str:
    """CSS background for a slider bar: the gradient's colors over a hatch, which shows where a
    color is outside sRGB, and darker where it is clipped."""
    parts = []
    for band in gradient:
        color = band.hex_code or (CLIPPED_OVERLAY if band.clipped else 'transparent')
        parts.append(f'{color} {100 * band.start:.2f}% {100 * band.end:.2f}%')
    return f'background: linear-gradient(90deg,{",".join(parts)}), {OUT_OF_GAMUT_PATTERN};'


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


class Slider(ui.slider):
    """A slider that does not get its own changes sent back from the server, like ui.number.

    Otherwise, when the server lags behind, the echoes of older positions make the thumb jump
    back while dragging, or move back and forth after it is released."""
    LOOPBACK = False


class ControlKind(Enum):
    """What a channel control changes, and which square's color its bar shows."""
    COLUMN = 'column'  # grid slider: the baseline hue of one column; drawn with the selected row
    ROW = 'row'  # grid slider: a baseline channel of one row; drawn with the selected column
    ABSOLUTE = 'absolute'  # one channel of the color of the selected square
    OFFSET = 'offset'  # one channel of the offset of the selected square


@dataclass
class Edit:
    """A new value from the slider or number box of a channel control."""
    color_model: str  # the color model in which the value is given
    control: 'ChannelControl'
    square: Square  # the selected square when the value was given
    value: float


@dataclass
class SquareView:
    """The elements that show one square of the grid; column 1 has a second one, its copy."""
    element: ui.element
    text: ui.row  # name_label and value_label
    name_label: ui.label
    value_label: ui.label
    is_copy: bool


@dataclass
class ChannelControl:
    """Number box + slider + gradient bar for one channel of one or more squares."""
    container: ui.column
    number_input: ui.number
    slider: ui.slider
    gradient_bar: ui.element
    kind: ControlKind
    channel_index: int
    row: str = ''  # the row of a ROW control; not used by the other kinds
    col: int = 0  # the column of a COLUMN control; not used by the other kinds


class Editor:
    """The user interface of one browser tab."""

    def __init__(self, palette: Palette):
        self._palette = palette
        self._selected_square: Square = ('Vivid', 0)
        self._busy = False  # suppresses change events while controls are being filled in
        self._plots_need_redraw = True
        self._gradients_need_redraw = False
        self._last_change_time = 0.0
        # Edits that came in since the last one was applied. Only the latest is applied, so the
        # app never falls behind while a slider is dragged.
        self._pending_edits: list[Edit] = []
        self._build = ui.refreshable(self._create_ui)
        self._build()
        ui.timer(EDIT_INTERVAL, self._apply_latest_edit)
        ui.timer(0.1, self._idle_timer)

    # ------------------------------------------------------------ controls
    def _channel_control(self, label: str, kind: ControlKind, channel_index: int, row: str = '',
                         col: int = 0, width: str = 'w-full') -> ChannelControl:
        """Create a number box + slider + gamut-aware gradient bar of the given kind; `row` is
        only used for ROW controls and `col` only for COLUMN controls.

        The number box and slider are not bound to each other, because a slider keeps its value
        within its range: an offset beyond the range (see Palette.offset) would be cut back by
        the slider and then stored. The number box of an offset therefore has no limits."""
        model = COLOR_MODELS[self._palette.color_model]
        is_offset = kind == ControlKind.OFFSET
        channel = (model.offset_channels() if is_offset else model.channels)[channel_index]
        limits = {} if is_offset else {'min': channel.minimum, 'max': channel.maximum}
        with ui.column().classes(f'gap-0 min-w-0 {width}') as container:
            number_input = ui.number(label, step=channel.step, format=f'%.{channel.decimals}f',
                                     **limits).props('dense').classes('w-full')
            gradient_bar = ui.element('div').classes('w-full h-3 rounded')
            slider = Slider(min=channel.minimum, max=channel.maximum, step=channel.step,
                            value=channel.minimum) \
                .props('dense').classes('w-full')
        control = ChannelControl(container, number_input, slider, gradient_bar, kind,
                                 channel_index, row, col)

        def slider_moved(event: events.ValueChangeEventArguments) -> None:
            """Show a value from the slider in the number box, which queues it (see changed)."""
            if not self._busy:
                number_input.set_value(event.value)

        def changed(event: events.ValueChangeEventArguments) -> None:
            """Queue a new value from the number box or slider; see _apply_latest_edit()."""
            if event.value is None or self._busy:  # value is None while the number box is empty
                return
            self._pending_edits.append(Edit(self._palette.color_model, control,
                                            self._selected_square, event.value))
        slider.on_value_change(slider_moved)
        number_input.on_value_change(changed)
        return control

    def _edited_squares(self, control: ChannelControl) -> list[Square]:
        """The squares that a channel control changes."""
        match control.kind:
            case ControlKind.COLUMN:
                return squares_in_column(control.col)
            case ControlKind.ROW:
                return squares_in_row(control.row)
        return [self._selected_square]

    def _drawn_square(self, control: ChannelControl) -> Square:
        """The square whose color a channel control's bar is drawn with (see
        Palette.grid_gradient for the grid sliders), and whose value an absolute or offset
        control shows."""
        selected_row, selected_col = self._selected_square
        match control.kind:
            case ControlKind.COLUMN:
                return selected_row, control.col
            case ControlKind.ROW:
                return control.row, selected_col
        return self._selected_square

    def _apply_latest_edit(self) -> None:
        """Apply the latest queued edit and drop the older ones.

        The gradient bars are redrawn later (see _idle_timer), because they take most of the
        time; the squares, numbers and info panel are updated right away."""
        if not self._pending_edits:
            return
        edit = self._pending_edits[-1]
        self._pending_edits.clear()
        if edit.color_model != self._palette.color_model:
            return  # the model was switched before the edit could be applied
        control, (row, col) = edit.control, edit.square
        match control.kind:
            case ControlKind.COLUMN:
                self._palette.set_column_hue(control.col, edit.value)
            case ControlKind.ROW:
                self._palette.set_row_value(control.row, control.channel_index, edit.value)
            case ControlKind.ABSOLUTE:
                self._palette.set_channel([(row, col)], control.channel_index, edit.value)
            case ControlKind.OFFSET:
                self._palette.set_offset(row, col, control.channel_index, edit.value)
        self._refresh(draw_gradients=False)

    def _visible_controls(self) -> list[ChannelControl]:
        """All visible channel controls: the absolute ones, plus the grid and offset sliders
        (not in RGB)."""
        if not COLOR_MODELS[self._palette.color_model].has_hue:
            return list(self._absolute_controls)
        return (self._hue_controls + sum(self._row_controls.values(), [])
                + self._absolute_controls + self._offset_controls)

    def _draw_gradients(self) -> None:
        """Redraw the gradient bars of all visible channel controls."""
        palette = self._palette
        for control in self._visible_controls():
            square, index = self._drawn_square(control), control.channel_index
            match control.kind:
                case ControlKind.COLUMN | ControlKind.ROW:
                    gradient = palette.grid_gradient(square, self._edited_squares(control), index)
                case ControlKind.ABSOLUTE:
                    gradient = palette.absolute_gradient(square, index)
                case ControlKind.OFFSET:
                    gradient = palette.offset_gradient(square, index)
            control.gradient_bar.style(replace=css_gradient(gradient))
        self._gradients_need_redraw = False

    # ------------------------------------------------------------ layout
    def _create_ui(self) -> None:
        """Create all UI elements; called again (via self._build.refresh) when the model changes."""
        palette = self._palette
        model = COLOR_MODELS[palette.color_model]
        channels = model.channels
        with ui.row().classes('items-center gap-4 w-full'):
            ui.select(list(COLOR_MODELS), value=palette.color_model, label='Color model',
                      on_change=self._change_color_model).classes('w-40')
            ui.button('Save', on_click=self._ask_save)
            ui.button('Load', on_click=self._ask_load).props('outline')
            self._unsaved_label = ui.label('● Unsaved changes').classes('text-sm text-orange-600')
            self._out_of_gamut_label = ui.label().classes('text-sm text-orange-600')
            ui.space()
            ui.checkbox('Show names', value=palette.show_names,
                        on_change=self._show_names_changed)
            ui.checkbox(f'Show {model.value_letters}', value=palette.show_values,
                        on_change=self._show_values_changed)
            ui.checkbox('Show distances', value=palette.show_distances,
                        on_change=self._show_distances_changed)
            ui.button('Reset offsets', on_click=self._ask_reset_offsets).props('outline')
        self._square_views: dict[Square, list[SquareView]] = {}
        self._hue_controls: list[ChannelControl] = []
        self._row_controls: dict[str, list[ChannelControl]] = {}
        # (square, neighbor, label): ΔE OK between neighbors, in the gap between their squares
        self._distance_labels: list[tuple[Square, Square, ui.label]] = []
        with ui.element('div').classes('grid items-end w-full') as self._grid:
            ui.label('')
            for col in range(NUM_COLUMNS):
                self._hue_controls.append(
                    self._channel_control(f'Hue {col + 1}', ControlKind.COLUMN, 0, col=col))
            ui.label('Column 1').classes('text-xs text-gray-500')
            ui.label('')
            ui.label('')
            for row in ROW_NAMES:
                ui.label(row).classes('font-bold self-center')
                for position, col in enumerate(list(range(NUM_COLUMNS)) + [0]):
                    is_copy = (row, col) in self._square_views
                    view = self._square_view(row, col, is_copy)
                    self._square_views.setdefault((row, col), []).append(view)
                    self._add_distance_labels(view.element, row, col, position)
                self._row_controls[row] = [
                    self._channel_control(channels[index].name, ControlKind.ROW, index, row=row)
                    for index in (1, 2)]
        grid_controls = self._hue_controls + sum(self._row_controls.values(), [])
        with ui.card().classes('w-full'):
            self._name_input = ui.input('Name', on_change=self._name_changed) \
                .props('dense').classes('w-64 font-bold')
            with ui.row().classes('items-start gap-6'):
                self._swatch = ui.element('div').classes('w-24 h-24 rounded')
                # Fixed widths, so the sliders next to it never move.
                with ui.row().classes('gap-4 no-wrap'):
                    # first column: models derived from OkLab and Munsell, second: the others
                    self._info_columns = [ui.markdown().style(f'width: {INFO_COLUMN_WIDTH}')
                                          for _ in range(2)]
                with ui.column():
                    self._absolute_controls_label = ui.label().classes('text-sm')
                    with ui.row():
                        self._absolute_controls = [
                            self._channel_control(channels[index].name, ControlKind.ABSOLUTE,
                                                  index, width='w-40')
                            for index in range(3)]
                    offset_label = ui.label('Offset of this square from the grid sliders') \
                        .classes('text-sm text-gray-500')
                    with ui.row() as offset_row:
                        self._offset_controls = [
                            self._channel_control(channel.name, ControlKind.OFFSET, index,
                                                  width='w-40')
                            for index, channel in enumerate(model.offset_channels())]
        if not model.has_hue:
            # RGB: no hue, so the grid and offset sliders have no meaning. They are hidden but
            # keep their space, so the squares don't move.
            for element in [control.container for control in grid_controls] + [offset_label,
                                                                                 offset_row]:
                element.style('visibility: hidden')
        self._plots: dict[tuple[str, str], ui.plotly] = {}
        self._plot_checkboxes: dict[tuple[str, str], ui.checkbox] = {}
        with ui.grid(columns=2).classes('w-full'):
            for mode in ('dark', 'light'):
                with ui.row().classes('col-span-2 items-center gap-2'):
                    ui.label(f'Rows in the {mode} mode plots:').classes('text-sm')
                    for row in ROW_NAMES:
                        self._plot_checkboxes[mode, row] = ui.checkbox(
                            row, value=row in palette.plot_rows(mode),
                            on_change=lambda mode=mode: self._plot_rows_changed(mode))
                for kind in ('line', 'scatter'):
                    self._plots[mode, kind] = ui.plotly(go.Figure()).classes('w-full h-80')
        self._refresh()
        self._last_change_time = 0.0  # draw the plots right away

    # ------------------------------------------------------------ refresh
    def _refresh(self, draw_gradients: bool = True) -> None:
        """Update squares, controls and info panel to the palette; schedule a plot redraw.

        With draw_gradients False, the gradient bars are redrawn later, by _idle_timer()."""
        palette = self._palette
        self._busy = True
        for (row, col), views in self._square_views.items():
            hex_code = palette.hex(row, col)
            outline = 'outline: 3px solid #2563eb;' if (row, col) == self._selected_square else ''
            for view in views:
                view.element.style(replace=f'background:{hex_code or OUT_OF_GAMUT_PATTERN};'
                                           f'{outline}{COPY_BORDER if view.is_copy else ""}')
            self._update_square_text(row, col)
        self._update_distances()
        model = COLOR_MODELS[palette.color_model]
        for control in self._visible_controls():
            # A square without values in this model (outside sRGB, see has_channel_values) leaves
            # the number box empty and hides the slider's thumb, and a control that can't change
            # any square is disabled.
            has_value, value = self._shown_value(control)
            if has_value:
                decimals = model.channels[control.channel_index].decimals
                value = round(value, decimals) + 0.0  # + 0.0 turns -0.0 into 0.0
                control.number_input.set_value(value)
                control.slider.set_value(value)  # the slider keeps it within its range
            else:
                control.number_input.set_value(None)
            control.slider.classes(**{'remove' if has_value else 'add': 'no-thumb'})
            enabled = self._can_edit(control)
            control.number_input.set_enabled(enabled)
            control.slider.set_enabled(enabled)
            if control.kind == ControlKind.OFFSET:
                self._mark_beyond_range(control, has_value and not (
                    control.slider.min <= value <= control.slider.max))
        if draw_gradients:
            self._draw_gradients()
        else:
            self._gradients_need_redraw = True
        self._update_panel()
        self._unsaved_label.set_visibility(palette.dirty)
        num_out_of_gamut = palette.num_out_of_gamut()
        self._out_of_gamut_label.set_text(
            f'{num_out_of_gamut} color{"" if num_out_of_gamut == 1 else "s"} outside sRGB')
        self._out_of_gamut_label.set_visibility(num_out_of_gamut > 0)
        self._busy = False
        self._plots_need_redraw, self._last_change_time = True, time.monotonic()

    def _shown_value(self, control: ChannelControl) -> tuple[bool, float]:
        """(True, value) with the value that a control shows, or (False, 0.0) when it has none:
        for a square without values in the model (see Palette.has_channel_values)."""
        palette = self._palette
        row, col = self._drawn_square(control)
        match control.kind:
            case ControlKind.COLUMN:
                return True, palette.column_hue(control.col)
            case ControlKind.ROW:
                return True, palette.row_value(control.row, control.channel_index)
            case ControlKind.ABSOLUTE:
                if palette.has_channel_values(row, col, palette.color_model):
                    values = palette.channel_values(row, col, palette.color_model)
                    return True, values[control.channel_index]
            case ControlKind.OFFSET:
                if palette.has_offset(row, col):
                    return True, palette.offset(row, col)[control.channel_index]
        return False, 0.0

    def _can_edit(self, control: ChannelControl) -> bool:
        """True when a control can change something: a grid slider always can, the others only
        when the selected square has values or an offset in the model (see Palette.has_offset)."""
        palette = self._palette
        match control.kind:
            case ControlKind.ABSOLUTE:
                return palette.has_channel_values(*self._selected_square, palette.color_model)
            case ControlKind.OFFSET:
                return palette.has_offset(*self._selected_square)
        return True

    def _mark_beyond_range(self, control: ChannelControl, beyond_range: bool) -> None:
        """Show an offset beyond its slider range in orange, with a tooltip that says so.

        Such an offset comes from the absolute sliders; the slider's thumb then stays at the
        end of its range."""
        name = control.number_input.props['label']
        half_range = f'±{control.slider.max:g}'
        if beyond_range:
            control.number_input.props(
                f'{BEYOND_RANGE_PROPS} title="{name}: beyond the slider range of {half_range}"')
        else:
            control.number_input.props(remove='input-class label-color')
            control.number_input.props(f'title="{name}: slider range {half_range}"')

    def _update_panel(self) -> None:
        """Fill the info panel of the selected square."""
        palette = self._palette
        row, col = self._selected_square
        hex_code = palette.hex(row, col)
        self._name_input.set_value(palette.name(row, col))  # _busy: doesn't call _name_changed
        self._swatch.style(replace=f'background:{hex_code or OUT_OF_GAMUT_PATTERN}')
        # only used for colors outside sRGB, behind every value that is not the exact color
        note = ' (chroma reduced)' if color_models.USE_GAMUT_MAPPING else ''
        lines_per_column: tuple[list[str], list[str]] = ([], [])
        for model_name, model in COLOR_MODELS.items():
            if not palette.has_channel_values(row, col, model_name):
                text = 'outside sRGB'
            else:
                values = palette.channel_values(row, col, model_name)
                text = model.format_values(values) + ('' if hex_code or model_name == 'OKLCH'
                                                      else note)
            lines_per_column[model.panel_column].append(f'**{model_name}** {text}')
        if hex_code:
            lines_per_column[1].append(f'**Hex** `{hex_code}`')
        elif color_models.USE_GAMUT_MAPPING:
            lines_per_column[1].append(f'**Hex** `{palette.mapped_hex(row, col)}`{note}')
        else:
            lines_per_column[1].append('**Hex** outside sRGB')
        for info_column, lines in zip(self._info_columns, lines_per_column):
            info_column.set_content('  \n'.join(lines))
        # A color outside sRGB that the current model can't reach (see ColorModel.can_reach),
        # which is not expected in practice except for HSL, HSV, HWB and RGB.
        can_edit = palette.has_channel_values(row, col, palette.color_model)
        self._absolute_controls_label.set_text(
            'Edit this square only' if can_edit else
            f'Outside sRGB and out of reach of {palette.color_model}: edit it in OKLCH')
        self._absolute_controls_label.classes(
            replace='text-sm ' + ('text-gray-500' if can_edit else 'text-orange-600'))

    def _idle_timer(self) -> None:
        """Redraw the gradient bars and the plots once the values have not changed for
        GRADIENT_DELAY and PLOT_DELAY seconds, respectively."""
        idle_time = time.monotonic() - self._last_change_time
        if self._gradients_need_redraw and idle_time >= GRADIENT_DELAY:
            self._draw_gradients()
        if self._plots_need_redraw and idle_time >= PLOT_DELAY:
            self._plots_need_redraw = False
            self._update_plots()

    def _update_plots(self) -> None:
        """Line and scatter examples. Traces are shuffled (fixed seed) and overlap, so every color
        ends up next to many others, not only its neighbors in the palette."""
        x_values = [index / 10 for index in range(101)]
        plot_modes = (('dark', '#000000', '#ffffff'), ('light', '#ffffff', '#000000'))
        for mode, background, foreground in plot_modes:
            rows = self._palette.plot_rows(mode)
            rng = random.Random(1)  # same seed every redraw, so the plots don't jump around
            traces = [(f'{row} {col + 1}', self._plot_color(row, col))
                      for row in rows for col in range(NUM_COLUMNS)]
            rng.shuffle(traces)
            layout = dict(paper_bgcolor=background, plot_bgcolor=background,
                          font=dict(color=foreground), showlegend=False,
                          margin=dict(l=40, r=10, t=30, b=30),
                          xaxis=dict(gridcolor='#808080', zeroline=False),
                          yaxis=dict(gridcolor='#808080', zeroline=False))
            lines = []
            for name, hex_code in traces:
                # sum of two sines with random frequency and phase: smooth, crossing curves
                frequency1, frequency2 = rng.uniform(0.3, 0.8), rng.uniform(0.9, 1.6)
                phase1, phase2 = rng.uniform(0, 6.3), rng.uniform(0, 6.3)
                amplitude = rng.uniform(0.5, 1.0)
                y_values = [amplitude * math.sin(frequency1 * x + phase1)
                            + 0.4 * math.sin(frequency2 * x + phase2) for x in x_values]
                line_style = dict(color=hex_code or OUT_OF_GAMUT_PLOT_COLOR, width=2)
                if hex_code is None:
                    line_style['dash'] = 'dot'
                lines.append(go.Scatter(x=x_values, y=y_values, mode='lines', name=name,
                                        line=line_style))
            points = []
            for name, hex_code in traces:
                # centers close together, so the clusters overlap
                center_x, center_y = rng.uniform(0, 3), rng.uniform(0, 3)
                points.append(go.Scatter(x=[rng.gauss(center_x, 0.4) for _ in range(25)],
                                         y=[rng.gauss(center_y, 0.4) for _ in range(25)],
                                         mode='markers', name=name,
                                         marker=dict(
                                             color=hex_code or OUT_OF_GAMUT_PLOT_COLOR, size=8,
                                             symbol='circle' if hex_code else 'circle-open')))
            title = f'{mode.capitalize()} mode: {" + ".join(rows) or "no rows"}'
            self._plots[mode, 'line'].update_figure(
                go.Figure(lines, layout=dict(layout, title=title)))
            self._plots[mode, 'scatter'].update_figure(
                go.Figure(points, layout=dict(layout, title=f'{mode.capitalize()} mode: scatter')))

    def _plot_color(self, row: str, col: int) -> str | None:
        """Hex code with which a square is plotted. None for a color outside sRGB, which is then
        plotted as a gray dotted line or gray open circles; with USE_GAMUT_MAPPING, such a color
        is plotted in its gamut-mapped version instead."""
        if color_models.USE_GAMUT_MAPPING:
            return self._palette.mapped_hex(row, col)
        return self._palette.hex(row, col)

    # ------------------------------------------------------------ actions
    def _select(self, row: str, col: int) -> None:
        """Make (row, col) the selected square."""
        self._selected_square = (row, col)
        self._refresh()

    def _change_color_model(self, event: events.ValueChangeEventArguments) -> None:
        """Switch the color model used for editing and rebuild the UI."""
        self._palette.color_model = event.value
        self._build.refresh()

    def _add_distance_labels(self, square_element: ui.element, row: str, col: int,
                             position: int) -> None:
        """Add labels for the distances to the square at the right (column 9: the copy of column
        1) and to the square below, in the gaps of the grid. position is the column in the grid,
        0..NUM_COLUMNS (the copy of column 1)."""
        label_classes = 'absolute text-xs text-gray-700 flex items-center justify-center'
        with square_element:
            if position < NUM_COLUMNS:
                label = ui.label().classes(label_classes).style(
                    'left: 100%; top: 0; bottom: 0; width: 2rem')
                self._distance_labels.append(((row, col), (row, (col + 1) % NUM_COLUMNS), label))
            row_index = ROW_NAMES.index(row)
            if row_index < len(ROW_NAMES) - 1:
                # Positions are relative to the inside of the border, so the copy of column 1
                # needs its border width added to line up with the other squares.
                border = COPY_BORDER_WIDTH if position == NUM_COLUMNS else '0px'
                label = ui.label().classes(label_classes).style(
                    f'top: calc(100% + {border}); left: -{border}; right: -{border}; '
                    'height: 1.25rem')
                self._distance_labels.append(((row, col), (ROW_NAMES[row_index + 1], col), label))

    def _update_distances(self) -> None:
        """Fill in the distances between neighboring squares, or hide them, and set the gaps of
        the grid to match."""
        show_distances = self._palette.show_distances
        self._grid.style(replace=f'{GRID_STYLE}; '
                                 f'{GRID_GAPS_WITH_DISTANCES if show_distances else GRID_GAPS}')
        for square, neighbor, label in self._distance_labels:
            label.set_text(f'{self._palette.distance(square, neighbor) * DISTANCE_SCALE:.1f}')
            label.set_visibility(show_distances)

    def _show_distances_changed(self, event: events.ValueChangeEventArguments) -> None:
        """Show or hide the distances between neighboring squares."""
        self._palette.show_distances = event.value
        self._update_distances()
        self._unsaved_label.set_visibility(self._palette.dirty)

    def _square_view(self, row: str, col: int, is_copy: bool) -> SquareView:
        """Create the elements of a square in the grid; clicking it selects the square."""
        element = ui.element('div').classes(
            'relative w-full h-16 rounded cursor-pointer flex items-center')
        element.on('click', lambda: self._select(row, col))
        with element:
            with ui.row().classes('w-full px-2 no-wrap items-center justify-between gap-1') as text:
                # at most two lines (names are one or two words), cut off with '…'
                name_label = ui.label().classes(
                    'text-sm font-medium leading-tight line-clamp-2 break-words')
                # one line per channel of the selected color model
                value_label = ui.label().classes(
                    'text-xs leading-tight text-left whitespace-pre shrink-0')
        return SquareView(element, text, name_label, value_label, is_copy)

    def _update_square_text(self, row: str, col: int) -> None:
        """Write a square's name and its values in the selected model in it, in black or white
        depending on its lightness, and its name in its tooltip with the hex code."""
        palette = self._palette
        hex_code = palette.hex(row, col)
        model_name = palette.color_model
        values = ('\n'.join(COLOR_MODELS[model_name].value_lines(
            palette.channel_values(row, col, model_name)))
            if palette.has_channel_values(row, col, model_name) else '')
        lightness = palette.oklch(row, col)[0]
        text_color = '#000000' if lightness > NAME_LIGHTNESS else '#ffffff'
        for view in self._square_views[row, col]:
            view.element.props(f'title="{html.escape(palette.name(row, col))}'
                               f': {hex_code or "outside sRGB"}"')
            view.name_label.set_text(palette.name(row, col))
            view.value_label.set_text(values)
            view.text.style(replace=f'color: {text_color}')
            view.name_label.set_visibility(palette.show_names)
            view.value_label.set_visibility(palette.show_values)

    def _name_changed(self, event: events.ValueChangeEventArguments) -> None:
        """Rename the selected square while the user types its name."""
        if self._busy:
            return
        row, col = self._selected_square
        self._palette.set_name(row, col, event.value or '')
        self._update_square_text(row, col)
        self._unsaved_label.set_visibility(self._palette.dirty)

    def _show_names_changed(self, event: events.ValueChangeEventArguments) -> None:
        """Show or hide the names in the squares of the grid."""
        self._palette.show_names = event.value
        for views in self._square_views.values():
            for view in views:
                view.name_label.set_visibility(event.value)
        self._unsaved_label.set_visibility(self._palette.dirty)

    def _show_values_changed(self, event: events.ValueChangeEventArguments) -> None:
        """Show or hide the values in the selected color model in the squares of the grid."""
        self._palette.show_values = event.value
        for views in self._square_views.values():
            for view in views:
                view.value_label.set_visibility(event.value)
        self._unsaved_label.set_visibility(self._palette.dirty)

    def _plot_rows_changed(self, mode: str) -> None:
        """Store the rows checked for a mode's plots, and redraw the plots right away."""
        self._palette.set_plot_rows(mode, [row for row in ROW_NAMES
                                           if self._plot_checkboxes[mode, row].value])
        self._unsaved_label.set_visibility(self._palette.dirty)
        self._plots_need_redraw, self._last_change_time = True, 0.0

    def _ask_reset_offsets(self) -> None:
        """Ask for confirmation, then set the offsets of all squares to zero."""
        confirm('Reset the offsets of all squares to zero? Every color becomes its baseline '
                '(the grid sliders).', 'Reset', self._reset_offsets)

    def _reset_offsets(self) -> None:
        """Set the offsets of all squares to zero."""
        self._palette.reset_offsets()
        self._pending_edits.clear()  # they were meant for the colors before the reset
        self._refresh()

    def _ask_save(self) -> None:
        """Ask for confirmation, then save the palette."""
        question = f'Save the palette to {SAVE_PATH.name}?'
        if SAVE_PATH.exists():
            question += ' This overwrites the saved palette.'
        confirm(question, 'Save', self._save)

    def _save(self) -> None:
        """Save the palette to SAVE_PATH."""
        self._palette.save(SAVE_PATH)
        self._refresh()
        ui.notify(f'Saved to {SAVE_PATH}')

    def _ask_load(self) -> None:
        """Ask for confirmation, then load the saved palette."""
        if not SAVE_PATH.exists():
            ui.notify(f'No saved palette yet ({SAVE_PATH.name} does not exist)')
            return
        question = f'Load the palette from {SAVE_PATH.name}?'
        if self._palette.dirty:
            question += ' Your unsaved changes will be lost.'
        confirm(question, 'Load', self._load)

    def _load(self) -> None:
        """Replace the palette with the one in SAVE_PATH."""
        try:
            self._palette.replace_with(Palette.load(SAVE_PATH))
            self._pending_edits.clear()  # they were meant for the palette before loading
        except (ValueError, KeyError) as error:
            ui.notify(f'Could not load {SAVE_PATH.name}: {error}', type='negative')
            return
        self._build.refresh()
        ui.notify('Loaded')


def main() -> None:
    """Build the page for one browser tab."""
    ui.page_title('Palette editor')
    ui.add_css('.no-thumb .q-slider__thumb, .no-thumb .q-slider__selection '
               '{ visibility: hidden; }')
    Editor(shared_palette)


if __name__ in {'__main__', '__mp_main__'}:
    ui.run(main, title='Palette editor', reload=False)
