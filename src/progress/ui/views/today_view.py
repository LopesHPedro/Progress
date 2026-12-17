"""Tela Hoje: Compromissos opcionais, 3 cartões no topo e Estudos com 3 períodos alinhados."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from progress.constants import WORKOUT_MODALITIES, WORKOUT_MODALITY_LABELS
from progress.domain.dates import (
    format_clock_minute,
    format_date_br,
    format_int_br,
    format_minutes_hm,
    format_relative_day_title,
    parse_date_br_or_iso,
    parse_positive_int_br,
)
from progress.services.container import AppContainer
from progress.ui.widgets.activity_selector import ActivitySelectorWidget
from progress.ui.widgets.focus_timer import FocusTimerWidget


def classify_study_period(start_minute: int | None) -> str:
    """Classifica um horário local em Manhã (<12h), Tarde (12h..17h59) ou Noite (>=18h)."""
    if start_minute is None or start_minute >= 18 * 60:
        return "evening"
    if start_minute < 12 * 60:
        return "morning"
    return "afternoon"


class TodayView(Gtk.Box):
    def __init__(
        self,
        container: AppContainer,
        on_data_changed: Callable[[str, Callable[[], None] | None], None],
        on_timer_state_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.container = container
        self.on_data_changed = on_data_changed
        self.on_timer_state_changed = on_timer_state_changed
        self.active_date: date = container.routine.today()
        self._last_study_blocks: list[dict] = []
        self._activities_expanded = False
        self._study_blocks_collapsed = False
        self._planning_mode = False
        self._compact_layout = False
        self._workout_selected_idx = 0
        self._pending_refresh_source_id: int | None = None
        self._tz_name: str = self.container.routine.timezone_name()
        self._clock_source_id: int | None = None
        self._clock_sidebar_offset: int = 0

        # Cabeçalho: data relativa + relógio atual + sono + navegação
        hdr = Gtk.CenterBox()
        hdr.add_css_class("page-heading")
        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.title_lbl = Gtk.Label(label="Hoje", xalign=0.0)
        self.title_lbl.add_css_class("page-title")
        title_col.append(self.title_lbl)

        self.sub_context_lbl = Gtk.Label(label="", xalign=0.0)
        self.sub_context_lbl.add_css_class("muted")
        self.sub_context_lbl.set_ellipsize(3)
        self.sub_context_lbl.set_visible(False)
        title_col.append(self.sub_context_lbl)
        hdr.set_start_widget(title_col)

        self.clock_lbl = Gtk.Label(label="", xalign=0.5)
        self.clock_lbl.add_css_class("header-clock")
        self.clock_lbl.add_css_class("mono-num")
        self.clock_lbl.set_valign(Gtk.Align.CENTER)
        self.clock_lbl.set_margin_start(8)
        self.clock_lbl.set_margin_end(8)
        hdr.set_center_widget(self.clock_lbl)

        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions_box.set_valign(Gtk.Align.CENTER)

        self.sleep_btn = Gtk.Button(label="Registrar sono")
        self.sleep_btn.connect("clicked", lambda *_: self._open_sleep_dialog())
        actions_box.append(self.sleep_btn)

        self.date_prev_btn = Gtk.Button(icon_name="go-previous-symbolic")
        self.date_prev_btn.add_css_class("icon-button")
        self.date_prev_btn.set_tooltip_text("Dia anterior")
        self.date_prev_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Dia anterior"])
        self.date_prev_btn.connect("clicked", lambda *_: self.set_date(self.active_date - timedelta(days=1)))
        actions_box.append(self.date_prev_btn)

        self.date_today_btn = Gtk.Button(label="Voltar para hoje")
        self.date_today_btn.connect("clicked", lambda *_: self.set_date(self.container.routine.today()))
        actions_box.append(self.date_today_btn)

        self.date_next_btn = Gtk.Button(icon_name="go-next-symbolic")
        self.date_next_btn.add_css_class("icon-button")
        self.date_next_btn.set_tooltip_text("Próximo dia")
        self.date_next_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Próximo dia"])
        self.date_next_btn.connect("clicked", lambda *_: self.set_date(self.active_date + timedelta(days=1)))
        actions_box.append(self.date_next_btn)

        hdr.set_end_widget(actions_box)
        self.append(hdr)
        self._update_clock()
        self.connect("map", self._on_clock_map)
        self.connect("unmap", self._on_clock_unmap)

        # Widget persistente do temporizador (inserido no cartão Estudos em refresh())
        self.timer_widget = FocusTimerWidget(
            container=self.container,
            on_session_recorded=self._on_timer_session_recorded,
            on_notify=lambda msg: self.on_data_changed(msg, None),
            on_state_changed=self._handle_timer_state_changed,
            get_default_context=self._default_timer_context,
        )

        # Corpo rolável único
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_vexpand(True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.list_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.scroll.set_child(self.list_container)
        self.append(self.scroll)

    def set_compact_layout(self, compact: bool) -> None:
        if compact != self._compact_layout:
            self._compact_layout = compact
            self.refresh()

    def _parent_win(self) -> Gtk.Window | None:
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def _on_timer_session_recorded(self, message: str) -> None:
        self.refresh()
        self.on_data_changed(message, None)

    def _handle_timer_state_changed(self) -> None:
        self.refresh()
        if self.on_timer_state_changed:
            self.on_timer_state_changed()

    def _default_timer_context(self) -> dict:
        first_pending = next(
            (b for b in self._last_study_blocks if b["status"] in ("pending", "in_progress")),
            None,
        )
        if first_pending:
            rem = int(first_pending.get("remaining_minutes") or 0)
            planned = int(first_pending.get("planned_minutes") or 50)
            focus_min = rem if 0 < rem < planned else planned
            return {
                "local_date": self.container.routine.today(),
                "block_id": int(first_pending["block_id"]),
                "block_occurrence_date": date.fromisoformat(first_pending["original_date"]),
                "activity_id": first_pending.get("activity_id"),
                "subject": first_pending.get("custom_description") or "",
                "focus_minutes": focus_min,
                "break_minutes": int(first_pending.get("break_minutes") or 0),
            }
        return {"local_date": self.container.routine.today()}

    def set_header_clock_offset(self, sidebar_width: int) -> None:
        """Desloca o relógio para compensar a barra lateral e alinhá-lo ao título da janela."""
        offset = max(0, int(sidebar_width))
        if offset == self._clock_sidebar_offset:
            return
        self._clock_sidebar_offset = offset
        self.clock_lbl.set_margin_end(8 + offset + 4)

    @staticmethod
    def _format_current_clock(tz_name: str, now_dt: datetime | None = None) -> str:
        tz = ZoneInfo(tz_name)
        dt = now_dt.astimezone(tz) if now_dt is not None else datetime.now(tz)
        return dt.strftime("%H:%M")

    def _update_clock(self) -> None:
        txt = self._format_current_clock(self._tz_name)
        if self.clock_lbl.get_text() != txt:
            self.clock_lbl.set_text(txt)

    def _on_clock_tick(self) -> bool:
        if not self.get_mapped():
            self._clock_source_id = None
            return False
        self._update_clock()
        return True

    def _on_clock_map(self, *_args) -> None:
        self._update_clock()
        if self._clock_source_id is None:
            self._clock_source_id = GLib.timeout_add_seconds(1, self._on_clock_tick)

    def _on_clock_unmap(self, *_args) -> None:
        if self._clock_source_id is not None:
            GLib.source_remove(self._clock_source_id)
            self._clock_source_id = None

    def _schedule_refresh(self) -> None:
        if self._pending_refresh_source_id is not None:
            return

        def _run() -> bool:
            self._pending_refresh_source_id = None
            self.refresh()
            return False

        self._pending_refresh_source_id = GLib.idle_add(_run)

    def set_date(self, new_date: date) -> None:
        self.active_date = new_date
        self._planning_mode = False
        self._activities_expanded = False
        self._workout_selected_idx = 0
        vadj = self.scroll.get_vadjustment()
        if vadj is not None:
            vadj.set_value(0.0)
        self.refresh()

    def refresh(self) -> None:
        if self._pending_refresh_source_id is not None:
            GLib.source_remove(self._pending_refresh_source_id)
            self._pending_refresh_source_id = None
        vadj = self.scroll.get_vadjustment()
        saved_scroll = float(vadj.get_value()) if vadj is not None else 0.0
        prefs = self.container.routine.get_preferences()
        self._tz_name = str(prefs.get("timezone", "America/Sao_Paulo"))
        self._update_clock()
        today = self.container.routine.today()
        overview = self.container.today.get_day_overview(self.active_date)
        self._last_study_blocks = overview["study_blocks"]
        is_today = bool(overview["is_today"])
        is_future = bool(overview["is_future"])
        can_realize = bool(overview["can_realize"])

        self.title_lbl.set_text(format_relative_day_title(self.active_date, today))
        self.date_today_btn.set_visible(not is_today)

        sleep_mins = int(overview.get("sleep_total_minutes") or 0)
        sleep_goal = int(overview.get("sleep_goal_minutes") or 0)
        if sleep_mins > 0:
            s_txt = f"Sono · {format_minutes_hm(sleep_mins)}"
            if sleep_goal > 0:
                s_txt += f" de {format_minutes_hm(sleep_goal)}"
            self.sleep_btn.set_label(s_txt)
        else:
            self.sleep_btn.set_label("Registrar sono")
        self.sleep_btn.set_sensitive(can_realize)

        # Sem repetir compromissos aqui (compromissos aparecem apenas na faixa opcional)
        highlights: list[str] = []
        if is_future:
            highlights.append("Data futura: apenas planejamento disponível.")
        elif sleep_goal > 0 and sleep_mins == 0 and can_realize:
            highlights.append(f"Meta de sono: {format_minutes_hm(sleep_goal)}")
        if highlights:
            self.sub_context_lbl.set_text("  ·  ".join(highlights))
            self.sub_context_lbl.set_visible(True)
        else:
            self.sub_context_lbl.set_visible(False)

        # Desacoplar timer_widget antes de limpar
        tw_parent = self.timer_widget.get_parent()
        if tw_parent is not None and isinstance(tw_parent, Gtk.Box):
            tw_parent.remove(self.timer_widget)

        while True:
            ch = self.list_container.get_first_child()
            if ch is None:
                break
            self.list_container.remove(ch)

        # 0. Compromissos do dia (faixa compacta expansível opcional junto ao cabeçalho; omitir se vazia)
        activities_items = self._collect_day_activities(overview)
        if activities_items:
            self.list_container.append(self._build_day_activities_strip(activities_items, can_realize))

        # 1. Primeira linha: três cartões de mesma largura alinhados pelo topo
        top_grid = Gtk.Grid()
        top_grid.set_column_spacing(12)
        top_grid.set_row_spacing(12)
        top_grid.set_column_homogeneous(True)

        hyd_card = self._build_hydration_card(overview, prefs, can_realize)
        nut_card = self._build_nutrition_card(overview, prefs, can_realize)
        wk_card = self._build_workout_card(overview, can_realize)
        for c in (hyd_card, nut_card, wk_card):
            c.set_valign(Gtk.Align.FILL)
            c.set_hexpand(True)

        if self._compact_layout:
            top_grid.attach(hyd_card, 0, 0, 1, 1)
            top_grid.attach(nut_card, 0, 1, 1, 1)
            top_grid.attach(wk_card, 0, 2, 1, 1)
        else:
            top_grid.attach(hyd_card, 0, 0, 1, 1)
            top_grid.attach(nut_card, 1, 0, 1, 1)
            top_grid.attach(wk_card, 2, 0, 1, 1)
        self.list_container.append(top_grid)

        # 2. Quadro Estudos em largura total abaixo dos três cartões
        self.list_container.append(self._build_study_section(overview, can_realize))
        self.timer_widget.render(viewing_date=self.active_date)
        if saved_scroll > 0.0:
            def _restore_scroll(target: float = saved_scroll) -> bool:
                adj = self.scroll.get_vadjustment()
                if adj is not None:
                    max_val = max(0.0, float(adj.get_upper()) - float(adj.get_page_size()))
                    adj.set_value(min(target, max_val))
                return False

            GLib.idle_add(_restore_scroll)

    # ------------------------------------------------------------------
    # Compromissos do dia · faixa compacta opcional
    # ------------------------------------------------------------------
    def _collect_day_activities(self, overview: dict) -> list[dict]:
        items = list(overview.get("day_activities") or [])
        seen_blocks: set[tuple[int, str]] = set()
        for source in (
            (overview.get("scheduled") or [])
            + (overview.get("unscheduled") or [])
            + (overview.get("completed") or [])
        ):
            if source.get("kind") == "block" and source.get("area") not in ("study", "workout"):
                if source.get("status") == "cancelled":
                    continue
                bkey = (int(source["block_id"]), str(source["original_date"]))
                if bkey not in seen_blocks:
                    seen_blocks.add(bkey)
                    items.append(source)
        items.sort(
            key=lambda it: (
                it.get("start_minute") if it.get("start_minute") is not None else 9999,
                0 if it.get("priority") else 1,
                it.get("title") or "",
            )
        )
        return items

    def _build_day_activities_strip(self, items: list[dict], can_realize: bool) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("summary-strip")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        prio_cnt = sum(1 for it in items if it.get("priority") and not it.get("completed"))
        cnt_hint = f" · ★ {prio_cnt} prioritário(s)" if prio_cnt else ""
        lbl = Gtk.Label(label=f"Compromissos do dia ({len(items)}){cnt_hint}", xalign=0.0)
        lbl.add_css_class("section-title")
        lbl.set_hexpand(True)
        top.append(lbl)

        if len(items) > 1:
            toggle_lbl = "Recolher" if self._activities_expanded else f"Expandir ({len(items)})"
            more_btn = Gtk.Button(label=toggle_lbl)
            more_btn.add_css_class("flat")
            more_btn.connect("clicked", lambda *_: self._toggle_activities_expand())
            top.append(more_btn)
        card.append(top)

        if self._activities_expanded or len(items) == 1:
            visible_items = items
        else:
            # No resumo compacto, mostra o item prioritário/mais próximo uma única vez
            ranked = sorted(
                enumerate(items),
                key=lambda pair: (
                    0 if pair[1].get("priority") and not pair[1].get("completed") else 1,
                    0 if not pair[1].get("completed") else 1,
                    pair[0],
                ),
            )
            visible_items = [ranked[0][1]]

        for item in visible_items:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            if item["kind"] == "event":
                chk = Gtk.CheckButton()
                chk.set_active(bool(item.get("completed")))
                chk.set_sensitive(can_realize)
                chk.update_property([Gtk.AccessibleProperty.LABEL], [f"Concluir {item['title']}"])
                chk.connect(
                    "toggled",
                    lambda w, eid=int(item["event_id"]): self._toggle_calendar_event(eid, w.get_active()),
                )
                row.append(chk)

                tm_txt = "Dia todo" if item.get("all_day") else format_clock_minute(item.get("start_minute"))
                t_lbl = Gtk.Label(label=tm_txt, xalign=0.0)
                t_lbl.add_css_class("mono-num")
                t_lbl.set_size_request(58, -1)
                row.append(t_lbl)

                title_prefix = "★ " if item.get("priority") else ""
                name_lbl = Gtk.Label(label=f"{title_prefix}{item['title']}", xalign=0.0)
                name_lbl.set_hexpand(True)
                name_lbl.set_ellipsize(3)
                row.append(name_lbl)

                if item.get("location"):
                    loc_lbl = Gtk.Label(label=item["location"], xalign=1.0)
                    loc_lbl.add_css_class("muted")
                    row.append(loc_lbl)
            else:
                tm_txt = format_clock_minute(item.get("start_minute"))
                t_lbl = Gtk.Label(label=tm_txt, xalign=0.0)
                t_lbl.add_css_class("mono-num")
                t_lbl.set_size_request(58, -1)
                row.append(t_lbl)

                name_lbl = Gtk.Label(label=item.get("title") or "Compromisso", xalign=0.0)
                name_lbl.set_hexpand(True)
                row.append(name_lbl)

                if can_realize and item.get("status") != "completed":
                    skip_btn = Gtk.Button(label="Concluir / Pular")
                    skip_btn.add_css_class("flat")
                    skip_btn.connect(
                        "clicked",
                        lambda _b, bid=int(item["block_id"]), od=date.fromisoformat(item["original_date"]): self._skip_block(bid, od),
                    )
                    row.append(skip_btn)
            card.append(row)

        return card

    def _toggle_activities_expand(self) -> None:
        self._activities_expanded = not self._activities_expanded
        self.refresh()

    def _toggle_calendar_event(self, event_id: int, completed: bool) -> None:
        self.container.calendar.toggle_event_completed(event_id, completed)
        self.refresh()
        self.on_data_changed("Compromisso atualizado.", None)

    # ------------------------------------------------------------------
    # Linha 1: Hidratação, Alimentação, Treino
    # ------------------------------------------------------------------
    def _build_hydration_card(self, overview: dict, prefs: dict, can_realize: bool) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("surface-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title = Gtk.Label(label="Hidratação", xalign=0.0)
        title.add_css_class("section-title")
        title.set_hexpand(True)
        top.append(title)

        total_ml = int(overview["water_total_ml"])
        goal_ml = int(overview["hydration_goal_ml"])
        val_lbl = Gtk.Label(label=f"{format_int_br(total_ml)} / {format_int_br(goal_ml)} ml", xalign=1.0)
        val_lbl.add_css_class("mono-num")
        top.append(val_lbl)

        goal_btn = Gtk.Button(label="Meta")
        goal_btn.add_css_class("flat")
        goal_btn.connect("clicked", lambda *_: self._open_day_hydration_goal_dialog(goal_ml))
        top.append(goal_btn)
        card.append(top)

        bar = Gtk.ProgressBar()
        bar.set_fraction(min(1.0, (total_ml / goal_ml) if goal_ml > 0 else 0.0))
        card.append(bar)

        if can_realize:
            btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            for ml in prefs.get("water_shortcuts_ml", [250, 500]):
                b = Gtk.Button(label=f"+{int(ml)} ml")
                b.connect("clicked", lambda _b, amt=int(ml): self._quick_water(amt))
                btns.append(b)
            free_b = Gtk.Button(label="Livre")
            free_b.connect("clicked", lambda *_: self._open_free_water_dialog())
            btns.append(free_b)

            if overview["water_logs"]:
                latest_id = int(overview["water_logs"][0]["id"])
                undo_b = Gtk.Button(label="Desfazer")
                undo_b.add_css_class("flat")
                undo_b.connect(
                    "clicked",
                    lambda _b, lid=latest_id: (
                        self.container.body.delete_water(lid),
                        self.refresh(),
                        self.on_data_changed("Última água removida.", None),
                    ),
                )
                btns.append(undo_b)
            card.append(btns)
        return card

    def _build_nutrition_card(self, overview: dict, prefs: dict, can_realize: bool) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("surface-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title = Gtk.Label(label="Alimentação", xalign=0.0)
        title.add_css_class("section-title")
        title.set_hexpand(True)
        top.append(title)

        done_cnt = len(overview["meal_logs"])
        goal_cnt = int(overview["nutrition_goal"])
        cnt_lbl = Gtk.Label(label=f"{done_cnt} / {goal_cnt} refeições", xalign=1.0)
        cnt_lbl.add_css_class("mono-num")
        top.append(cnt_lbl)

        more_btn = Gtk.MenuButton(label="⋮")
        more_btn.set_tooltip_text("Mais opções de alimentação")
        pop = Gtk.Popover()
        p_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        edit_slots_b = Gtk.Button(label="Editar horários das refeições")
        edit_slots_b.add_css_class("flat")
        edit_slots_b.connect("clicked", lambda *_: (pop.popdown(), self._open_meal_slots_editor()))
        p_box.append(edit_slots_b)
        if can_realize:
            extra_b = Gtk.Button(label="Adicionar refeição avulsa")
            extra_b.add_css_class("flat")
            extra_b.connect("clicked", lambda *_: (pop.popdown(), self._open_meal_dialog()))
            p_box.append(extra_b)
        pop.set_child(p_box)
        more_btn.set_popover(pop)
        top.append(more_btn)
        card.append(top)

        for slot in overview.get("meal_slots", []):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            chk = Gtk.CheckButton(label=f"{slot['time']} · {slot['name']}")
            chk.set_active(bool(slot["checked"]))
            chk.set_sensitive(can_realize)
            chk.connect(
                "toggled",
                lambda w, sk=slot["key"], sn=slot["name"]: self._toggle_meal_slot(sk, sn, w.get_active()),
            )
            chk.set_hexpand(True)
            row.append(chk)
            card.append(row)

        for extra in overview.get("extra_meals", []):
            r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            lbl = Gtk.Label(label=f"Extra: {extra['name']}", xalign=0.0)
            lbl.add_css_class("muted")
            lbl.set_hexpand(True)
            r.append(lbl)
            if can_realize:
                del_b = Gtk.Button(label="Desfazer")
                del_b.add_css_class("flat")
                del_b.connect(
                    "clicked",
                    lambda _b, mid=int(extra["id"]): (
                        self.container.body.delete_meal(mid),
                        self.refresh(),
                        self.on_data_changed("Refeição removida.", None),
                    ),
                )
                r.append(del_b)
            card.append(r)

        return card

    def _build_workout_card(self, overview: dict, can_realize: bool) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("surface-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title = Gtk.Label(label="Treino", xalign=0.0)
        title.add_css_class("section-title")
        title.set_hexpand(True)
        top.append(title)

        marks = set(overview.get("workout_marks") or [])
        st_lbl = Gtk.Label(label="Dia ativo" if marks else "Sem treino", xalign=1.0)
        st_lbl.add_css_class("mono-num")
        st_lbl.add_css_class("muted")
        top.append(st_lbl)
        card.append(top)

        def fmt_selector_text(cur_marks: set[str]) -> str:
            ordered = [lbl for key, lbl in WORKOUT_MODALITIES if key in cur_marks]
            return ", ".join(ordered) if ordered else "Sem treino registrado"

        def fmt_week_text(ws: dict) -> str:
            cal_d = int(ws.get("calisthenics_days") or 0)
            card_d = int(ws.get("cardio_days") or 0)
            cal_g = int(ws.get("calisthenics_goal") or 0)
            card_g = int(ws.get("cardio_goal") or 0)
            if ws.get("weekly_enabled", True) and (cal_g > 0 or card_g > 0):
                parts = []
                if cal_g > 0:
                    parts.append(f"Calistenia {cal_d}/{cal_g}")
                if card_g > 0:
                    parts.append(f"Cardio {card_d}/{card_g}")
                return " · ".join(parts)
            return f"Semana: Calistenia {cal_d}d · Cardio {card_d}d"

        sel_btn = Gtk.MenuButton()
        sel_btn.set_hexpand(True)
        sel_lbl = Gtk.Label(label=fmt_selector_text(marks), xalign=0.0)
        sel_lbl.set_hexpand(True)
        sel_lbl.set_ellipsize(3)
        sel_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        sel_box.append(sel_lbl)
        sel_box.append(Gtk.Image.new_from_icon_name("pan-down-symbolic"))
        sel_btn.set_child(sel_box)
        sel_btn.set_sensitive(can_realize)

        week_lbl = Gtk.Label(
            label=fmt_week_text(overview.get("workout_week_summary") or self.container.body.get_workout_week_summary(self.active_date)),
            xalign=0.0,
        )
        week_lbl.add_css_class("muted")
        week_lbl.add_css_class("mono-num")

        if can_realize:
            pop = Gtk.Popover()
            p_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            p_box.set_size_request(210, -1)

            def on_mod_toggled(chk: Gtk.CheckButton, mod_key: str) -> None:
                updated = self.container.body.toggle_workout_modality(
                    self.active_date, mod_key, chk.get_active()
                )
                ws = self.container.body.get_workout_week_summary(self.active_date)
                sel_lbl.set_text(fmt_selector_text(updated))
                st_lbl.set_text("Dia ativo" if updated else "Sem treino")
                week_lbl.set_text(fmt_week_text(ws))
                self.on_data_changed("Treino atualizado.", None)

            for mod_key, mod_label in WORKOUT_MODALITIES:
                chk = Gtk.CheckButton(label=mod_label)
                chk.set_active(mod_key in marks)
                chk.connect("toggled", on_mod_toggled, mod_key)
                p_box.append(chk)
            pop.set_child(p_box)
            sel_btn.set_popover(pop)

        card.append(sel_btn)
        card.append(week_lbl)
        return card

    # ------------------------------------------------------------------
    # Linha 2: Quadro Estudos (largura total com 3 colunas Manhã/Tarde/Noite)
    # ------------------------------------------------------------------
    def _build_study_section(self, overview: dict, can_realize: bool) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("surface-card")

        ds = overview["daily_study_summary"]
        pct_val = (
            (ds["effective_minutes"] * 100.0) / ds["planned_focus_minutes"]
            if ds["planned_focus_minutes"] > 0
            else (100.0 if ds["effective_minutes"] > 0 else 0.0)
        )
        pct_txt = (
            f"{int(round(pct_val))}%"
            if abs(pct_val - round(pct_val)) < 0.05
            else f"{pct_val:.1f}%".replace(".", ",")
        )

        # Cabeçalho
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_box.set_hexpand(True)

        if ds["total_blocks"] > 0:
            summary_str = (
                f"{ds['completed_blocks']}/{ds['total_blocks']} blocos · "
                f"{format_minutes_hm(ds['effective_minutes'])} de {format_minutes_hm(ds['planned_focus_minutes'])} de foco · {pct_txt}"
            )
        elif ds["effective_minutes"] > 0:
            summary_str = f"Sem meta · {format_minutes_hm(ds['effective_minutes'])} realizados"
        else:
            summary_str = "Sem meta"

        study_title = Gtk.Label(label="Estudos", xalign=0.0)
        study_title.add_css_class("section-title")
        title_box.append(study_title)
        s_lbl = Gtk.Label(label=summary_str, xalign=0.0, wrap=True)
        s_lbl.add_css_class("muted")
        s_lbl.add_css_class("mono-num")
        title_box.append(s_lbl)

        sub_parts: list[str] = []
        if ds["by_activity"]:
            sub_parts.append(
                " · ".join(f"{a['activity_name']}: {format_minutes_hm(a['minutes'])}" for a in ds["by_activity"])
            )
        if sub_parts:
            sub_lbl = Gtk.Label(label=" · ".join(sub_parts), xalign=0.0)
            sub_lbl.add_css_class("muted")
            sub_lbl.set_wrap(True)
            title_box.append(sub_lbl)
        hdr.append(title_box)

        plan_btn = Gtk.ToggleButton(label="Fechar planejamento" if self._planning_mode else "Planejar dia")
        plan_btn.set_active(self._planning_mode)
        plan_btn.connect("toggled", self._on_toggle_planning_mode)
        plan_btn.set_valign(Gtk.Align.CENTER)
        hdr.append(plan_btn)

        if can_realize:
            ad_hoc_btn = Gtk.Button(label="Estudo avulso")
            ad_hoc_btn.connect("clicked", lambda *_: self._open_study_dialog())
            ad_hoc_btn.set_valign(Gtk.Align.CENTER)
            hdr.append(ad_hoc_btn)

        collapse_btn = Gtk.Button(label="Expandir" if self._study_blocks_collapsed else "Recolher")
        collapse_btn.add_css_class("flat")
        collapse_btn.connect("clicked", lambda *_: self._toggle_study_collapse())
        collapse_btn.set_valign(Gtk.Align.CENTER)
        hdr.append(collapse_btn)
        card.append(hdr)

        bar = Gtk.ProgressBar()
        bar.set_fraction(min(1.0, pct_val / 100.0))
        card.append(bar)

        if self._planning_mode:
            card.append(self._build_inline_planner(overview))
            card.append(self.timer_widget)
            return card

        # Relógio compartilhado compacto acima das colunas
        card.append(self.timer_widget)

        if self._study_blocks_collapsed:
            return card

        blocks = overview["study_blocks"]
        if not blocks:
            empty_lbl = Gtk.Label(
                label="Escolha horários em Planejar dia ou registre um Estudo avulso.",
                xalign=0.0,
            )
            empty_lbl.add_css_class("muted")
            empty_lbl.set_wrap(True)
            card.append(empty_lbl)
            return card

        timer_state = self.container.timer.get_snapshot()["state"]
        next_pending_id = next(
            (int(b["block_id"]) for b in blocks if b["status"] in ("pending", "in_progress")),
            None,
        )

        # Dividir blocos ordenados cronologicamente entre Manhã, Tarde e Noite
        grouped: dict[str, list[dict]] = {"morning": [], "afternoon": [], "evening": []}
        for blk in sorted(
            blocks,
            key=lambda b: (b.get("start_minute") if b.get("start_minute") is not None else 9999, b.get("title") or ""),
        ):
            p_key = classify_study_period(blk.get("start_minute"))
            grouped[p_key].append(blk)

        period_defs = (
            ("morning", "Manhã"),
            ("afternoon", "Tarde"),
            ("evening", "Noite"),
        )

        def build_period_rows(p_items: list[dict]) -> Gtk.Box:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            if not p_items:
                dash = Gtk.Label(label="—", xalign=0.0)
                dash.add_css_class("muted")
                col.append(dash)
                return col
            for blk in p_items:
                is_active = (
                    timer_state.phase != "idle"
                    and timer_state.block_id is not None
                    and int(timer_state.block_id) == int(blk["block_id"])
                    and timer_state.block_occurrence_date == blk["original_date"]
                )
                is_next_suggested = (
                    can_realize and not is_active and next_pending_id == int(blk["block_id"])
                )
                col.append(
                    self._build_compact_study_row(
                        blk,
                        is_active=is_active,
                        is_next_suggested=is_next_suggested,
                        timer_status=timer_state.status,
                        can_realize=can_realize,
                    )
                )
            return col

        if self._compact_layout:
            for p_key, p_title in period_defs:
                exp = Gtk.Expander(label=f"{p_title} ({len(grouped[p_key])})")
                exp.set_expanded(bool(grouped[p_key]))
                exp.set_child(build_period_rows(grouped[p_key]))
                card.append(exp)
        else:
            cols_grid = Gtk.Grid()
            cols_grid.set_column_homogeneous(True)
            cols_grid.set_column_spacing(12)
            cols_grid.set_row_spacing(6)
            for col_idx, (p_key, p_title) in enumerate(period_defs):
                col_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                col_wrap.add_css_class("period-col")
                if col_idx > 0:
                    col_wrap.add_css_class("period-divider")
                p_lbl = Gtk.Label(label=p_title, xalign=0.0)
                p_lbl.add_css_class("muted")
                col_wrap.append(p_lbl)
                col_wrap.append(build_period_rows(grouped[p_key]))
                cols_grid.attach(col_wrap, col_idx, 0, 1, 1)
            card.append(cols_grid)

        return card

    def _on_toggle_planning_mode(self, btn: Gtk.ToggleButton) -> None:
        new_val = btn.get_active()
        if new_val != self._planning_mode:
            self._planning_mode = new_val
            self._schedule_refresh()

    def _toggle_study_collapse(self) -> None:
        self._study_blocks_collapsed = not self._study_blocks_collapsed
        self.refresh()

    def _format_block_context_label(self, item: dict) -> str:
        act = item.get("activity_name")
        desc = item.get("custom_description")
        if act and desc and desc.strip().lower() != act.strip().lower():
            return f"{act} · {desc}"
        return act or desc or "Escolher atividade"

    def _build_compact_study_row(
        self,
        item: dict,
        is_active: bool,
        is_next_suggested: bool,
        timer_status: str,
        can_realize: bool,
    ) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.add_css_class("block-row")
        if is_active:
            row.add_css_class("active-block")
            if timer_status == "running":
                row.add_css_class("in-progress")

        s_min = item.get("start_minute")
        e_min = item.get("end_minute")
        if s_min is not None and e_min is None:
            e_min = int(s_min) + int(item.get("planned_minutes") or 0)
        time_txt = (
            f"{format_clock_minute(s_min)}–{format_clock_minute(e_min)}"
            if s_min is not None and e_min is not None
            else "Sem horário"
        )
        act_name = item.get("activity_name") or "Escolher atividade"
        desc_txt = (item.get("custom_description") or "").strip()

        # Identificar por horário + Atividade e mostrar Descrição opcional abaixo
        ctx_btn = Gtk.MenuButton()
        ctx_btn.add_css_class("flat")
        ctx_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        top_lbl = Gtk.Label(label=f"{time_txt} · {act_name}", xalign=0.0)
        top_lbl.set_ellipsize(3)
        top_lbl.set_hexpand(True)
        ctx_inner.append(top_lbl)
        if desc_txt and desc_txt.lower() != act_name.strip().lower():
            sub_lbl = Gtk.Label(label=desc_txt, xalign=0.0)
            sub_lbl.add_css_class("muted")
            sub_lbl.set_ellipsize(3)
            ctx_inner.append(sub_lbl)
        ctx_btn.set_child(ctx_inner)
        ctx_btn.set_hexpand(True)
        ctx_btn.set_tooltip_text("Selecionar ou corrigir atividade e descrição deste bloco")
        ctx_btn.set_popover(self._build_block_classification_popover(item))
        row.append(ctx_btn)

        # Progresso
        prog_lbl = Gtk.Label(
            label=f"{item['logged_minutes']}/{item['planned_minutes']}m",
            xalign=1.0,
        )
        prog_lbl.add_css_class("mono-num")
        prog_lbl.add_css_class("muted")
        row.append(prog_lbl)

        # Estado distinto
        if is_active:
            status_txt = "Em foco" if timer_status == "running" else "Pausado"
        elif item.get("out_of_plan"):
            status_txt = "Fora do plano"
        elif item["status"] == "completed":
            status_txt = "Concluído ✓"
        elif item["status"] == "in_progress":
            status_txt = "Parcial"
        elif item["status"] == "skipped":
            status_txt = "Pulado"
        else:
            status_txt = "Pendente"
        st_lbl = Gtk.Label(label=status_txt)
        st_lbl.add_css_class("muted")
        row.append(st_lbl)

        if can_realize and item["status"] not in ("completed", "skipped", "cancelled"):
            btn_lbl = "Ativo" if is_active else ("Retomar" if item["status"] == "in_progress" else "Iniciar")
            start_btn = Gtk.Button(label=btn_lbl)
            if is_next_suggested:
                start_btn.add_css_class("primary-action")
            start_btn.set_sensitive(not is_active)
            start_btn.connect("clicked", lambda _b, it=item: self._start_timer_for_block(it))
            row.append(start_btn)

        menu_btn = Gtk.MenuButton(label="⋮")
        menu_btn.set_tooltip_text("Mais ações para este bloco")
        menu_btn.set_popover(self._build_block_actions_popover(item, can_realize))
        row.append(menu_btn)
        return row

    def _build_block_classification_popover(self, item: dict) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_size_request(300, -1)

        sel_w = ActivitySelectorWidget(
            self.container,
            initial_activity_id=item.get("activity_id"),
            initial_detail=item.get("custom_description") or "",
            show_detail=True,
            allow_none=True,
        )
        box.append(sel_w)

        apply_btn = Gtk.Button(label="Aplicar ao bloco")
        apply_btn.add_css_class("primary-action")

        def do_apply(*_):
            aid = sel_w.get_selected_activity_id()
            det = sel_w.get_detail()
            pop.popdown()
            self._apply_block_day_change(item=item, activity_id=aid, custom_description=det)

        apply_btn.connect("clicked", do_apply)
        box.append(apply_btn)
        pop.set_child(box)
        return pop

    def _build_inline_planner(self, overview: dict) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class("block-row")

        all_blocks = overview["all_routine_study_blocks"]
        if not all_blocks:
            lbl = Gtk.Label(label="Nenhum bloco de estudo configurado na Rotina para este dia.", xalign=0.0)
            lbl.add_css_class("muted")
            box.append(lbl)
            cancel_btn = Gtk.Button(label="Fechar")
            cancel_btn.connect("clicked", lambda *_: (setattr(self, "_planning_mode", False), self._schedule_refresh()))
            box.append(cancel_btn)
            return box

        preview_lbl = Gtk.Label(label="", xalign=0.0)
        preview_lbl.add_css_class("mono-num")
        box.append(preview_lbl)

        # Atalhos de período e atribuição em lote por Atividade (sem Projetos)
        tools = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        activities = self.container.routine.list_activities()
        act_names = ["Atribuir atividade...", "(Sem atividade)"] + [a["name"] for a in activities]
        batch_act_dd = Gtk.DropDown.new_from_strings(act_names)

        controls: list[tuple[dict, Gtk.CheckButton, Gtk.SpinButton]] = []

        def update_preview(*_args) -> None:
            sel_cnt = 0
            total_min = 0
            for _, chk, spin in controls:
                if chk.get_active():
                    sel_cnt += 1
                    total_min += int(spin.get_value())
            preview_lbl.set_text(
                f"Prévia da meta: {sel_cnt} bloco(s) selecionados · {format_minutes_hm(total_min)} de foco"
            )

        def select_period(kind: str) -> None:
            for blk, chk, _ in controls:
                sm = blk.get("start_minute")
                if kind == "all":
                    chk.set_active(True)
                elif kind == "none":
                    chk.set_active(False)
                elif kind == "morning" and sm is not None and sm < 12 * 60:
                    chk.set_active(True)
                elif kind == "afternoon" and sm is not None and 12 * 60 <= sm < 18 * 60:
                    chk.set_active(True)
                elif kind == "evening" and (sm is None or sm >= 18 * 60):
                    chk.set_active(True)
            update_preview()

        for label, kind in (
            ("Manhã", "morning"),
            ("Tarde", "afternoon"),
            ("Noite", "evening"),
            ("Todos", "all"),
            ("Nenhum", "none"),
        ):
            b = Gtk.Button(label=label)
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, k=kind: select_period(k))
            tools.append(b)
        tools.append(batch_act_dd)
        box.append(tools)

        for blk in all_blocks:
            r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            chk = Gtk.CheckButton(
                label=f"{format_clock_minute(blk.get('start_minute'))} · {self._format_block_context_label(blk)}"
            )
            chk.set_active(bool(blk.get("included_in_goal")))
            chk.set_hexpand(True)
            chk.connect("toggled", update_preview)
            r.append(chk)

            spin = Gtk.SpinButton.new_with_range(5, 360, 5)
            spin.set_value(int(blk["planned_minutes"]))
            spin.connect("value-changed", update_preview)
            r.append(spin)
            r.append(Gtk.Label(label="min", xalign=0.0))

            controls.append((blk, chk, spin))
            box.append(r)

        update_preview()

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda *_: (setattr(self, "_planning_mode", False), self._schedule_refresh()))
        apply_btn = Gtk.Button(label="Aplicar ao dia")
        apply_btn.add_css_class("primary-action")

        def do_apply(*_):
            sel_ids = [int(blk["block_id"]) for blk, chk, _ in controls if chk.get_active()]
            focus_map = {int(blk["block_id"]): int(spin.get_value()) for blk, _, spin in controls}
            ba_idx = int(batch_act_dd.get_selected())
            if 0 < ba_idx < len(act_names):
                chosen_aid = int(activities[ba_idx - 2]["id"]) if ba_idx >= 2 else None
                for blk in all_blocks:
                    if int(blk["block_id"]) in sel_ids:
                        self.container.today.set_block_day_classification(
                            block_id=int(blk["block_id"]),
                            occurrence_date=date.fromisoformat(blk["original_date"]),
                            activity_id=chosen_aid,
                            custom_description=blk.get("custom_description") or "",
                            sync_existing_sessions=False,
                        )
            self.container.today.apply_day_study_plan(
                self.active_date, selected_block_ids=sel_ids, focus_minutes_by_block=focus_map
            )
            self._planning_mode = False
            self._schedule_refresh()
            self.on_data_changed("Planejamento diário aplicado.", None)

        apply_btn.connect("clicked", do_apply)
        actions.append(cancel_btn)
        actions.append(apply_btn)
        box.append(actions)
        return box

    # ------------------------------------------------------------------
    # Popovers, diálogos e ações de banco
    # ------------------------------------------------------------------
    def _build_block_actions_popover(self, item: dict, can_realize: bool = True) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        b_act = Gtk.Button(label="Editar atividade e detalhe")
        b_act.add_css_class("flat")
        b_act.connect("clicked", lambda *_: (pop.popdown(), self._open_custom_description_dialog(item)))
        box.append(b_act)

        if can_realize:
            b_manual = Gtk.Button(label="Registro manual / corrigir")
            b_manual.add_css_class("flat")
            b_manual.connect("clicked", lambda *_: (pop.popdown(), self._open_block_register_dialog(item)))
            box.append(b_manual)

        if item["status"] not in ("completed", "cancelled", "skipped"):
            b_skip = Gtk.Button(label="Pular bloco hoje")
            b_skip.add_css_class("flat")
            b_skip.connect(
                "clicked",
                lambda *_: (
                    pop.popdown(),
                    self._skip_block(int(item["block_id"]), date.fromisoformat(item["original_date"])),
                ),
            )
            box.append(b_skip)

            b_res = Gtk.Button(label="Reagendar ocorrência")
            b_res.add_css_class("flat")
            b_res.connect("clicked", lambda *_: (pop.popdown(), self._open_reschedule_dialog(item)))
            box.append(b_res)

            b_can = Gtk.Button(label="Cancelar planejamento hoje")
            b_can.add_css_class("flat")
            b_can.connect(
                "clicked",
                lambda *_: (
                    pop.popdown(),
                    self._cancel_block(int(item["block_id"]), date.fromisoformat(item["original_date"])),
                ),
            )
            box.append(b_can)

        pop.set_child(box)
        return pop

    def _apply_block_day_change(
        self,
        item: dict,
        activity_id: int | None,
        custom_description: str,
    ) -> None:
        bid = int(item["block_id"])
        occ_d = date.fromisoformat(item["original_date"])
        updated = self.container.today.set_block_day_classification(
            block_id=bid,
            occurrence_date=occ_d,
            activity_id=activity_id,
            custom_description=custom_description,
            sync_existing_sessions=True,
        )
        snap = self.container.timer.get_snapshot()["state"]
        if (
            snap.phase != "idle"
            and snap.block_id is not None
            and int(snap.block_id) == bid
            and snap.block_occurrence_date == item["original_date"]
        ):
            self.container.timer.update_active_context(
                activity_id=activity_id, subject=custom_description
            )

        self.refresh()
        msg = "Classificação atualizada (totais recalculados)." if updated else "Classificação atualizada para este dia."
        self.on_data_changed(msg, None)

    def _start_timer_for_block(self, item: dict) -> None:
        rem = int(item.get("remaining_minutes") or 0)
        planned = int(item.get("planned_minutes") or 50)
        focus_min = rem if 0 < rem < planned else planned
        self.timer_widget.start_for_block(
            {
                "local_date": self.container.routine.today(),
                "block_id": int(item["block_id"]),
                "block_occurrence_date": date.fromisoformat(item["original_date"]),
                "activity_id": item.get("activity_id"),
                "subject": item.get("custom_description") or "",
                "focus_minutes": focus_min,
                "break_minutes": int(item.get("break_minutes") or 0),
            }
        )

    def _toggle_meal_slot(self, slot_key: str, slot_name: str, checked: bool) -> None:
        log_id = self.container.today.toggle_meal_slot(self.active_date, slot_key, slot_name, checked)
        self.refresh()
        if checked and log_id is not None:
            self.on_data_changed(
                f"{slot_name} marcada.",
                lambda sk=slot_key, sn=slot_name: self.container.today.toggle_meal_slot(self.active_date, sk, sn, False),
            )
        else:
            self.on_data_changed(
                f"{slot_name} desmarcada.",
                lambda sk=slot_key, sn=slot_name: self.container.today.toggle_meal_slot(self.active_date, sk, sn, True),
            )

    def _open_day_hydration_goal_dialog(self, current_ml: int) -> None:
        dlg = Gtk.Window(title="Meta de hidratação", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(360, 190)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        box.append(Gtk.Label(label="Meta (ml):", xalign=0.0))
        spin = Gtk.SpinButton.new_with_range(250, 10000, 100)
        spin.set_value(max(250, current_ml))
        box.append(spin)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        only_btn = Gtk.Button(label="Só esta data")
        only_btn.connect(
            "clicked",
            lambda *_: (
                self.container.today.set_day_area_goal_override(
                    self.active_date, hydration_goal_ml=int(spin.get_value())
                ),
                dlg.close(),
                self.refresh(),
                self.on_data_changed("Meta de hidratação alterada somente para esta data.", None),
            ),
        )
        future_btn = Gtk.Button(label="Padrão a partir de hoje")
        future_btn.add_css_class("primary-action")
        future_btn.connect(
            "clicked",
            lambda *_: (
                self.container.routine.set_area_goal("hydration", int(spin.get_value()), "ml"),
                dlg.close(),
                self.refresh(),
                self.on_data_changed("Meta padrão de hidratação atualizada a partir de hoje.", None),
            ),
        )
        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda *_: dlg.close())
        btns.append(cancel_btn)
        btns.append(only_btn)
        btns.append(future_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _open_meal_slots_editor(self) -> None:
        prefs = self.container.routine.get_preferences()
        slots = [dict(s) for s in (prefs.get("meal_slots") or [])]
        dlg = Gtk.Window(title="Horários das refeições", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(400, 260)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        rows: list[tuple[str, Gtk.Entry, Gtk.Entry]] = []
        for s in slots:
            r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            t_e = Gtk.Entry()
            t_e.set_size_request(80, -1)
            t_e.set_text(str(s.get("time") or ""))
            n_e = Gtk.Entry()
            n_e.set_hexpand(True)
            n_e.set_text(str(s.get("name") or ""))
            r.append(t_e)
            r.append(n_e)
            box.append(r)
            rows.append((str(s["key"]), t_e, n_e))
        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        save = Gtk.Button(label="Salvar")
        save.add_css_class("primary-action")

        def do_save(*_):
            updated = [{"key": k, "time": te.get_text().strip(), "name": ne.get_text().strip()} for k, te, ne in rows]
            self.container.routine.update_preferences(
                {"meal_slots": updated, "meal_names": [u["name"] for u in updated]}
            )
            dlg.close()
            self.refresh()
            self.on_data_changed("Horários das refeições atualizados.", None)

        save.connect("clicked", do_save)
        btns.append(cancel)
        btns.append(save)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _open_custom_description_dialog(self, item: dict) -> None:
        dlg = Gtk.Window(title="Atividade e detalhe do bloco", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(400, 360)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        sel_w = ActivitySelectorWidget(
            self.container,
            initial_activity_id=item.get("activity_id"),
            initial_detail=item.get("custom_description") or "",
            show_detail=True,
            allow_none=True,
        )
        box.append(sel_w)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Salvar")
        save_btn.add_css_class("primary-action")

        def do_save(*_):
            self._apply_block_day_change(
                item=item,
                activity_id=sel_w.get_selected_activity_id(),
                custom_description=sel_w.get_detail(),
            )
            dlg.close()

        save_btn.connect("clicked", do_save)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        btns.append(cancel)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _quick_water(self, amount_ml: int) -> None:
        wid = self.container.body.log_water(amount_ml, local_date=self.active_date)
        self.refresh()
        self.on_data_changed(
            f"+{format_int_br(amount_ml)} ml registrados.",
            lambda w=wid: self.container.body.delete_water(w),
        )

    def _open_free_water_dialog(self) -> None:
        dlg = Gtk.Window(title="Água (quantidade livre)", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(360, 175)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        entry = Gtk.Entry(placeholder_text="Volume em ml (ex.: 350)")
        err_lbl = Gtk.Label(xalign=0.0)
        err_lbl.add_css_class("muted")
        err_lbl.set_wrap(True)
        box.append(Gtk.Label(label="Volume inteiro em ml:", xalign=0.0))
        box.append(entry)
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Registrar")
        save_btn.add_css_class("primary-action")
        saving_flag = {"busy": False}

        def do_save(*_):
            if saving_flag["busy"]:
                return
            saving_flag["busy"] = True
            save_btn.set_sensitive(False)
            try:
                val = parse_positive_int_br(entry.get_text(), "Volume (ml)")
                wid = self.container.body.log_water(val, local_date=self.active_date)
                dlg.close()
                self.refresh()
                self.on_data_changed(
                    f"+{format_int_br(val)} ml registrados.",
                    lambda w=wid: self.container.body.delete_water(w),
                )
            except ValueError as exc:
                err_lbl.set_text(str(exc))
                save_btn.set_sensitive(True)
                saving_flag["busy"] = False
            except Exception:
                err_lbl.set_text("Não foi possível registrar o volume. Digite um número inteiro positivo.")
                save_btn.set_sensitive(True)
                saving_flag["busy"] = False

        entry.connect("activate", do_save)
        save_btn.connect("clicked", do_save)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        btns.append(cancel)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()
        entry.grab_focus()

    def _open_meal_dialog(self) -> None:
        dlg = Gtk.Window(title="Registrar refeição avulsa", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(360, 210)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        name_entry = Gtk.Entry(placeholder_text="Nome (ex.: Lanche extra)")
        desc_entry = Gtk.Entry(placeholder_text="Descrição opcional")
        err_lbl = Gtk.Label(xalign=0.0)
        box.append(Gtk.Label(label="Refeição:", xalign=0.0))
        box.append(name_entry)
        box.append(desc_entry)
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Salvar refeição")
        save_btn.add_css_class("primary-action")

        def do_save(*_):
            try:
                name = name_entry.get_text().strip() or "Refeição"
                mid = self.container.body.log_meal(name, desc_entry.get_text(), local_date=self.active_date)
                dlg.close()
                self.refresh()
                self.on_data_changed(
                    f"{name} registrada.",
                    lambda m=mid: self.container.body.delete_meal(m),
                )
            except Exception as exc:
                err_lbl.set_text(str(exc))

        save_btn.connect("clicked", do_save)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        btns.append(cancel)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _open_study_dialog(self) -> None:
        self._open_block_register_dialog(None)

    def _open_block_register_dialog(self, item: dict | None) -> None:
        dlg = Gtk.Window(
            title="Registrar ou corrigir bloco de estudo" if item else "Registrar estudo avulso",
            transient_for=self._parent_win(),
            modal=True,
        )
        dlg.set_default_size(460, 460)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        if item and item.get("sessions"):
            box.append(Gtk.Label(label="Sessões registradas neste bloco:", xalign=0.0))
            for sess in item["sessions"]:
                s_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                act = sess.get("activity_name") or "Sem atividade"
                subj = f" · {sess['subject']}" if sess.get("subject") else ""
                s_lbl = Gtk.Label(
                    label=f"{format_minutes_hm(int(sess['duration_minutes']))} · {act}{subj}",
                    xalign=0.0,
                )
                s_lbl.set_hexpand(True)
                s_row.append(s_lbl)
                del_s = Gtk.Button(label="Remover")
                del_s.connect(
                    "clicked",
                    lambda _b, sid=int(sess["id"]): (
                        self.container.study.delete_session(sid),
                        dlg.close(),
                        self.refresh(),
                        self.on_data_changed("Sessão removida.", None),
                    ),
                )
                s_row.append(del_s)
                box.append(s_row)

        box.append(Gtk.Label(label="Atividade e detalhe:", xalign=0.0))
        sel_w = ActivitySelectorWidget(
            self.container,
            initial_activity_id=item.get("activity_id") if item else None,
            initial_detail=(item.get("custom_description") or "") if item else "",
            show_detail=True,
            allow_none=True,
        )
        box.append(sel_w)

        default_mins = (
            max(1, item["remaining_minutes"]) if (item and item["remaining_minutes"] > 0)
            else (item["planned_minutes"] if item else 50)
        )
        mins_spin = Gtk.SpinButton.new_with_range(1, 720, 5)
        mins_spin.set_value(default_mins)
        box.append(Gtk.Label(label="Duração efetiva (minutos):", xalign=0.0))
        box.append(mins_spin)

        err_lbl = Gtk.Label(xalign=0.0)
        err_lbl.add_css_class("muted")
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Salvar registro")
        save_btn.add_css_class("primary-action")

        def do_save(*_):
            save_btn.set_sensitive(False)
            try:
                aid = sel_w.get_selected_activity_id()
                det = sel_w.get_detail()
                mins = int(mins_spin.get_value())

                if item:
                    sid = self.container.today.record_block_part(
                        block_id=int(item["block_id"]),
                        occurrence_date=date.fromisoformat(item["original_date"]),
                        duration_minutes=mins,
                        project_id=None,
                        activity_id=aid,
                        subject=det,
                        task_id=None,
                    )
                else:
                    sid = self.container.study.record_session(
                        local_date=self.active_date,
                        duration_minutes=mins,
                        activity_id=aid,
                        subject=det,
                    )

                dlg.close()
                self.refresh()
                self.on_data_changed(
                    f"Estudo salvo: {format_minutes_hm(mins)}.",
                    lambda s_id=sid: self.container.study.delete_session(s_id),
                )
            except Exception as exc:
                err_lbl.set_text(str(exc))
                save_btn.set_sensitive(True)

        save_btn.connect("clicked", do_save)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        btns.append(cancel)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _open_reschedule_dialog(self, item: dict) -> None:
        dlg = Gtk.Window(title="Reagendar bloco", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(360, 200)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        date_entry = Gtk.Entry()
        date_entry.set_text(format_date_br(self.active_date + timedelta(days=1)))
        box.append(Gtk.Label(label="Nova data (dd/mm/aaaa):", xalign=0.0))
        box.append(date_entry)

        rem_check = Gtk.CheckButton(label="Mover apenas saldo restante")
        rem_check.set_active(item["logged_minutes"] > 0)
        box.append(rem_check)

        err_lbl = Gtk.Label(xalign=0.0)
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Reagendar")
        save_btn.add_css_class("primary-action")

        def do_move(*_):
            try:
                nd = parse_date_br_or_iso(date_entry.get_text())
                self.container.today.reschedule_block_occurrence(
                    block_id=int(item["block_id"]),
                    original_date=date.fromisoformat(item["original_date"]),
                    new_date=nd,
                    move_only_remaining_balance=rem_check.get_active(),
                )
                dlg.close()
                self.refresh()
                self.on_data_changed(f"Bloco reagendado para {format_date_br(nd)}.", None)
            except Exception as exc:
                err_lbl.set_text(str(exc))

        save_btn.connect("clicked", do_move)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        btns.append(cancel)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _open_sleep_dialog(self) -> None:
        existing_logs = self.container.body.list_sleep(self.active_date, self.active_date)
        existing = existing_logs[0] if existing_logs else None
        dlg = Gtk.Window(title="Registrar sono", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(360, 230)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        init_mins = int(existing["duration_minutes"]) if existing else 450
        init_h, init_m = divmod(init_mins, 60)

        box.append(Gtk.Label(label=f"Duração real na data de despertar ({format_date_br(self.active_date)}):", xalign=0.0))
        hm_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        h_spin = Gtk.SpinButton.new_with_range(0, 20, 1)
        h_spin.set_value(init_h)
        m_spin = Gtk.SpinButton.new_with_range(0, 55, 5)
        m_spin.set_value(init_m - (init_m % 5))
        hm_row.append(h_spin)
        hm_row.append(Gtk.Label(label="h", xalign=0.0))
        hm_row.append(m_spin)
        hm_row.append(Gtk.Label(label="min", xalign=0.0))
        box.append(hm_row)

        err_lbl = Gtk.Label(xalign=0.0)
        err_lbl.set_wrap(True)
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Salvar sono")
        save_btn.add_css_class("primary-action")

        def do_save(*_):
            try:
                total_min = int(h_spin.get_value()) * 60 + int(m_spin.get_value())
                tz = ZoneInfo(self.container.routine.timezone_name())
                wake_dt = datetime.combine(self.active_date, time(7, 0), tzinfo=tz)
                sleep_dt = wake_dt - timedelta(minutes=total_min)
                if existing and total_min > 0:
                    from progress.domain.dates import compute_sleep_span
                    s_utc, e_utc, _, a_iso = compute_sleep_span(sleep_dt, wake_dt, self.container.routine.timezone_name())
                    with self.container.db.transaction() as conn:
                        from progress.storage.repositories import BodyRepository
                        BodyRepository.update_sleep(
                            conn,
                            int(existing["id"]),
                            total_min,
                            s_utc,
                            e_utc,
                            a_iso,
                            existing.get("readiness_rating"),
                            existing.get("notes") or "",
                        )
                    dlg.close()
                    self.refresh()
                    self.on_data_changed(f"Sono atualizado: {format_minutes_hm(total_min)}.", None)
                else:
                    sid, _ = self.container.body.log_sleep(
                        sleep_dt, wake_dt, readiness_rating=None
                    )
                    dlg.close()
                    self.refresh()
                    self.on_data_changed(
                        f"Sono registrado: {format_minutes_hm(total_min)}.",
                        lambda s=sid: self.container.body.delete_sleep(s),
                    )
            except Exception as exc:
                err_lbl.set_text(str(exc))

        save_btn.connect("clicked", do_save)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        btns.append(cancel)
        if existing:
            del_b = Gtk.Button(label="Remover")
            del_b.connect(
                "clicked",
                lambda *_: (
                    self.container.body.delete_sleep(int(existing["id"])),
                    dlg.close(),
                    self.refresh(),
                    self.on_data_changed("Registro de sono removido.", None),
                ),
            )
            btns.append(del_b)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _skip_block(self, block_id: int, original_date: date) -> None:
        self.container.today.skip_block_occurrence(block_id, original_date)
        self.refresh()
        self.on_data_changed("Bloco pulado (meta mantida).", None)

    def _cancel_block(self, block_id: int, original_date: date) -> None:
        self.container.today.cancel_block_occurrence(block_id, original_date)
        self.refresh()
        self.on_data_changed("Planejamento do dia cancelado.", None)
