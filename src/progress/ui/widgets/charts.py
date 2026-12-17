"""Gráficos Cairo para Composição por dia na tela Evolução: barras diárias e grade semanal Calistenia/Cardio."""

from __future__ import annotations

from datetime import date
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from progress.constants import HEATMAP_GREEN_COLORS, HEATMAP_MONO_COLORS, PALETTE
from progress.domain.dates import format_date_br, format_int_br, format_minutes_hm


def _hex_rgb(h: str) -> tuple[float, float, float]:
    c = h.lstrip("#")
    return (int(c[0:2], 16) / 255.0, int(c[2:4], 16) / 255.0, int(c[4:6], 16) / 255.0)


def _fmt_area_val(val: int, unit: str) -> str:
    if unit == "minutes":
        return format_minutes_hm(val)
    if unit == "ml":
        return f"{format_int_br(val)} ml"
    return f"{val} ref." if val == 1 else f"{val} refeições"


class DailyBarChart(Gtk.Box):
    """Gráfico de barras diárias com marca de referência da meta apenas nos dias aplicáveis e ação Abrir data."""

    def __init__(
        self,
        on_open_date: Callable[[date], None],
        height: int = 230,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.on_open_date = on_open_date
        self.area_key: str = "study"
        self.rows: list[dict[str, Any]] = []  # cronológica (antigo -> recente)
        self.monochrome: bool = False
        self.selected_idx: int = -1
        self._bar_rects: list[tuple[float, float, float, float]] = []

        self.drawing = Gtk.DrawingArea()
        self.drawing.set_content_width(420)
        self.drawing.set_content_height(height)
        self.drawing.set_hexpand(True)
        self.drawing.set_focusable(True)
        self.drawing.set_has_tooltip(True)
        self.drawing.set_draw_func(self._draw)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.drawing.add_controller(motion)

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_click)
        self.drawing.add_controller(click)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key)
        self.drawing.add_controller(key_ctrl)

        self.drawing.connect("query-tooltip", self._on_tooltip)
        self.append(self.drawing)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.info_lbl = Gtk.Label(xalign=0.0)
        self.info_lbl.add_css_class("muted")
        self.info_lbl.add_css_class("mono-num")
        self.info_lbl.set_hexpand(True)
        self.info_lbl.set_wrap(True)
        footer.append(self.info_lbl)

        self.open_btn = Gtk.Button(label="Abrir data")
        self.open_btn.add_css_class("flat")
        self.open_btn.connect("clicked", self._open_selected_date)
        footer.append(self.open_btn)
        self.append(footer)

    def set_data(self, area_key: str, day_rows_desc: list[dict[str, Any]], monochrome: bool = False) -> None:
        self.area_key = area_key
        self.rows = list(reversed(day_rows_desc))
        self.monochrome = monochrome
        self.selected_idx = len(self.rows) - 1 if self.rows else -1
        self.open_btn.set_sensitive(bool(self.rows))
        self._update_info()
        self.drawing.queue_draw()

    def _row_tooltip_text(self, r: dict[str, Any]) -> str:
        d_txt = format_date_br(r["date"]) + (" (Hoje · Parcial)" if r.get("is_today") else "")
        unit = str(r.get("unit") or "")
        actual = int(r.get("actual") or 0)
        goal = int(r.get("goal") or 0)
        if goal <= 0:
            base = f"{d_txt} · Sem meta prevista · Realizado: {_fmt_area_val(actual, unit)}"
        else:
            pct = int(round((actual * 100.0) / goal))
            base = f"{d_txt} · {_fmt_area_val(actual, unit)} de {_fmt_area_val(goal, unit)} ({pct}%)"
        acts = r.get("by_activity") or []
        if self.area_key == "study" and acts:
            act_txt = " | ".join(f"{n}: {format_minutes_hm(int(m))}" for n, m in acts[:4])
            return f"{base} · {act_txt}"
        return base

    def _update_info(self) -> None:
        if not self.rows or not (0 <= self.selected_idx < len(self.rows)):
            self.info_lbl.set_text("Sem datas no período selecionado.")
            return
        self.info_lbl.set_text(self._row_tooltip_text(self.rows[self.selected_idx]))

    def _draw(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        cr.set_source_rgb(*_hex_rgb(PALETTE["background"]))
        cr.rectangle(0, 0, width, height)
        cr.fill()

        cr.set_source_rgb(*_hex_rgb(PALETTE["border"]))
        cr.set_line_width(1.0)
        cr.rectangle(0.5, 0.5, width - 1.0, height - 1.0)
        cr.stroke()

        self._bar_rects = []
        if not self.rows:
            cr.select_font_face("Sans", 0, 0)
            cr.set_font_size(11.0)
            cr.set_source_rgb(*_hex_rgb(PALETTE["text_secondary"]))
            cr.move_to(16.0, height / 2.0)
            cr.show_text("Sem registros no período.")
            return

        pad_l, pad_r, pad_t, pad_b = 48.0, 14.0, 16.0, 26.0
        plot_w = max(40.0, width - pad_l - pad_r)
        plot_h = max(40.0, height - pad_t - pad_b)

        max_v = max(
            max((int(r.get("actual") or 0) for r in self.rows), default=0),
            max((int(r.get("goal") or 0) for r in self.rows), default=0),
            1,
        )

        # Grades horizontais sutis
        cr.select_font_face("Sans", 0, 0)
        cr.set_font_size(9.0)
        for frac in (0.0, 0.5, 1.0):
            y = pad_t + plot_h * (1.0 - frac)
            cr.set_source_rgb(*_hex_rgb(PALETTE["border"]))
            cr.set_line_width(0.8)
            cr.move_to(pad_l, y)
            cr.line_to(pad_l + plot_w, y)
            cr.stroke()
            cr.set_source_rgb(*_hex_rgb(PALETTE["text_secondary"]))
            t_val = int(round(max_v * frac))
            unit = str(self.rows[0].get("unit") or "")
            if unit == "minutes":
                t_lbl = f"{t_val // 60}h" if t_val >= 60 else f"{t_val}m"
            else:
                t_lbl = str(t_val)
            cr.move_to(6.0, y + 3.0)
            cr.show_text(t_lbl)

        n = len(self.rows)
        slot_w = plot_w / n
        bar_w = max(4.0, min(28.0, slot_w * 0.72))
        colors = HEATMAP_MONO_COLORS if self.monochrome else HEATMAP_GREEN_COLORS

        label_step = max(1, (n + 5) // 6)
        for idx, r in enumerate(self.rows):
            cx = pad_l + (idx + 0.5) * slot_w
            x0 = cx - bar_w / 2.0
            actual = int(r.get("actual") or 0)
            goal = int(r.get("goal") or 0)
            is_today = bool(r.get("is_today"))
            is_sel = idx == self.selected_idx

            bar_h = (actual / max_v) * plot_h if actual > 0 else 0.0
            y_base = pad_t + plot_h
            self._bar_rects.append((pad_l + idx * slot_w, pad_t, slot_w, plot_h))

            if goal <= 0:
                if actual > 0:
                    fill_hex = PALETTE["text_secondary"]
                    cr.set_source_rgb(*_hex_rgb(fill_hex))
                    cr.rectangle(x0, y_base - max(3.0, bar_h), bar_w, max(3.0, bar_h))
                    cr.fill()
                else:
                    # Dia sem meta prevista: traço discreto na base
                    cr.set_source_rgb(*_hex_rgb(PALETTE["border"]))
                    cr.rectangle(x0, y_base - 2.0, bar_w, 2.0)
                    cr.fill()
            else:
                if actual <= 0:
                    # Zero com meta ativa: moldura vazia visível
                    cr.set_source_rgb(*_hex_rgb(colors[0]))
                    cr.rectangle(x0, y_base - 4.0, bar_w, 4.0)
                    cr.fill()
                else:
                    if actual >= goal:
                        fill_hex = colors[4]
                    elif actual * 2 >= goal:
                        fill_hex = colors[2]
                    else:
                        fill_hex = colors[1]
                    cr.set_source_rgb(*_hex_rgb(fill_hex))
                    cr.rectangle(x0, y_base - max(3.0, bar_h), bar_w, max(3.0, bar_h))
                    cr.fill()

                # Linha de referência da meta apenas quando goal > 0
                y_goal = y_base - (goal / max_v) * plot_h
                cr.set_source_rgb(*_hex_rgb(PALETTE["text_primary"]))
                cr.set_line_width(1.3)
                cr.move_to(x0 - 1.5, y_goal)
                cr.line_to(x0 + bar_w + 1.5, y_goal)
                cr.stroke()

            if is_today or is_sel:
                cr.set_source_rgb(*_hex_rgb(PALETTE["text_primary"] if is_sel else PALETTE["text_secondary"]))
                cr.set_line_width(1.2)
                if is_today and not is_sel:
                    cr.set_dash([3.0, 2.0])
                cr.rectangle(x0 - 1.5, pad_t + 1.0, bar_w + 3.0, plot_h - 2.0)
                cr.stroke()
                cr.set_dash([])

            if idx % label_step == 0 or idx == n - 1:
                cr.set_source_rgb(*_hex_rgb(PALETTE["text_secondary"]))
                cr.set_font_size(8.5)
                dl = r["date"].strftime("%d/%m")
                cr.move_to(max(pad_l, cx - 12.0), height - 8.0)
                cr.show_text(dl)

    def _hit_idx(self, x: float) -> int | None:
        for idx, (rx, _ry, rw, _rh) in enumerate(self._bar_rects):
            if rx <= x <= rx + rw:
                return idx
        return None

    def _on_motion(self, _ctrl, x: float, _y: float) -> None:
        hit = self._hit_idx(x)
        if hit is not None and hit != self.selected_idx:
            self.selected_idx = hit
            self._update_info()
            self.drawing.queue_draw()

    def _on_click(self, _gesture, _n_press: int, x: float, _y: float) -> None:
        self.drawing.grab_focus()
        hit = self._hit_idx(x)
        if hit is not None:
            self.selected_idx = hit
            self._update_info()
            self.drawing.queue_draw()
            self.on_open_date(self.rows[hit]["date"])

    def _on_key(self, _ctrl, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> bool:
        if not self.rows:
            return False
        if keyval == Gdk.KEY_Left:
            self.selected_idx = max(0, self.selected_idx - 1)
            self._update_info()
            self.drawing.queue_draw()
            return True
        if keyval == Gdk.KEY_Right:
            self.selected_idx = min(len(self.rows) - 1, self.selected_idx + 1)
            self._update_info()
            self.drawing.queue_draw()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_space):
            self._open_selected_date()
            return True
        return False

    def _on_tooltip(self, _w, x: int, _y: int, kb_mode: bool, tooltip: Gtk.Tooltip) -> bool:
        if not self.rows:
            return False
        idx = self.selected_idx if kb_mode else (self._hit_idx(float(x)) if self._hit_idx(float(x)) is not None else self.selected_idx)
        if 0 <= idx < len(self.rows):
            tooltip.set_text(self._row_tooltip_text(self.rows[idx]))
            return True
        return False

    def _open_selected_date(self, *_args) -> None:
        if 0 <= self.selected_idx < len(self.rows):
            self.on_open_date(self.rows[self.selected_idx]["date"])


class WorkoutWeeklyMatrixChart(Gtk.Box):
    """Grade com datas nas colunas e duas linhas (Calistenia e Cardio), com totais semanais e Abrir data."""

    def __init__(
        self,
        on_open_date: Callable[[date], None],
        height: int = 190,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.on_open_date = on_open_date
        self.weeks: list[dict[str, Any]] = []
        self.cols: list[dict[str, Any]] = []
        self.monochrome: bool = False
        self.selected_idx: int = -1
        self._col_rects: list[tuple[float, float, float, float]] = []

        self.drawing = Gtk.DrawingArea()
        self.drawing.set_content_width(420)
        self.drawing.set_content_height(height)
        self.drawing.set_hexpand(True)
        self.drawing.set_focusable(True)
        self.drawing.set_has_tooltip(True)
        self.drawing.set_draw_func(self._draw)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.drawing.add_controller(motion)

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_click)
        self.drawing.add_controller(click)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key)
        self.drawing.add_controller(key_ctrl)

        self.drawing.connect("query-tooltip", self._on_tooltip)
        self.append(self.drawing)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.info_lbl = Gtk.Label(xalign=0.0)
        self.info_lbl.add_css_class("muted")
        self.info_lbl.add_css_class("mono-num")
        self.info_lbl.set_hexpand(True)
        self.info_lbl.set_wrap(True)
        footer.append(self.info_lbl)

        self.open_btn = Gtk.Button(label="Abrir data")
        self.open_btn.add_css_class("flat")
        self.open_btn.connect("clicked", self._open_selected_date)
        footer.append(self.open_btn)
        self.append(footer)

    def set_data(self, weeks: list[dict[str, Any]], monochrome: bool = False) -> None:
        self.weeks = list(weeks)
        self.monochrome = monochrome
        self.cols = []
        for w in self.weeks:
            for d_info in w.get("days", []):
                if d_info.get("in_filter"):
                    self.cols.append({**d_info, "week": w})
        self.selected_idx = len(self.cols) - 1 if self.cols else -1
        self.open_btn.set_sensitive(bool(self.cols))
        self._update_info()
        self.drawing.queue_draw()

    def _col_tooltip_text(self, col: dict[str, Any]) -> str:
        from progress.constants import WORKOUT_MODALITY_LABELS

        d_txt = format_date_br(col["date"]) + (" (Hoje · Parcial)" if col.get("is_today") else "")
        mods = [WORKOUT_MODALITY_LABELS.get(m, m) for m in col.get("modalities", [])]
        mod_txt = ", ".join(mods) if mods else "Sem treino registrado"
        w = col["week"]
        if not w.get("enabled") or (w.get("calisthenics_goal", 0) == 0 and w.get("cardio_goal", 0) == 0):
            meta_txt = "Sem meta semanal"
        else:
            flag = " (cortada)" if w.get("cut_by_filter") else (" (parcial)" if w.get("is_partial") else "")
            meta_txt = (
                f"Semana: Cal {w['calisthenics_days']}/{w['calisthenics_goal']} · "
                f"Car {w['cardio_days']}/{w['cardio_goal']}{flag}"
            )
        return f"{d_txt} · {mod_txt} · {meta_txt}"

    def _update_info(self) -> None:
        if not self.cols or not (0 <= self.selected_idx < len(self.cols)):
            self.info_lbl.set_text("Sem datas no período selecionado.")
            return
        self.info_lbl.set_text(self._col_tooltip_text(self.cols[self.selected_idx]))

    def _draw(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        cr.set_source_rgb(*_hex_rgb(PALETTE["background"]))
        cr.rectangle(0, 0, width, height)
        cr.fill()

        cr.set_source_rgb(*_hex_rgb(PALETTE["border"]))
        cr.set_line_width(1.0)
        cr.rectangle(0.5, 0.5, width - 1.0, height - 1.0)
        cr.stroke()

        self._col_rects = []
        if not self.cols:
            cr.select_font_face("Sans", 0, 0)
            cr.set_font_size(11.0)
            cr.set_source_rgb(*_hex_rgb(PALETTE["text_secondary"]))
            cr.move_to(16.0, height / 2.0)
            cr.show_text("Sem datas avaliáveis no período.")
            return

        pad_l, pad_r, pad_t, pad_b = 78.0, 12.0, 26.0, 24.0
        plot_w = max(60.0, width - pad_l - pad_r)
        plot_h = max(48.0, height - pad_t - pad_b)
        row_h = (plot_h - 6.0) / 2.0

        cr.select_font_face("Sans", 0, 0)
        cr.set_font_size(10.0)
        cr.set_source_rgb(*_hex_rgb(PALETTE["text_secondary"]))
        cr.move_to(8.0, pad_t + row_h * 0.62)
        cr.show_text("Calistenia")
        cr.move_to(8.0, pad_t + row_h + 6.0 + row_h * 0.62)
        cr.show_text("Cardio")

        n = len(self.cols)
        slot_w = plot_w / n
        cell_w = max(3.0, slot_w - 2.0)
        active_hex = PALETTE["text_primary"] if self.monochrome else PALETTE["success"]
        today_hex = PALETTE["accent"] if not self.monochrome else PALETTE["text_primary"]
        empty_hex = PALETTE["border"]

        # Agrupar colunas por semana para desenhar divisores e totais no topo
        prev_w_start = None
        week_spans: list[tuple[dict[str, Any], float, float]] = []
        cur_span_start_x = pad_l

        label_step = max(1, (n + 5) // 6)
        for idx, col in enumerate(self.cols):
            x0 = pad_l + idx * slot_w
            w_info = col["week"]
            w_start = w_info["week_start"]
            if prev_w_start is not None and w_start != prev_w_start:
                # Linha divisória de semana
                cr.set_source_rgb(*_hex_rgb(PALETTE["border"]))
                cr.set_line_width(1.2)
                cr.move_to(x0 - 0.5, pad_t - 14.0)
                cr.line_to(x0 - 0.5, pad_t + plot_h)
                cr.stroke()
                week_spans.append((self.cols[idx - 1]["week"], cur_span_start_x, x0))
                cur_span_start_x = x0
            prev_w_start = w_start

            self._col_rects.append((x0, pad_t, slot_w, plot_h))

            for r_idx, active_flag in ((0, bool(col.get("calisthenics"))), (1, bool(col.get("cardio")))):
                ry = pad_t + r_idx * (row_h + 6.0)
                if active_flag:
                    cr.set_source_rgb(*_hex_rgb(today_hex if col.get("is_today") else active_hex))
                else:
                    cr.set_source_rgb(*_hex_rgb(empty_hex))
                cr.rectangle(x0 + 1.0, ry + 2.0, cell_w, max(6.0, row_h - 4.0))
                cr.fill()

            if idx == self.selected_idx or col.get("is_today"):
                cr.set_source_rgb(*_hex_rgb(PALETTE["text_primary"] if idx == self.selected_idx else PALETTE["text_secondary"]))
                cr.set_line_width(1.2)
                cr.rectangle(x0 + 0.5, pad_t + 0.5, max(3.0, cell_w + 1.0), plot_h - 1.0)
                cr.stroke()

            if idx % label_step == 0 or idx == n - 1:
                cr.set_source_rgb(*_hex_rgb(PALETTE["text_secondary"]))
                cr.set_font_size(8.5)
                cr.move_to(max(pad_l, x0 + slot_w * 0.5 - 12.0), height - 6.0)
                cr.show_text(col["date"].strftime("%d/%m"))

        if self.cols:
            week_spans.append((self.cols[-1]["week"], cur_span_start_x, pad_l + plot_w))

        # Rótulos de total semanal acima das semanas quando há espaço suficiente
        cr.set_font_size(8.5)
        for w_info, x_a, x_b in week_spans:
            span_w = x_b - x_a
            if span_w < 38.0:
                continue
            if w_info.get("enabled") and (w_info.get("calisthenics_goal", 0) or w_info.get("cardio_goal", 0)):
                tag = "*" if w_info.get("cut_by_filter") or w_info.get("is_partial") else ""
                txt = f"{w_info['calisthenics_days']}/{w_info['calisthenics_goal']} · {w_info['cardio_days']}/{w_info['cardio_goal']}{tag}"
            else:
                txt = f"{w_info['calisthenics_days']}c · {w_info['cardio_days']}k"
            cr.set_source_rgb(*_hex_rgb(PALETTE["text_secondary"]))
            cr.move_to(x_a + 3.0, 15.0)
            cr.show_text(txt)

    def _hit_idx(self, x: float) -> int | None:
        for idx, (rx, _ry, rw, _rh) in enumerate(self._col_rects):
            if rx <= x <= rx + rw:
                return idx
        return None

    def _on_motion(self, _ctrl, x: float, _y: float) -> None:
        hit = self._hit_idx(x)
        if hit is not None and hit != self.selected_idx:
            self.selected_idx = hit
            self._update_info()
            self.drawing.queue_draw()

    def _on_click(self, _gesture, _n_press: int, x: float, _y: float) -> None:
        self.drawing.grab_focus()
        hit = self._hit_idx(x)
        if hit is not None:
            self.selected_idx = hit
            self._update_info()
            self.drawing.queue_draw()
            self.on_open_date(self.cols[hit]["date"])

    def _on_key(self, _ctrl, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> bool:
        if not self.cols:
            return False
        if keyval == Gdk.KEY_Left:
            self.selected_idx = max(0, self.selected_idx - 1)
            self._update_info()
            self.drawing.queue_draw()
            return True
        if keyval == Gdk.KEY_Right:
            self.selected_idx = min(len(self.cols) - 1, self.selected_idx + 1)
            self._update_info()
            self.drawing.queue_draw()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_space):
            self._open_selected_date()
            return True
        return False

    def _on_tooltip(self, _w, x: int, _y: int, kb_mode: bool, tooltip: Gtk.Tooltip) -> bool:
        if not self.cols:
            return False
        idx = self.selected_idx if kb_mode else (self._hit_idx(float(x)) if self._hit_idx(float(x)) is not None else self.selected_idx)
        if 0 <= idx < len(self.cols):
            tooltip.set_text(self._col_tooltip_text(self.cols[idx]))
            return True
        return False

    def _open_selected_date(self, *_args) -> None:
        if 0 <= self.selected_idx < len(self.cols):
            self.on_open_date(self.cols[self.selected_idx]["date"])
