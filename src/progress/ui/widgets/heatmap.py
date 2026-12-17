"""Widget de mapa de atividade (12 semanas x 7 dias) em Cairo + alternativa em lista por data."""

from __future__ import annotations

from datetime import date
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from progress.constants import (
    HEATMAP_DAYS,
    HEATMAP_GREEN_COLORS,
    HEATMAP_MONO_COLORS,
    HEATMAP_WEEKS,
    PALETTE,
    WEEKDAY_NAMES_SHORT,
)
from progress.domain.dates import format_date_br, format_int_br, format_minutes_hm
from progress.domain.models import AreaProgress


MONTH_ABBR_PT = ("", "Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez")


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def _format_pct_br(actual: int, goal: int) -> str:
    if goal <= 0:
        return "—"
    pct = (actual * 100.0) / goal
    if abs(pct - round(pct)) < 0.05:
        return f"{int(round(pct))}%"
    return f"{pct:.1f}%".replace(".", ",")


def format_area_progress_tooltip(ap: AreaProgress, area_label: str) -> str:
    d_str = format_date_br(ap.local_date)
    if ap.state == "future":
        return f"{d_str} · {area_label}: Data futura"
    if ap.state == "free":
        return f"{d_str} · {area_label}: Dia livre (sem meta prevista)"

    def fmt_val(v: int) -> str:
        if ap.unit == "minutes":
            return format_minutes_hm(v)
        if ap.unit == "ml":
            return f"{format_int_br(v)} ml"
        return str(v)

    if ap.state == "extra":
        extra = f" · {ap.detail_text}" if ap.detail_text else ""
        return f"{d_str} · {area_label}: {fmt_val(ap.actual)} (sem meta · extra{extra})"

    pct_txt = _format_pct_br(ap.actual, ap.goal)
    extra = f", {ap.detail_text}" if ap.detail_text else ""
    return f"{d_str} · {area_label}: {fmt_val(ap.actual)} de {fmt_val(ap.goal)} ({pct_txt}){extra}"


