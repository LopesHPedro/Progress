"""Tela Painel inicial: nível discreto, missão ativa, botão Hoje e grade 2x2 dos 4 mapas."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from progress.constants import HEATMAP_AREAS, HEATMAP_GREEN_COLORS, HEATMAP_MONO_COLORS, PALETTE
from progress.domain.dates import format_date_br, format_minutes_hm
from progress.services.container import AppContainer
from progress.ui.widgets.heatmap import HeatmapCard, _hex_to_rgb


class DashboardView(Gtk.Box):
    def __init__(
        self,
        container: AppContainer,
        on_go_today: Callable[[], None],
        on_open_date: Callable[[date], None],
        on_go_routine: Callable[[], None],
        on_go_evolution: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.container = container
        self.on_go_today = on_go_today
        self.on_open_date = on_open_date
        self.on_go_routine = on_go_routine
        self.on_go_evolution = on_go_evolution
        self.window_end_offset_weeks = 0
        self._stacked = False
        self._monochrome_legend = False

        # Cabeçalho compacto
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        top.add_css_class("page-heading")
        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        title_col.set_hexpand(True)

        title_lbl = Gtk.Label(label="Painel", xalign=0.0)
        title_lbl.add_css_class("page-title")
        title_col.append(title_lbl)

        self.day_summary_lbl = Gtk.Label(label="", xalign=0.0)
        self.day_summary_lbl.add_css_class("muted")
        self.day_summary_lbl.set_wrap(True)
        title_col.append(self.day_summary_lbl)
        top.append(title_col)

        self.level_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.level_group.add_css_class("xp-summary")
        self.level_group.set_valign(Gtk.Align.CENTER)
        self.level_line = Gtk.Label(label="Nível 1 · 0 / 500 XP", xalign=0.0)
        self.level_line.add_css_class("muted")
        self.level_line.add_css_class("mono-num")
        self.level_group.append(self.level_line)

        self.level_bar = Gtk.ProgressBar()
        self.level_bar.set_fraction(0.0)
        self.level_bar.set_hexpand(False)
        self.level_bar.set_size_request(120, -1)
        self.level_group.append(self.level_bar)
        top.append(self.level_group)

        self.mission_btn = Gtk.Button()
        self.mission_btn.add_css_class("badge-pill")
        self.mission_btn.set_visible(False)
        self.mission_lbl = Gtk.Label(label="", xalign=0.5)
        self.mission_lbl.set_ellipsize(3)
        self.mission_btn.set_child(self.mission_lbl)
        self.mission_btn.connect("clicked", lambda *_: self.on_go_evolution() if self.on_go_evolution else None)
        top.append(self.mission_btn)

        today_btn = Gtk.Button(label="Abrir Hoje", valign=Gtk.Align.CENTER)
        today_btn.add_css_class("primary-action")
        today_btn.connect("clicked", lambda *_: self.on_go_today())
        top.append(today_btn)
        self.append(top)

        # Barra de período + resumo do dia (estudo/sono/descanso) + legenda
        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        nav.add_css_class("section-toolbar")
        self.period_lbl = Gtk.Label(label="Últimas 12 semanas", xalign=0.0, hexpand=True)
        self.period_lbl.add_css_class("section-title")
        self.period_lbl.set_wrap(True)
        nav.append(self.period_lbl)

        prev_btn = Gtk.Button(icon_name="go-previous-symbolic")
        prev_btn.add_css_class("icon-button")
        prev_btn.set_tooltip_text("Voltar 12 semanas")
        prev_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Voltar 12 semanas"])
        prev_btn.connect("clicked", lambda *_: self._shift_weeks(-12))
        nav.append(prev_btn)

        now_btn = Gtk.Button(label="Atual")
        now_btn.connect("clicked", lambda *_: self._reset_weeks())
        nav.append(now_btn)

        next_btn = Gtk.Button(icon_name="go-next-symbolic")
        next_btn.add_css_class("icon-button")
        next_btn.set_tooltip_text("Avançar 12 semanas")
        next_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Avançar 12 semanas"])
        next_btn.connect("clicked", lambda *_: self._shift_weeks(12))
        nav.append(next_btn)

        # Banner de primeira abertura / perfil vazio
        self.empty_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.empty_banner.add_css_class("surface-card")
        self.empty_banner.set_visible(False)
        empty_lbl = Gtk.Label(
            label="Perfil vazio. Configure suas metas e blocos ou adapte o modelo de rotina para começar.",
            xalign=0.0,
        )
        empty_lbl.set_hexpand(True)
        empty_lbl.set_wrap(True)
        self.empty_banner.append(empty_lbl)
        cfg_btn = Gtk.Button(label="Configurar rotina")
        cfg_btn.connect("clicked", lambda *_: self.on_go_routine())
        self.empty_banner.append(cfg_btn)
        self.append(self.empty_banner)

        # Grade 2x2 dos 4 mapas + legenda dentro de área rolável (essencial em 1024x600)
        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)

        self.grid_widget = Gtk.Grid()
        self.grid_widget.set_row_spacing(12)
        self.grid_widget.set_column_spacing(12)
        self.grid_widget.set_row_homogeneous(False)
        self.grid_widget.set_column_homogeneous(True)

        titles = {
            "study": "Estudo",
            "workout": "Treino",
            "hydration": "Hidratação",
            "nutrition": "Alimentação",
        }
        self.cards: dict[str, HeatmapCard] = {}
        for idx, area in enumerate(HEATMAP_AREAS):
            card = HeatmapCard(area=area, title=titles[area], on_open_date=self.on_open_date)
            card.set_hexpand(True)
            self.cards[area] = card
            self.grid_widget.attach(card, idx % 2, idx // 2, 1, 1)

        scroll_box.append(nav)
        scroll_box.append(self.grid_widget)

        # Única legenda compacta compartilhada pelos quatro mapas
        legend_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        legend_row.set_hexpand(True)
        self.legend_swatch = Gtk.DrawingArea()
        self.legend_swatch.set_content_width(146)
        self.legend_swatch.set_content_height(18)
        self.legend_swatch.set_draw_func(self._draw_legend_swatches)
        legend_row.append(self.legend_swatch)

        legend = Gtk.Label(
            label="Marcos: <25% (· se >0), 25%, 50%, 75%, 100%+ · − livre · + extra · Setas/Enter abrem o dia.",
            xalign=0.0,
        )
        legend.add_css_class("muted")
        legend.set_wrap(True)
        legend.set_hexpand(True)
        legend_row.append(legend)
        scroll_box.append(legend_row)
        scroll.set_child(scroll_box)
        self.append(scroll)

    def _draw_legend_swatches(self, _area: Gtk.DrawingArea, cr, _w: int, _h: int) -> None:
        colors = HEATMAP_MONO_COLORS if self._monochrome_legend else HEATMAP_GREEN_COLORS
        labels = ("0", "25", "50", "75", "100")
        cr.select_font_face("Sans", 0, 0)
        cr.set_font_size(8.5)
        for idx, hex_c in enumerate(colors):
            x = idx * 28.0
            cr.set_source_rgb(*_hex_to_rgb(hex_c))
            cr.rectangle(x, 2.0, 12.0, 12.0)
            cr.fill()
            if idx == 0:
                cr.set_source_rgb(*_hex_to_rgb(PALETTE["text_secondary"]))
                cr.arc(x + 6.0, 8.0, 1.8, 0.0, 6.2831853)
                cr.fill()
            cr.set_source_rgb(*_hex_to_rgb(PALETTE["text_secondary"]))
            cr.move_to(x + 14.0, 12.0)
            cr.show_text(labels[idx])

    def set_compact_layout(self, compact: bool) -> None:
        if compact == self._stacked:
            return
        self._stacked = compact
        for card in self.cards.values():
            self.grid_widget.remove(card)
            card.set_compact_mode(compact)
        for idx, area in enumerate(HEATMAP_AREAS):
            card = self.cards[area]
            if compact:
                self.grid_widget.attach(card, 0, idx, 1, 1)
            else:
                self.grid_widget.attach(card, idx % 2, idx // 2, 1, 1)

    def _shift_weeks(self, delta_weeks: int) -> None:
        self.window_end_offset_weeks = min(0, self.window_end_offset_weeks + delta_weeks)
        self.refresh()

    def _reset_weeks(self) -> None:
        self.window_end_offset_weeks = 0
        self.refresh()

    def refresh(self) -> None:
        today = self.container.routine.today()
        prefs = self.container.routine.get_preferences()
        monochrome = bool(prefs.get("monochrome_maps", False))
        hide_game = bool(prefs.get("hide_game_summary_on_dashboard", False))
        if monochrome != self._monochrome_legend:
            self._monochrome_legend = monochrome
            self.legend_swatch.queue_draw()

        end_ref = today + timedelta(weeks=self.window_end_offset_weeks)
        heatmaps = self.container.game.get_dashboard_heatmaps(window_end_date=end_ref, today=today)

        self.period_lbl.set_text(
            f"Período: {format_date_br(heatmaps['start_date'])} a {format_date_br(heatmaps['end_date'])}"
        )

        for area, card in self.cards.items():
            card.set_data(heatmaps["grids"][area], monochrome=monochrome, today=today)

        # Resumo do dia (ocultar sono quando vazio)
        overview = self.container.today.get_day_overview(today)
        sleep_mins = int(overview.get("sleep_total_minutes") or 0)
        study_rem = max(0, overview["study_planned_minutes"] - overview["study_actual_minutes"])
        parts: list[str] = []
        if overview["study_planned_minutes"] > 0:
            if study_rem > 0:
                parts.append(f"Hoje: falta {format_minutes_hm(study_rem)} de estudo")
            else:
                parts.append(f"Hoje: estudo completo ({format_minutes_hm(overview['study_actual_minutes'])})")
        elif overview["study_actual_minutes"] > 0:
            parts.append(f"Hoje: {format_minutes_hm(overview['study_actual_minutes'])} de estudo")
        if sleep_mins > 0:
            sleep_goal = int(overview.get("sleep_goal_minutes") or 0)
            if sleep_goal > 0:
                parts.append(f"Sono {format_minutes_hm(sleep_mins)} de {format_minutes_hm(sleep_goal)}")
            else:
                parts.append(f"Sono {format_minutes_hm(sleep_mins)}")
        self.day_summary_lbl.set_text(" · ".join(parts))
        self.day_summary_lbl.set_visible(bool(parts))

        # Nível e missão discreta (oculta quando vazia)
        self.level_group.set_visible(not hide_game)
        if not hide_game:
            lvl, _ = self.container.game.compute_xp_and_level(today=today)
            self.level_line.set_text(
                f"Nível {lvl.level} · {lvl.xp_in_level} / {lvl.xp_for_next_level} XP"
            )
            self.level_bar.set_fraction(lvl.xp_in_level / lvl.xp_for_next_level)

        self.mission_btn.set_visible(False)

        # Banner de perfil vazio
        blocks = self.container.routine.list_blocks(include_paused=True)
        goals = self.container.routine.list_area_goals()
        self.empty_banner.set_visible(not blocks and not goals)
