"""Tela Evolução: Cumprimento da rotina (0..10), 4 quadrantes com gráficos interativos, Selos I..V e Nível/XP."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from progress.domain.dates import format_date_br, format_int_br, format_minutes_hm
from progress.services.container import AppContainer
from progress.ui.widgets.charts import DailyBarChart, WorkoutWeeklyMatrixChart


WORKOUT_METRICS = (("calisthenics", "Calistenia"), ("cardio", "Cardio"))


class EvolutionView(Gtk.Box):
    def __init__(
        self,
        container: AppContainer,
        on_data_changed: Callable[[str, Callable[[], None] | None], None],
        on_open_date: Callable[[date], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.container = container
        self.on_data_changed = on_data_changed
        self.on_open_date = on_open_date

        self.period_key = "30d"  # "7d", "30d", "90d", "today"
        self.include_today = False
        self.selected_quadrant: str | None = None
        self._compact_layout = False
        self._xp_expanded = False

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(label="Evolução", xalign=0.0)
        title.add_css_class("page-title")
        title.set_hexpand(True)
        hdr.append(title)

        self._period_keys = ["7d", "30d", "90d", "today"]
        self.period_dd = Gtk.DropDown.new_from_strings(
            ["Últimos 7 dias", "Últimos 30 dias", "Últimos 90 dias", "Apenas hoje"]
        )
        self.period_dd.set_selected(1)
        self.period_dd.connect("notify::selected", self._on_period_changed)
        hdr.append(self.period_dd)

        self.include_today_chk = Gtk.CheckButton(label="Incluir hoje (Parcial)")
        self.include_today_chk.set_active(False)
        self.include_today_chk.connect("toggled", self._on_include_today_toggled)
        hdr.append(self.include_today_chk)
        self.append(hdr)

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.body_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll.set_child(self.body_box)
        self.append(scroll)

    def _parent_win(self) -> Gtk.Window | None:
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def set_compact_layout(self, compact: bool) -> None:
        if compact != self._compact_layout:
            self._compact_layout = compact
            self.refresh()

    def _on_period_changed(self, dd: Gtk.DropDown, *_args) -> None:
        idx = dd.get_selected()
        if 0 <= idx < len(self._period_keys):
            self.period_key = self._period_keys[idx]
            if self.period_key == "today":
                self.include_today = True
                self.include_today_chk.set_active(True)
            self.refresh()

    def _on_include_today_toggled(self, chk: Gtk.CheckButton) -> None:
        self.include_today = chk.get_active()
        self.refresh()

    def _period_bounds(self, today: date) -> tuple[date, date]:
        if self.period_key == "7d":
            return today - timedelta(days=6), today
        if self.period_key == "90d":
            return today - timedelta(days=89), today
        if self.period_key == "today":
            return today, today
        return today - timedelta(days=29), today

    def _fmt_score(self, score: float | None) -> str:
        if score is None:
            return "—"
        return f"{score:.1f}/10".replace(".", ",")

    def refresh(self) -> None:
        while True:
            ch = self.body_box.get_first_child()
            if ch is None:
                break
            self.body_box.remove(ch)

        today = self.container.routine.today()
        prefs = self.container.routine.get_preferences()
        monochrome = bool(prefs.get("monochrome_maps", False))
        p_start, p_end = self._period_bounds(today)
        report = self.container.game.get_evolution_report(
            p_start, p_end, include_today=self.include_today, today=today
        )
        comp = report["compliance"]
        quads = report["quadrants"]
        badges_tracks = self.container.game.evaluate_automatic_badges(today=today)

        # 1. Cartão Principal: Cumprimento da rotina
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        hero.add_css_class("surface-card")
        hero_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)

        left_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        left_col.set_hexpand(True)
        period_lbl = Gtk.Label(
            label=f"Cumprimento da rotina · {format_date_br(p_start)} a {format_date_br(p_end)}",
            xalign=0.0,
        )
        period_lbl.add_css_class("section-title")
        left_col.append(period_lbl)

        if comp["overall"] is None:
            score_txt = "Sem metas no período"
            sub_txt = "Nenhuma área tinha meta avaliável neste intervalo."
        else:
            partial_suffix = " · Parcial" if comp["is_partial"] else ""
            score_txt = f"{comp['overall']:.1f}/10{partial_suffix}".replace(".", ",")
            sub_txt = f"Média simples de {comp['evaluable_areas']} área(s) avaliável(is)."
            if not comp["is_partial"] and comp.get("today_overall") is not None:
                sub_txt += f" · Avanço de hoje (separado): {self._fmt_score(comp['today_overall'])}"

        big_score = Gtk.Label(label=score_txt, xalign=0.0)
        big_score.add_css_class("page-title")
        big_score.add_css_class("mono-num")
        left_col.append(big_score)

        sub_lbl = Gtk.Label(label=sub_txt, xalign=0.0)
        sub_lbl.add_css_class("muted")
        sub_lbl.set_wrap(True)
        left_col.append(sub_lbl)
        hero_top.append(left_col)

        if comp.get("has_only_today_data"):
            consult_today_btn = Gtk.Button(label="Consultar parcial de hoje")
            consult_today_btn.add_css_class("primary-action")
            consult_today_btn.connect(
                "clicked",
                lambda *_: (
                    setattr(self, "include_today", True),
                    self.include_today_chk.set_active(True),
                ),
            )
            hero_top.append(consult_today_btn)

        hero.append(hero_top)
        self.body_box.append(hero)

        # 2. Quatro quadrantes em grade 2x2 (empilhados em janela estreita)
        quad_grid = Gtk.Grid()
        quad_grid.set_row_spacing(10)
        quad_grid.set_column_spacing(10)
        quad_grid.set_column_homogeneous(True)

        q_order = ("study", "workout", "hydration", "nutrition")
        current_workout_week = self.container.body.get_workout_week_summary(today)
        for idx, qkey in enumerate(q_order):
            qd = quads[qkey]
            q_card = self._build_quadrant_card(qkey, qd, current_workout_week)
            if self._compact_layout:
                quad_grid.attach(q_card, 0, idx, 1, 1)
            else:
                quad_grid.attach(q_card, idx % 2, idx // 2, 1, 1)
        self.body_box.append(quad_grid)

        # 3. Gráfico da área selecionada abaixo dos 4 cartões
        if self.selected_quadrant and self.selected_quadrant in quads:
            self.body_box.append(
                self._build_quadrant_chart_card(self.selected_quadrant, quads[self.selected_quadrant], monochrome)
            )

        # 4. Selos automáticos e ranking pessoal (I..V)
        badges_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        badges_card.add_css_class("surface-card")
        b_hdr = Gtk.Label(label="Selos automáticos e ranking pessoal", xalign=0.0)
        b_hdr.add_css_class("section-title")
        badges_card.append(b_hdr)

        streak_note = Gtk.Label(
            label="Patamares I (Início), II (Ritmo), III (Consistência), IV (Dedicação), V (Persistência). Sequências consideram dias planejados (folgas preservam).",
            xalign=0.0,
        )
        streak_note.add_css_class("muted")
        streak_note.set_wrap(True)
        badges_card.append(streak_note)

        for tr in badges_tracks:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("block-row")
            roman = tr["highest_tier"][0] if tr.get("highest_tier") else "—"
            shield = Gtk.Label(label=f"[{roman}]")
            shield.add_css_class("badge-pill")
            shield.add_css_class("mono-num")
            row.append(shield)

            txt = tr["progress_text"]
            if tr.get("highest_earned_date"):
                txt += f" · Obtido em {format_date_br(date.fromisoformat(tr['highest_earned_date']))}"
            lbl = Gtk.Label(label=txt, xalign=0.0)
            lbl.set_hexpand(True)
            lbl.set_wrap(True)
            row.append(lbl)
            badges_card.append(row)
        self.body_box.append(badges_card)

        # 5. Seção Nível e XP acumulado (barra, XP total e detalhamento sob demanda)
        lvl, breakdown = self.container.game.compute_xp_and_level(today=today)
        xp_exp = Gtk.Expander(
            label=f"Nível {lvl.level} · {format_int_br(lvl.total_xp)} XP acumulados (detalhes sob demanda)"
        )
        xp_exp.set_expanded(self._xp_expanded)
        xp_exp.connect("notify::expanded", lambda w, *_: setattr(self, "_xp_expanded", w.get_expanded()))
        xp_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        xp_box.add_css_class("surface-card")
        bar = Gtk.ProgressBar()
        bar.set_fraction(lvl.xp_in_level / lvl.xp_for_next_level)
        xp_box.append(bar)
        xp_box.append(Gtk.Label(label=f"Faltam {lvl.xp_remaining} XP para o nível {lvl.level + 1}", xalign=0.0))
        for item in breakdown[:25]:
            btn = Gtk.Button(label=f"+{item.xp} XP · {item.area_label} — {item.reason}")
            btn.add_css_class("flat")
            btn.connect("clicked", lambda _b, d=item.local_date: self.on_open_date(d))
            xp_box.append(btn)
        if not breakdown:
            xp_box.append(Gtk.Label(label="Nenhum XP registrado ainda.", xalign=0.0))
        xp_exp.set_child(xp_box)
        self.body_box.append(xp_exp)

    def _build_quadrant_card(self, qkey: str, qd: dict, current_workout_week: dict) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("surface-card")
        is_sel = self.selected_quadrant == qkey
        if is_sel:
            card.add_css_class("active-block")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        t_lbl = Gtk.Label(label=qd["title"], xalign=0.0)
        t_lbl.add_css_class("section-title")
        t_lbl.set_hexpand(True)
        top.append(t_lbl)

        sc_lbl = Gtk.Label(label=self._fmt_score(qd["score"]), xalign=1.0)
        sc_lbl.add_css_class("badge-pill")
        sc_lbl.add_css_class("mono-num")
        top.append(sc_lbl)
        card.append(top)

        lines: list[str] = []
        if qkey == "study":
            lines.append(
                f"Foco: {format_minutes_hm(qd['effective_minutes'])} de {format_minutes_hm(qd['planned_minutes'])} · "
                f"Blocos: {qd['blocks_with_focus']}"
            )
            if qd["by_activity"]:
                lines.append("Atividades: " + ", ".join(f"{n} ({format_minutes_hm(m)})" for n, m in qd["by_activity"][:4]))
        elif qkey == "workout":
            self._append_workout_week(card, current_workout_week)
        elif qkey == "hydration":
            lines.append(
                f"Média diária: {format_int_br(qd['daily_avg_ml'])} ml · Dias com meta atingida: {qd['days_met']}/{qd['days_count']}"
            )
        elif qkey == "nutrition":
            avg_s = str(qd["avg_meals"]).replace(".", ",")
            lines.append(
                f"Média: {avg_s} refeições/dia · Dias completos: {qd['complete_days']}/{qd['days_count']}"
            )
            if qd["by_meal"]:
                lines.append("Frequência: " + ", ".join(f"{n} ({c}×)" for n, c in qd["by_meal"][:3]))

        for ln in lines:
            lbl = Gtk.Label(label=ln, xalign=0.0)
            lbl.add_css_class("muted")
            lbl.set_wrap(True)
            card.append(lbl)

        det_btn = Gtk.Button(label="Recolher gráfico" if is_sel else "Ver gráfico")
        if qkey == "workout":
            det_btn.set_label("Recolher histórico" if is_sel else "Ver histórico")
        if is_sel:
            det_btn.add_css_class("primary-action")
        else:
            det_btn.add_css_class("flat")
        det_btn.connect(
            "clicked",
            lambda _b, k=qkey: (
                setattr(self, "selected_quadrant", None if self.selected_quadrant == k else k),
                self.refresh(),
            ),
        )
        card.append(det_btn)
        return card

    @staticmethod
    def _workout_total(week: dict, key: str) -> str:
        days = week[f"{key}_days"]
        goal = week[f"{key}_goal"]
        unit = "dia" if days == 1 else "dias"
        if goal <= 0:
            return f"{days} {unit} · sem meta"
        return f"{days} de {goal} dias"

    def _append_workout_week(self, card: Gtk.Box, week: dict) -> None:
        start = week["week_start"].strftime("%d/%m")
        end = week["week_end"].strftime("%d/%m")
        date_label = Gtk.Label(label=f"Semana atual · {start}–{end}", xalign=0.0)
        date_label.add_css_class("muted")
        card.append(date_label)
        for key, name in WORKOUT_METRICS:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            label = Gtk.Label(label=f"{name} · {self._workout_total(week, key)}", xalign=0.0, wrap=True)
            row.append(label)
            goal = week[f"{key}_goal"]
            if goal > 0:
                bar = Gtk.ProgressBar(fraction=min(week[f"{key}_days"] / goal, 1.0))
                bar.update_property([Gtk.AccessibleProperty.LABEL], [label.get_text()])
                row.append(bar)
            card.append(row)

    def _append_workout_history(self, card: Gtk.Box, weeks: list[dict]) -> None:
        if not weeks:
            card.append(Gtk.Label(label="Nenhuma semana no período selecionado.", xalign=0.0))
            return

        summary = Gtk.Label(
            label="Dias marcados no período selecionado. A meta exibida é a vigente em cada semana.",
            xalign=0.0,
            wrap=True,
        )
        summary.add_css_class("muted")
        card.append(summary)

        for week in reversed(weeks):
            start = format_date_br(week["week_start"])
            end = format_date_br(week["week_end"])
            note = " · recorte parcial" if week["cut_by_filter"] else ""
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            row.add_css_class("block-row")
            row.append(Gtk.Label(label=f"{start}–{end}{note}", xalign=0.0, wrap=True))
            totals = "   |   ".join(
                f"{name} · {self._workout_total(week, key)}" for key, name in WORKOUT_METRICS
            )
            label = Gtk.Label(label=totals, xalign=0.0, wrap=True)
            label.add_css_class("muted")
            row.append(label)
            card.append(row)

    def _build_quadrant_chart_card(self, qkey: str, qd: dict, monochrome: bool) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("surface-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = "Histórico de treino" if qkey == "workout" else f"Composição por dia · {qd['title']}"
        hdr = Gtk.Label(label=title, xalign=0.0)
        hdr.add_css_class("section-title")
        hdr.set_hexpand(True)
        top.append(hdr)

        collapse_btn = Gtk.Button(label="Recolher")
        collapse_btn.add_css_class("flat")
        collapse_btn.connect("clicked", lambda *_: (setattr(self, "selected_quadrant", None), self.refresh()))
        top.append(collapse_btn)
        card.append(top)

        if qkey == "workout":
            weeks = qd.get("weeks") or []
            self._append_workout_history(card, weeks)
            legend_txt = "Cada coluna é uma data; * indica semana cortada pelo filtro ou em andamento."
            leg = Gtk.Label(label=legend_txt, xalign=0.0)
            leg.add_css_class("muted")
            leg.set_wrap(True)
            card.append(leg)

            chart = WorkoutWeeklyMatrixChart(on_open_date=self.on_open_date)
            chart.set_data(weeks, monochrome=monochrome)
            card.append(chart)
        else:
            leg = Gtk.Label(
                label="Passe o mouse ou use as setas ←/→ e Enter para abrir a data em Hoje. Linha branca indica meta prevista.",
                xalign=0.0,
            )
            leg.add_css_class("muted")
            leg.set_wrap(True)
            card.append(leg)

            chart = DailyBarChart(on_open_date=self.on_open_date)
            chart.set_data(qkey, qd.get("day_rows") or [], monochrome=monochrome)
            card.append(chart)

        return card