class HeatmapCard(Gtk.Box):
    """Cartão com título, resumo, grade Cairo 12x7 navegável por teclado e visão em lista compacta."""

    def __init__(
        self,
        area: str,
        title: str,
        on_open_date: Callable[[date], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("surface-card")
        self.area = area
        self.title = title
        self.on_open_date = on_open_date
        self.grid: list[list[AreaProgress]] = []
        self.monochrome = False
        self.compact_list_mode = False
        self.selected_col = HEATMAP_WEEKS - 1
        self.selected_row = 0
        self.hover_col: int | None = None
        self.hover_row: int | None = None

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.title_lbl = Gtk.Label(label=title, xalign=0.0)
        self.title_lbl.add_css_class("section-title")
        self.title_lbl.set_hexpand(True)
        header.append(self.title_lbl)

        self.summary_lbl = Gtk.Label(label="0", xalign=1.0)
        self.summary_lbl.add_css_class("muted")
        self.summary_lbl.add_css_class("mono-num")
        header.append(self.summary_lbl)

        self.mode_btn = Gtk.ToggleButton(label="Lista")
        self.mode_btn.set_tooltip_text("Alternar entre grade e lista equivalente por data")
        self.mode_btn.connect("toggled", self._on_toggle_mode)
        header.append(self.mode_btn)
        self.append(header)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)

        self.drawing = Gtk.DrawingArea()
        self.drawing.set_content_width(320)
        self.drawing.set_content_height(164)
        self.drawing.set_hexpand(True)
        self.drawing.set_focusable(True)
        self.drawing.set_has_tooltip(True)
        self.drawing.set_draw_func(self._draw)
        self.drawing.update_property([Gtk.AccessibleProperty.LABEL], [f"Mapa de atividade: {title}"])

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.drawing.add_controller(motion)

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_click)
        self.drawing.add_controller(click)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key)
        self.drawing.add_controller(key_ctrl)

        self.drawing.connect("query-tooltip", self._on_query_tooltip)
        self.stack.add_named(self.drawing, "grid")

        # Lista equivalente por data para telas estreitas / leitores de tela
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(148)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.list_box = Gtk.ListBox()
        self.list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        scroll.set_child(self.list_box)
        self.stack.add_named(scroll, "list")

        self.append(self.stack)

        self.focus_info_lbl = Gtk.Label(xalign=0.0)
        self.focus_info_lbl.add_css_class("muted")
        self.focus_info_lbl.set_ellipsize(3)  # Pango.EllipsizeMode.END
        self.append(self.focus_info_lbl)

    def set_data(
        self,
        grid: list[list[AreaProgress]],
        monochrome: bool,
        today: date,
    ) -> None:
        self.grid = grid
        self.monochrome = monochrome

        # Posicionar foco inicial em hoje se presente
        for c_idx, col in enumerate(grid):
            for r_idx, ap in enumerate(col):
                if ap.local_date == today:
                    self.selected_col = c_idx
                    self.selected_row = r_idx

        total_period = sum(ap.actual for col in grid for ap in col)
        if self.area == "study":
            self.summary_lbl.set_text(f"{format_minutes_hm(total_period)} nas 12 sem.")
        elif self.area == "hydration":
            self.summary_lbl.set_text(f"{format_int_br(total_period)} ml")
        elif self.area == "workout":
            self.summary_lbl.set_text(f"{total_period} sessões")
        else:
            self.summary_lbl.set_text(f"{total_period} refeições")

        self._rebuild_list_view()
        self._update_focus_label()
        self.drawing.queue_draw()

    def set_compact_mode(self, compact: bool) -> None:
        self.mode_btn.set_active(compact)

    def _on_toggle_mode(self, btn: Gtk.ToggleButton) -> None:
        self.compact_list_mode = btn.get_active()
        self.stack.set_visible_child_name("list" if self.compact_list_mode else "grid")

    def _rebuild_list_view(self) -> None:
        while True:
            row = self.list_box.get_first_child()
            if row is None:
                break
            self.list_box.remove(row)

        flat = [ap for col in self.grid for ap in col if ap.state != "future" and (ap.actual > 0 or ap.goal > 0)]
        for ap in reversed(flat[-21:]):
            btn = Gtk.Button()
            btn.add_css_class("flat")
            lbl = Gtk.Label(label=format_area_progress_tooltip(ap, self.title), xalign=0.0)
            lbl.set_wrap(True)
            btn.set_child(lbl)
            btn.connect("clicked", lambda _b, d=ap.local_date: self.on_open_date(d))
            self.list_box.append(btn)

    def _cell_geometry(self, width: int, height: int) -> tuple[float, float, float, float]:
        label_w = 28.0
        top_pad = 16.0
        pad_x = 4.0
        avail_w = max(140.0, width - label_w - pad_x)
        avail_h = max(84.0, height - top_pad - 4.0)
        cell_w = avail_w / HEATMAP_WEEKS
        cell_h = avail_h / HEATMAP_DAYS
        size = min(cell_w, cell_h)
        gap = max(2.0, size * 0.16)
        square = max(6.0, size - gap)
        return label_w, top_pad, square, gap

    def _hit_test(self, x: float, y: float) -> tuple[int, int] | None:
        w = self.drawing.get_width()
        h = self.drawing.get_height()
        label_w, top_pad, square, gap = self._cell_geometry(w, h)
        step = square + gap
        col = int((x - label_w) // step)
        row = int((y - top_pad) // step)
        if 0 <= col < len(self.grid) and 0 <= row < HEATMAP_DAYS and x >= label_w and y >= top_pad:
            return col, row
        return None

    def _ap_at(self, col: int, row: int) -> AreaProgress | None:
        if 0 <= col < len(self.grid) and 0 <= row < len(self.grid[col]):
            return self.grid[col][row]
        return None

    def _selected_ap(self) -> AreaProgress | None:
        return self._ap_at(self.selected_col, self.selected_row)

    def _update_focus_label(self) -> None:
        if self.hover_col is not None and self.hover_row is not None:
            ap = self._ap_at(self.hover_col, self.hover_row)
        else:
            ap = self._selected_ap()
        if ap:
            self.focus_info_lbl.set_text(format_area_progress_tooltip(ap, self.title))
        else:
            self.focus_info_lbl.set_text("Sem dados no período.")

    def _draw(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        colors = HEATMAP_MONO_COLORS if self.monochrome else HEATMAP_GREEN_COLORS
        label_w, top_pad, square, gap = self._cell_geometry(width, height)
        step = square + gap

        cr.select_font_face("Sans", 0, 0)
        cr.set_font_size(10.0)
        r_txt, g_txt, b_txt = _hex_to_rgb(PALETTE["text_secondary"])

        # Cabeçalhos de mudança de mês alinhados às colunas de semana
        last_month = None
        last_drawn_x = -40.0
        for c_idx, col in enumerate(self.grid):
            if not col:
                continue
            m = col[0].local_date.month
            if m != last_month:
                x = label_w + c_idx * step
                if x - last_drawn_x >= 24.0:
                    cr.set_source_rgb(r_txt, g_txt, b_txt)
                    cr.move_to(x, 11.0)
                    cr.show_text(MONTH_ABBR_PT[m])
                    last_drawn_x = x
                last_month = m

        # Rótulos dos dias da semana
        for r_idx, day_name in enumerate(WEEKDAY_NAMES_SHORT):
            if r_idx % 2 == 0:
                cr.set_source_rgb(r_txt, g_txt, b_txt)
                cr.move_to(2.0, top_pad + r_idx * step + square * 0.78)
                cr.show_text(day_name)

        for c_idx, col in enumerate(self.grid):
            for r_idx, ap in enumerate(col):
                x = label_w + c_idx * step
                y = top_pad + r_idx * step

                if ap.state == "future":
                    hex_c = PALETTE["background"]
                elif ap.state in ("free", "extra"):
                    hex_c = PALETTE["surface_elevated"]
                else:
                    hex_c = colors[ap.level]

                rc, gc, bc = _hex_to_rgb(hex_c)
                cr.set_source_rgb(rc, gc, bc)
                cr.rectangle(x, y, square, square)
                cr.fill()

                # Ponto discreto quando há registro > 0 mas < 25%
                if ap.state == "normal" and ap.level == 0 and ap.actual > 0:
                    cr.set_source_rgb(r_txt, g_txt, b_txt)
                    cr.arc(x + square / 2.0, y + square / 2.0, max(1.6, square * 0.14), 0.0, 6.2831853)
                    cr.fill()
                elif ap.state == "future":
                    cr.set_source_rgb(*_hex_to_rgb(PALETTE["border"]))
                    cr.set_line_width(1.0)
                    cr.rectangle(x + 0.5, y + 0.5, square - 1.0, square - 1.0)
                    cr.stroke()
                elif ap.state == "free":
                    cr.set_source_rgb(r_txt, g_txt, b_txt)
                    cr.set_line_width(1.2)
                    cr.move_to(x + 3, y + square / 2)
                    cr.line_to(x + square - 3, y + square / 2)
                    cr.stroke()
                elif ap.state == "extra":
                    cr.set_source_rgb(*_hex_to_rgb(PALETTE["text_primary"]))
                    cr.set_line_width(1.5)
                    mid_x = x + square / 2
                    mid_y = y + square / 2
                    arm = max(2.5, square * 0.25)
                    cr.move_to(mid_x - arm, mid_y)
                    cr.line_to(mid_x + arm, mid_y)
                    cr.move_to(mid_x, mid_y - arm)
                    cr.line_to(mid_x, mid_y + arm)
                    cr.stroke()

                # Destaque de seleção (persiste ao mover o ponteiro) e hover discreto
                is_sel = c_idx == self.selected_col and r_idx == self.selected_row
                is_hov = c_idx == self.hover_col and r_idx == self.hover_row
                if is_sel:
                    cr.set_source_rgb(*_hex_to_rgb(PALETTE["white"]))
                    cr.set_line_width(2.0 if self.drawing.has_focus() else 1.5)
                    cr.rectangle(x - 1.0, y - 1.0, square + 2.0, square + 2.0)
                    cr.stroke()
                elif is_hov:
                    cr.set_source_rgb(*_hex_to_rgb(PALETTE["muted"]))
                    cr.set_line_width(1.0)
                    cr.rectangle(x - 0.5, y - 0.5, square + 1.0, square + 1.0)
                    cr.stroke()

    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, x: float, y: float) -> None:
        hit = self._hit_test(x, y)
        new_c, new_r = hit if hit else (None, None)
        if (new_c, new_r) != (self.hover_col, self.hover_row):
            self.hover_col, self.hover_row = new_c, new_r
            self._update_focus_label()
            self.drawing.queue_draw()

    def _on_leave(self, _ctrl: Gtk.EventControllerMotion) -> None:
        if self.hover_col is not None or self.hover_row is not None:
            self.hover_col, self.hover_row = None, None
            self._update_focus_label()
            self.drawing.queue_draw()

    def _on_click(self, _gesture: Gtk.GestureClick, _n_press: int, x: float, y: float) -> None:
        self.drawing.grab_focus()
        hit = self._hit_test(x, y)
        if hit:
            self.selected_col, self.selected_row = hit
            self._update_focus_label()
            self.drawing.queue_draw()
            ap = self._selected_ap()
            if ap:
                self.on_open_date(ap.local_date)

    def _on_key(self, _ctrl: Gtk.EventControllerKey, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> bool:
        if not self.grid:
            return False
        moved = False
        if keyval == Gdk.KEY_Left:
            self.selected_col = max(0, self.selected_col - 1)
            moved = True
        elif keyval == Gdk.KEY_Right:
            self.selected_col = min(len(self.grid) - 1, self.selected_col + 1)
            moved = True
        elif keyval == Gdk.KEY_Up:
            self.selected_row = max(0, self.selected_row - 1)
            moved = True
        elif keyval == Gdk.KEY_Down:
            self.selected_row = min(HEATMAP_DAYS - 1, self.selected_row + 1)
            moved = True
        elif keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            ap = self._selected_ap()
            if ap:
                self.on_open_date(ap.local_date)
                return True

        if moved:
            self._update_focus_label()
            self.drawing.queue_draw()
            return True
        return False

    def _on_query_tooltip(self, _widget: Gtk.Widget, x: int, y: int, keyboard_mode: bool, tooltip: Gtk.Tooltip) -> bool:
        if not keyboard_mode:
            hit = self._hit_test(float(x), float(y))
            ap = self._ap_at(*hit) if hit else None
        else:
            ap = self._selected_ap()
        if ap:
            tooltip.set_text(format_area_progress_tooltip(ap, self.title))
            return True
        return False
