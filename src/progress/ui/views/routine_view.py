"""Tela Rotina e Metas: semana cronológica, metas semanais Calistenia/Cardio, grade editável de 10 blocos e atividades."""

from __future__ import annotations

from datetime import date
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from progress.constants import (
    DEFAULT_HYDRATION_GOAL_ML,
    DEFAULT_NUTRITION_GOAL,
    DEFAULT_SLEEP_GOAL_MINUTES,
    EXAMPLE_STUDY_SCHEDULE,
    DEFAULT_TIMER_BREAK_MINUTES,
    DEFAULT_TIMER_FOCUS_MINUTES,
    DEFAULT_WEEKLY_CALISTHENICS_GOAL,
    DEFAULT_WEEKLY_CARDIO_GOAL,
    MASK_EVERY_DAY,
    MASK_MON_FRI,
    MASK_MON_SAT,
    WEEKDAY_NAMES_SHORT,
)
from progress.domain.dates import (
    format_clock_minute,
    format_date_br,
    format_minutes_hm,
    format_weekdays_readable,
    normalize_search_text,
    parse_date_br_or_iso,
    week_bounds_monday,
)
from progress.services.container import AppContainer
from progress.storage.migrations import _V5_ACTIVITY_EQUIVALENTS
from progress.ui.widgets.activity_selector import ActivitySelectorWidget, Time24hControl


class RoutineView(Gtk.Box):
    def __init__(
        self,
        container: AppContainer,
        on_data_changed: Callable[[str, Callable[[], None] | None], None],
        on_open_today: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.container = container
        self.on_data_changed = on_data_changed
        self.on_open_today = on_open_today

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(label="Rotina e Metas", xalign=0.0)
        title.add_css_class("page-title")
        title.set_hexpand(True)
        hdr.append(title)

        apply10_btn = Gtk.Button(label="Aplicar 10 blocos de estudo")
        apply10_btn.connect("clicked", lambda *_: self.open_apply_10_blocks_dialog())
        hdr.append(apply10_btn)

        new_block_btn = Gtk.Button(label="Novo bloco")
        new_block_btn.add_css_class("primary-action")
        new_block_btn.connect("clicked", lambda *_: self.open_new_block_dialog())
        hdr.append(new_block_btn)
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

    @staticmethod
    def _make_date_entry(initial_date: date) -> Gtk.Entry:
        e = Gtk.Entry()
        e.set_width_chars(12)
        e.set_max_width_chars(14)
        e.set_size_request(126, -1)
        e.set_text(format_date_br(initial_date))
        e.set_tooltip_text("Data inicial de vigência (dd/mm/aaaa)")
        return e

    @staticmethod
    def _is_block_current(block: dict, ref_date: date) -> bool:
        until = block.get("effective_until")
        return not until or date.fromisoformat(str(until)) >= ref_date

    def refresh(self) -> None:
        while True:
            ch = self.body_box.get_first_child()
            if ch is None:
                break
            self.body_box.remove(ch)

        today = self.container.routine.today()
        goals_rows = self.container.routine.list_area_goals()
        blocks = [
            b for b in self.container.routine.list_blocks(include_paused=True, study_only=True)
            if self._is_block_current(b, today)
        ]

        # 1. Resumo semanal em ordem cronológica (foco separado das pausas)
        week_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        week_card.add_css_class("surface-card")
        w_hdr = Gtk.Label(label="Resumo da semana típica (Estudos)", xalign=0.0)
        w_hdr.add_css_class("section-title")
        week_card.append(w_hdr)

        summary_days = self.container.routine.get_weekly_routine_summary(today)
        for day_info in summary_days:
            r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            wname = WEEKDAY_NAMES_SHORT[int(day_info["weekday_index"])]
            day_lbl = Gtk.Label(label=f"{wname} ({format_date_br(day_info['date'])})", xalign=0.0)
            day_lbl.set_size_request(150, -1)
            r.append(day_lbl)

            if day_info["blocks"]:
                parts_txt = []
                for it in day_info["blocks"]:
                    s_m = it.get("start_minute")
                    f_m = int(it.get("focus_minutes") or it.get("duration_minutes") or 0)
                    tm_s = f"{format_clock_minute(s_m)}–{format_clock_minute(s_m + f_m)}" if s_m is not None else "Livre"
                    a_nm = it.get("activity_name") or it.get("title") or "Estudo"
                    parts_txt.append(f"{tm_s} {a_nm}")
                times_txt = ", ".join(parts_txt)
            else:
                times_txt = "Dia livre / descanso"
            items_lbl = Gtk.Label(label=times_txt, xalign=0.0)
            items_lbl.add_css_class("muted")
            items_lbl.set_hexpand(True)
            items_lbl.set_ellipsize(3)
            r.append(items_lbl)

            tot_parts = []
            if day_info["focus_minutes"] > 0:
                tot_parts.append(f"{format_minutes_hm(day_info['focus_minutes'])} foco")
            if day_info["break_minutes"] > 0:
                tot_parts.append(f"{format_minutes_hm(day_info['break_minutes'])} pausas")
            tot_lbl = Gtk.Label(label=" · ".join(tot_parts) if tot_parts else "—", xalign=1.0)
            tot_lbl.add_css_class("mono-num")
            r.append(tot_lbl)
            week_card.append(r)

        wk_blocks = sum(int(d.get("block_count") or 0) for d in summary_days)
        wk_focus = sum(int(d.get("focus_minutes") or 0) for d in summary_days)
        wk_break = sum(int(d.get("break_minutes") or 0) for d in summary_days)
        wk_tot_lbl = Gtk.Label(
            label=(
                f"Total semanal: {wk_blocks} blocos · "
                f"{format_minutes_hm(wk_focus)} de foco · {format_minutes_hm(wk_break)} de pausas"
            ),
            xalign=0.0,
        )
        wk_tot_lbl.add_css_class("muted")
        wk_tot_lbl.add_css_class("mono-num")
        week_card.append(wk_tot_lbl)
        self.body_box.append(week_card)

        # 2. Metas por área e vigência
        goals_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        goals_card.add_css_class("surface-card")
        g_hdr = Gtk.Label(label="Metas diárias e semanais por área e vigência", xalign=0.0)
        g_hdr.add_css_class("section-title")
        goals_card.append(g_hdr)

        day_ov = self.container.today.get_day_overview(today)
        avail_mins = sum(
            int(b.get("focus_minutes") or b.get("planned_minutes") or 0)
            for b in day_ov.get("all_routine_study_blocks") or []
        )
        sel_mins = int(day_ov["study_planned_minutes"])
        sel_txt = format_minutes_hm(sel_mins) if sel_mins > 0 else "Sem meta selecionada"
        st_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        st_lbl = Gtk.Label(
            label=(
                f"Estudo hoje: Disponível na rotina: {format_minutes_hm(avail_mins)} · "
                f"Selecionado para hoje: {sel_txt}"
            ),
            xalign=0.0,
        )
        st_lbl.set_hexpand(True)
        st_lbl.set_wrap(True)
        st_row.append(st_lbl)
        if self.on_open_today is not None:
            go_today_b = Gtk.Button(label="Ajustar em Hoje")
            go_today_b.connect("clicked", lambda *_: self.on_open_today())
            st_row.append(go_today_b)
        goals_card.append(st_row)

        # Hidratação e Alimentação
        for area, label, unit, pt_unit, default_val, step in (
            ("hydration", "Hidratação", "ml", "ml", DEFAULT_HYDRATION_GOAL_ML, 100),
            ("nutrition", "Alimentação", "meals", "refeições", DEFAULT_NUTRITION_GOAL, 1),
        ):
            latest = next((g for g in reversed(goals_rows) if g["area"] == area), None)
            cur_val = int(latest["target_value"]) if latest else default_val
            cur_enabled = bool(latest["enabled"]) if latest else True
            eff_txt = format_date_br(date.fromisoformat(latest["effective_from"])) if latest else format_date_br(today)

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl = Gtk.Label(label=f"{label} ({pt_unit}, desde {eff_txt}):", xalign=0.0)
            lbl.set_hexpand(True)
            lbl.set_wrap(True)
            row.append(lbl)

            spin = Gtk.SpinButton.new_with_range(0, 10000, step)
            spin.set_value(cur_val)
            spin.set_valign(Gtk.Align.CENTER)
            row.append(spin)

            eff_entry = self._make_date_entry(today)
            eff_entry.set_valign(Gtk.Align.CENTER)
            row.append(eff_entry)

            chk = Gtk.CheckButton(label="Ativa")
            chk.set_active(cur_enabled)
            chk.set_valign(Gtk.Align.CENTER)
            row.append(chk)

            save_g = Gtk.Button(label="Aplicar a partir de")
            save_g.set_valign(Gtk.Align.CENTER)
            save_g.connect(
                "clicked",
                lambda _b, a=area, u=unit, sp=spin, ck=chk, ee=eff_entry: self._save_area_goal_from_entry(
                    a, u, int(sp.get_value()), ck.get_active(), ee.get_text()
                ),
            )
            row.append(save_g)
            goals_card.append(row)

        # Treino semanal (Calistenia e Cardio, seg a dom, respeitando vigência)
        wk_goals = self.container.routine.list_workout_weekly_goals()
        latest_wk = wk_goals[-1] if wk_goals else None
        cal_t = int(latest_wk["calisthenics_target"]) if latest_wk else DEFAULT_WEEKLY_CALISTHENICS_GOAL
        card_t = int(latest_wk["cardio_target"]) if latest_wk else DEFAULT_WEEKLY_CARDIO_GOAL
        wk_enabled = bool(latest_wk["enabled"]) if latest_wk else False
        wk_since = format_date_br(date.fromisoformat(latest_wk["effective_from"])) if latest_wk else format_date_br(today)

        wk_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        wk_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        wk_left.set_hexpand(True)
        wk_lbl = Gtk.Label(label=f"Treinos na semana (seg–dom, desde {wk_since}):", xalign=0.0)
        wk_lbl.set_wrap(True)
        wk_left.append(wk_lbl)

        wk_spins = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        wk_spins.append(Gtk.Label(label="Calistenia:"))
        cal_spin = Gtk.SpinButton.new_with_range(0, 7, 1)
        cal_spin.set_value(cal_t)
        cal_spin.set_valign(Gtk.Align.CENTER)
        wk_spins.append(cal_spin)

        wk_spins.append(Gtk.Label(label="Cardio:"))
        card_spin = Gtk.SpinButton.new_with_range(0, 7, 1)
        card_spin.set_value(card_t)
        card_spin.set_valign(Gtk.Align.CENTER)
        wk_spins.append(card_spin)
        wk_left.append(wk_spins)
        wk_row.append(wk_left)

        wk_eff_entry = self._make_date_entry(today)
        wk_eff_entry.set_valign(Gtk.Align.CENTER)
        wk_row.append(wk_eff_entry)

        wk_chk = Gtk.CheckButton(label="Ativa")
        wk_chk.set_active(wk_enabled)
        wk_chk.set_valign(Gtk.Align.CENTER)
        wk_row.append(wk_chk)

        wk_apply = Gtk.Button(label="Aplicar a partir de")
        wk_apply.set_valign(Gtk.Align.CENTER)
        wk_apply.connect(
            "clicked",
            lambda *_: self._save_weekly_workout_goals(
                int(cal_spin.get_value()),
                int(card_spin.get_value()),
                wk_chk.get_active(),
                wk_eff_entry.get_text(),
            ),
        )
        wk_row.append(wk_apply)
        goals_card.append(wk_row)

        # Sono (horas e minutos)
        sleep_goals = self.container.routine.list_sleep_goals()
        latest_sl = sleep_goals[-1] if sleep_goals else None
        sl_mins = int(latest_sl["target_minutes"]) if latest_sl else DEFAULT_SLEEP_GOAL_MINUTES
        sl_enabled = bool(latest_sl["enabled"]) if latest_sl else False
        sl_h, sl_m = divmod(sl_mins, 60)

        sl_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sl_origin = (
            f"vigente desde {format_date_br(date.fromisoformat(latest_sl['effective_from']))}"
            if latest_sl
            else "sem meta definida"
        )
        sl_lbl = Gtk.Label(label=f"Sono (horas, {sl_origin}):", xalign=0.0)
        sl_lbl.set_hexpand(True)
        sl_lbl.set_wrap(True)
        sl_row.append(sl_lbl)

        sl_h_spin = Gtk.SpinButton.new_with_range(0, 16, 1)
        sl_h_spin.set_value(sl_h)
        sl_m_spin = Gtk.SpinButton.new_with_range(0, 55, 5)
        sl_m_spin.set_value(sl_m - (sl_m % 5))
        sl_row.append(sl_h_spin)
        sl_row.append(Gtk.Label(label="h"))
        sl_row.append(sl_m_spin)
        sl_row.append(Gtk.Label(label="min"))

        sl_eff_e = self._make_date_entry(today)
        sl_row.append(sl_eff_e)

        sl_chk = Gtk.CheckButton(label="Ativa")
        sl_chk.set_active(sl_enabled)
        sl_row.append(sl_chk)

        sl_save = Gtk.Button(label="Aplicar")
        sl_save.connect(
            "clicked",
            lambda *_: self._save_sleep_goal(
                int(sl_h_spin.get_value()) * 60 + int(sl_m_spin.get_value()),
                sl_chk.get_active(),
                sl_eff_e.get_text(),
            ),
        )
        sl_row.append(sl_save)
        goals_card.append(sl_row)
        self.body_box.append(goals_card)

        # 3. Blocos recorrentes (somente Estudo)
        blk_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        blk_card.add_css_class("surface-card")
        b_hdr = Gtk.Label(label="Blocos de estudo na rotina", xalign=0.0)
        b_hdr.add_css_class("section-title")
        blk_card.append(b_hdr)

        if not blocks:
            blk_card.append(
                Gtk.Label(
                    label="Nenhum bloco configurado ainda. Use 'Aplicar 10 blocos de estudo' ou 'Novo bloco'.",
                    xalign=0.0,
                )
            )

        for b in blocks:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("block-row")
            days_txt = format_weekdays_readable(int(b["weekdays_mask"]), single_date=b.get("single_date"))
            paused_txt = " · [Pausado]" if b["paused"] else ""
            f_min = int(b.get("focus_minutes") or b["duration_minutes"])
            brk_min = int(b.get("break_minutes") or 0)
            s_min = b.get("start_minute")
            time_span = (
                f"{format_clock_minute(s_min)}–{format_clock_minute(int(s_min) + f_min)}"
                if s_min is not None
                else "Sem horário"
            )
            act_name = b.get("activity_name") or "Atividade pendente"
            until_txt = (
                f" até {format_date_br(date.fromisoformat(b['effective_until']))}"
                if b.get("effective_until")
                else ""
            )

            info_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            info_col.set_hexpand(True)
            main_lbl = Gtk.Label(
                label=(
                    f"{time_span} · {act_name} "
                    f"({f_min}+{brk_min} min · {days_txt} · vigência {format_date_br(date.fromisoformat(b['effective_from']))}{until_txt}){paused_txt}"
                ),
                xalign=0.0,
            )
            main_lbl.set_wrap(True)
            info_col.append(main_lbl)
            det_txt = (b.get("default_detail") or "").strip()
            if det_txt:
                det_lbl = Gtk.Label(label=det_txt, xalign=0.0)
                det_lbl.add_css_class("muted")
                det_lbl.set_wrap(True)
                info_col.append(det_lbl)
            row.append(info_col)

            edit_btn = Gtk.Button(label="Editar")
            edit_btn.connect("clicked", lambda btn, blk=b: self.open_edit_block_dialog(blk, return_focus_to=btn))
            row.append(edit_btn)

            pause_btn = Gtk.Button(label="Retomar" if b["paused"] else "Pausar")
            pause_btn.connect(
                "clicked",
                lambda _btn, bid=int(b["id"]), p=not bool(b["paused"]): self._toggle_pause(bid, p),
            )
            row.append(pause_btn)

            dup_btn = Gtk.Button(label="Duplicar")
            dup_btn.connect("clicked", lambda _btn, bid=int(b["id"]): self._dup_block(bid))
            row.append(dup_btn)

            del_btn = Gtk.Button(label="Excluir")
            del_btn.connect("clicked", lambda btn, blk=b: self._confirm_delete_block(blk, today, return_focus_to=btn))
            row.append(del_btn)
            blk_card.append(row)

        self.body_box.append(blk_card)

        # 4. Atividades de estudo (criar, editar, excluir com substituição/pendente)
        act_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        act_card.add_css_class("surface-card")
        h_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        h_lbl = Gtk.Label(label="Atividades de estudo", xalign=0.0)
        h_lbl.add_css_class("section-title")
        h_lbl.set_hexpand(True)
        h_top.append(h_lbl)
        add_act_btn = Gtk.Button(label="Nova atividade")
        add_act_btn.connect("clicked", lambda *_: self._open_new_activity_dialog())
        h_top.append(add_act_btn)
        act_card.append(h_top)

        acts = self.container.routine.list_activities()
        if not acts:
            act_card.append(Gtk.Label(label="Nenhuma atividade ativa.", xalign=0.0))
        for a in acts:
            ar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            a_lbl = Gtk.Label(label=a["name"], xalign=0.0)
            a_lbl.set_hexpand(True)
            ar.append(a_lbl)
            ren_b = Gtk.Button(label="Editar")
            ren_b.add_css_class("flat")
            ren_b.connect("clicked", lambda _b, act=a: self._open_rename_activity_dialog(act))
            ar.append(ren_b)
            del_a_b = Gtk.Button(label="Excluir")
            del_a_b.add_css_class("flat")
            del_a_b.connect("clicked", lambda _b, act=a: self._confirm_delete_activity(act))
            ar.append(del_a_b)
            act_card.append(ar)
        self.body_box.append(act_card)

    def _save_area_goal_from_entry(self, area: str, unit: str, value: int, enabled: bool, eff_txt: str) -> None:
        try:
            eff = parse_date_br_or_iso(eff_txt)
        except Exception as exc:
            self.on_data_changed(f"Data inválida: {exc}", None)
            return
        self.container.routine.set_area_goal(
            area=area,
            target_value=value,
            unit=unit,
            weekdays_mask=MASK_EVERY_DAY,
            effective_from=eff,
            enabled=enabled,
        )
        self.refresh()
        self.on_data_changed(f"Meta atualizada a partir de {format_date_br(eff)}.", None)

    def _save_weekly_workout_goals(self, cal_target: int, cardio_target: int, enabled: bool, eff_txt: str) -> None:
        try:
            eff = parse_date_br_or_iso(eff_txt)
        except Exception as exc:
            self.on_data_changed(f"Data inválida: {exc}", None)
            return
        self.container.routine.set_workout_weekly_goal(
            calisthenics_target=cal_target,
            cardio_target=cardio_target,
            effective_from=eff,
            enabled=enabled,
        )
        self.refresh()
        self.on_data_changed(
            f"Metas semanais de treino ({cal_target} Calistenia · {cardio_target} Cardio) vigentes a partir de {format_date_br(eff)}.",
            None,
        )

    def _save_sleep_goal(self, target_minutes: int, enabled: bool, eff_txt: str) -> None:
        try:
            eff = parse_date_br_or_iso(eff_txt)
        except Exception as exc:
            self.on_data_changed(f"Data inválida: {exc}", None)
            return
        self.container.routine.set_sleep_goal(
            target_minutes=target_minutes,
            effective_from=eff,
            enabled=enabled,
        )
        self.refresh()
        self.on_data_changed(f"Meta de sono atualizada a partir de {format_date_br(eff)}.", None)

    def _toggle_pause(self, block_id: int, paused: bool) -> None:
        self.container.routine.set_block_paused(block_id, paused)
        self.refresh()
        self.on_data_changed("Bloco atualizado.", None)

    def _dup_block(self, block_id: int) -> None:
        self.container.routine.duplicate_block(block_id)
        self.refresh()
        self.on_data_changed("Bloco duplicado.", None)

    def _confirm_delete_block(self, block: dict, today: date, return_focus_to: Gtk.Widget | None = None) -> None:
        s_m = block.get("start_minute")
        f_m = int(block.get("focus_minutes") or block["duration_minutes"])
        tm_lbl = (
            f"{format_clock_minute(s_m)}–{format_clock_minute(int(s_m) + f_m)}"
            if s_m is not None
            else (block.get("activity_name") or block["title"])
        )
        act_lbl = block.get("activity_name") or block["title"]
        days_txt = format_weekdays_readable(int(block["weekdays_mask"]), single_date=block.get("single_date"))
        dlg = Gtk.Window(
            title=f"Excluir bloco {tm_lbl}?",
            transient_for=self._parent_win(),
            modal=True,
        )
        dlg.set_default_size(420, 190)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        msg_lbl = Gtk.Label(
            label=(
                f"Excluir '{tm_lbl} · {act_lbl}' ({days_txt})?\n"
                "O bloco sairá da rotina e os próximos horários serão removidos. Seu histórico de estudos será mantido."
            ),
            xalign=0.0,
        )
        msg_lbl.set_wrap(True)
        box.append(msg_lbl)

        err_lbl = Gtk.Label(xalign=0.0)
        err_lbl.set_wrap(True)
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda *_: dlg.close())

        confirm_btn = Gtk.Button(label="Confirmar exclusão")
        confirm_btn.add_css_class("primary-action")

        def do_delete(*_):
            try:
                self.container.routine.delete_block(int(block["id"]), from_date=today)
                dlg.close()
                self.refresh()
                self.on_data_changed("Bloco excluído da rotina (histórico preservado).", None)
            except Exception as exc:
                err_lbl.set_text(str(exc))

        confirm_btn.connect("clicked", do_delete)
        btns.append(cancel_btn)
        btns.append(confirm_btn)
        box.append(btns)
        dlg.set_child(box)
        if return_focus_to is not None:
            dlg.connect("close-request", lambda *_: (return_focus_to.grab_focus(), False)[1])
        dlg.present()
        cancel_btn.grab_focus()

    # ------------------------------------------------------------------
    # Grade editável de 10 blocos de estudo
    # ------------------------------------------------------------------
    def open_generic_blocks_dialog(self) -> None:
        self.open_apply_10_blocks_dialog()

    def open_apply_8_blocks_dialog(self) -> None:
        self.open_apply_10_blocks_dialog()

    def open_apply_10_blocks_dialog(self, *, use_template: bool = False) -> None:
        today = self.container.routine.today()
        existing_study = [
            b for b in self.container.routine.list_blocks(include_paused=False, study_only=True)
            if self._is_block_current(b, today)
        ]
        acts = self.container.routine.list_activities(include_archived=False)
        acts_by_norm = {normalize_search_text(a["name"]): int(a["id"]) for a in acts}

        def resolve_default_activity_id(act_name: str) -> int | None:
            eqs = _V5_ACTIVITY_EQUIVALENTS.get(act_name, (normalize_search_text(act_name),))
            for eq in eqs:
                if eq in acts_by_norm:
                    return acts_by_norm[eq]
            return None

        # Pré-carregar blocos existentes pelos horários ou configuração padrão dos 10 blocos
        by_start: dict[int, dict] = {}
        for b in existing_study:
            if b.get("start_minute") is not None and not b.get("single_date"):
                by_start.setdefault(int(b["start_minute"]), b)

        dlg = Gtk.Window(
            title="Configurar 10 blocos de estudo",
            transient_for=self._parent_win(),
            modal=True,
        )
        dlg.set_default_size(970, 680)
        outer_scroll = Gtk.ScrolledWindow()
        outer_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        outer_scroll.set_vexpand(True)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        intro = Gtk.Label(
            label="Edite cada linha antes de aplicar. O foco é calculado entre Início e Fim; a pausa após o foco fica fora da meta.",
            xalign=0.0,
        )
        intro.add_css_class("muted")
        intro.set_wrap(True)
        box.append(intro)

        # Cabeçalho da tabela
        hdr_row = Gtk.Grid()
        hdr_row.set_column_spacing(8)
        for c_i, (h_txt, w_px) in enumerate(
            [("Bloco", 45), ("Início", 118), ("Fim do foco", 118), ("Atividade", 190), ("Descrição opcional", 155), ("Pausa (min)", 105)]
        ):
            hl = Gtk.Label(label=h_txt, xalign=0.0)
            hl.add_css_class("muted")
            hl.set_size_request(w_px, -1)
            if c_i in (3, 4):
                hl.set_hexpand(True)
            hdr_row.attach(hl, c_i, 0, 1, 1)
        box.append(hdr_row)

        first_blk = next(iter(by_start.values()), None)
        row_controls: list[dict] = []
        day_checks: list[Gtk.CheckButton] = []
        totals_lbl = Gtk.Label(label="", xalign=0.0)
        totals_lbl.add_css_class("mono-num")
        totals_lbl.add_css_class("section-title")

        def collect_rows_payload() -> list[dict]:
            payload: list[dict] = []
            for rc in row_controls:
                payload.append(
                    {
                        "break_minutes": rc["pause"].get_value_as_int(),
                        "start_minute": rc["start"].get_minute(),
                        "end_minute": rc["end"].get_minute(),
                        "activity_id": rc["activity"].get_selected_activity_id(),
                        "default_detail": rc["detail"].get_text().strip(),
                        "existing_block_id": rc["existing_block_id"],
                    }
                )
            return payload

        def recompute_totals_and_errors(*_args) -> None:
            val = self.container.routine.validate_study_blocks_grid(collect_rows_payload())
            f_txt = format_minutes_hm(val["total_focus_minutes"]) if val["total_focus_minutes"] > 0 else "0 min"
            b_txt = format_minutes_hm(val["total_break_minutes"]) if val["total_break_minutes"] > 0 else "0 min"
            n_blocks = len(row_controls)
            daily_part = f"Total diário previsto: {f_txt} de foco · {b_txt} de pausas ({n_blocks} blocos)"
            active_days = sum(1 for c in day_checks if c.get_active())
            if active_days > 0:
                wk_focus = val["total_focus_minutes"] * active_days
                wk_blocks = n_blocks * active_days
                wk_txt = format_minutes_hm(wk_focus) if wk_focus > 0 else "0 min"
                totals_lbl.set_text(f"{daily_part} · Semanal ({active_days}d): {wk_txt} ({wk_blocks} blocos)")
            else:
                totals_lbl.set_text(daily_part)
            for idx, rc in enumerate(row_controls):
                err = val["row_errors"].get(idx)
                if err:
                    rc["err_lbl"].set_text(f"Linha {idx + 1}: {err}")
                    rc["err_lbl"].set_visible(True)
                else:
                    rc["err_lbl"].set_text("")
                    rc["err_lbl"].set_visible(False)

        for code, def_start, def_act_name, focus, pause in EXAMPLE_STUDY_SCHEDULE:
            ex_b = None if use_template else by_start.get(def_start)
            init_start = int(ex_b["start_minute"]) if ex_b and ex_b.get("start_minute") is not None else def_start
            init_focus = int(ex_b.get("focus_minutes") or ex_b["duration_minutes"]) if ex_b else focus
            init_end = init_start + init_focus
            init_aid = ex_b.get("activity_id") if ex_b else resolve_default_activity_id(def_act_name)
            init_det = (ex_b.get("default_detail") or "") if ex_b else ""

            row_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            row_grid = Gtk.Grid()
            row_grid.set_column_spacing(8)

            n_lbl = Gtk.Label(label=code, xalign=0.0)
            n_lbl.add_css_class("mono-num")
            n_lbl.set_size_request(45, -1)

            start_ctrl = Time24hControl(init_start, allow_2400=False, on_changed=recompute_totals_and_errors)
            end_ctrl = Time24hControl(init_end, allow_2400=True, on_changed=recompute_totals_and_errors)
            act_sel = ActivitySelectorWidget(
                self.container,
                initial_activity_id=init_aid,
                show_detail=False,
                allow_none=True,
                none_label="Escolher depois",
                compact=True,
            )
            act_sel.set_size_request(175, -1)
            det_entry = Gtk.Entry(placeholder_text="Descrição opcional")
            det_entry.set_hexpand(True)
            det_entry.set_text(init_det)

            row_grid.attach(n_lbl, 0, 0, 1, 1)
            row_grid.attach(start_ctrl, 1, 0, 1, 1)
            row_grid.attach(end_ctrl, 2, 0, 1, 1)
            row_grid.attach(act_sel, 3, 0, 1, 1)
            row_grid.attach(det_entry, 4, 0, 1, 1)
            pause_spin = Gtk.SpinButton.new_with_range(0, 60, 1)
            pause_spin.set_value(int(ex_b.get("break_minutes") or 0) if ex_b else pause)
            pause_spin.connect("value-changed", recompute_totals_and_errors)
            row_grid.attach(pause_spin, 5, 0, 1, 1)
            row_wrap.append(row_grid)

            r_err = Gtk.Label(xalign=0.0)
            r_err.add_css_class("muted")
            r_err.set_visible(False)
            row_wrap.append(r_err)

            box.append(row_wrap)
            row_controls.append(
                {
                    "pause": pause_spin,
                    "start": start_ctrl,
                    "end": end_ctrl,
                    "activity": act_sel,
                    "detail": det_entry,
                    "err_lbl": r_err,
                    "existing_block_id": int(ex_b["id"]) if ex_b else None,
                }
            )

        box.append(totals_lbl)

        # Controles compartilhados da grade: dias da semana, vigência e conflitos
        cfg_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)

        cfg_row.append(Gtk.Label(label="Início da vigência:"))
        eff_e = self._make_date_entry(today)
        cfg_row.append(eff_e)
        box.append(cfg_row)

        days_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        default_mask = int(first_blk["weekdays_mask"]) if first_blk and not use_template else MASK_MON_SAT
        for idx, d_name in enumerate(WEEKDAY_NAMES_SHORT):
            c = Gtk.CheckButton(label=d_name)
            c.set_active(bool(default_mask & (1 << idx)))
            c.connect("toggled", recompute_totals_and_errors)
            day_checks.append(c)
            days_box.append(c)
        b_mf = Gtk.Button(label="Seg a sex")
        b_mf.add_css_class("flat")
        b_mf.connect("clicked", lambda *_: [c.set_active(i < 5) for i, c in enumerate(day_checks)])
        b_ms = Gtk.Button(label="Seg a sáb")
        b_ms.add_css_class("flat")
        b_ms.connect("clicked", lambda *_: [c.set_active(i < 6) for i, c in enumerate(day_checks)])
        b_all = Gtk.Button(label="Todos")
        b_all.add_css_class("flat")
        b_all.connect("clicked", lambda *_: [c.set_active(True) for c in day_checks])
        days_box.append(b_mf)
        days_box.append(b_ms)
        days_box.append(b_all)
        box.append(days_box)
        recompute_totals_and_errors()

        replace_chk = Gtk.CheckButton(label="Substituir blocos de estudo anteriores a partir desta data (preserva histórico)")
        replace_chk.set_active(False)
        box.append(replace_chk)

        err_lbl = Gtk.Label(xalign=0.0)
        err_lbl.set_wrap(True)
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda *_: dlg.close())
        apply_btn = Gtk.Button(label="Aplicar 10 blocos")
        apply_btn.add_css_class("primary-action")
        saving = {"busy": False}

        def do_apply(*_):
            if saving["busy"]:
                return
            err_lbl.set_text("")
            recompute_totals_and_errors()
            saving["busy"] = True
            apply_btn.set_sensitive(False)
            try:
                mask = 0
                for idx, c in enumerate(day_checks):
                    if c.get_active():
                        mask |= (1 << idx)
                eff = parse_date_br_or_iso(eff_e.get_text())
                res = self.container.routine.apply_study_blocks_grid(
                    collect_rows_payload(),
                    weekdays_mask=mask,
                    effective_from=eff,
                    replace_conflicts=replace_chk.get_active(),
                )
                dlg.close()
                self.refresh()
                self.on_data_changed(
                    (
                        f"Grade de {len(row_controls)} blocos aplicada ({len(res['created_ids'])} criados, {len(res['updated_ids'])} atualizados · "
                        f"{format_minutes_hm(res['total_focus_minutes'])} foco)."
                    ),
                    None,
                )
            except Exception as exc:
                err_lbl.set_text(str(exc))
                saving["busy"] = False
                if apply_btn.get_root() is not None:
                    apply_btn.set_sensitive(True)

        apply_btn.connect("clicked", do_apply)
        if by_start and not use_template:
            template_btn = Gtk.Button(label="Carregar grade de exemplo")
            template_btn.set_tooltip_text("Descarta as edições desta janela e carrega o modelo de segunda a sábado.")

            def load_template(*_):
                dlg.close()
                self.open_apply_10_blocks_dialog(use_template=True)

            template_btn.connect("clicked", load_template)
            btns.append(template_btn)
        btns.append(cancel_btn)
        btns.append(apply_btn)
        box.append(btns)
        outer_scroll.set_child(box)
        dlg.set_child(outer_scroll)
        dlg.present()

    # ------------------------------------------------------------------
    # Novo bloco / Editar bloco (exclusivo para estudos, sem Tipo/Nome)
    # ------------------------------------------------------------------
    def open_new_block_dialog(
        self,
        existing_block: dict | None = None,
        return_focus_to: Gtk.Widget | None = None,
    ) -> None:
        is_edit = existing_block is not None
        today = self.container.routine.today()

        dlg = Gtk.Window(
            title="Editar bloco de estudo" if is_edit else "Novo bloco de estudo",
            transient_for=self._parent_win(),
            modal=True,
        )
        dlg.set_default_size(520, 580)
        outer_scroll = Gtk.ScrolledWindow()
        outer_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        outer_scroll.set_vexpand(True)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        box.append(Gtk.Label(label="Atividade:", xalign=0.0))
        act_selector = ActivitySelectorWidget(
            self.container,
            initial_activity_id=existing_block.get("activity_id") if is_edit else None,
            initial_detail=(existing_block.get("default_detail") or "") if is_edit else "",
            show_detail=True,
            allow_none=True,
            none_label="Escolher depois (em Hoje)",
        )
        box.append(act_selector)

        counts_study_chk = Gtk.CheckButton(label="Entra na meta diária de estudo")
        counts_study_chk.set_active(bool(existing_block.get("counts_as_study", 1)) if is_edit else True)
        box.append(counts_study_chk)

        # Horário 24h (Início, Fim do foco e Pausa)
        init_start = (
            int(existing_block["start_minute"])
            if is_edit and existing_block.get("start_minute") is not None
            else 8 * 60
        )
        init_dur = (
            int(existing_block.get("focus_minutes") or existing_block["duration_minutes"])
            if is_edit
            else DEFAULT_TIMER_FOCUS_MINUTES
        )
        init_end = min(24 * 60, init_start + max(5, init_dur))
        init_brk = (
            int(existing_block.get("break_minutes"))
            if is_edit and existing_block.get("break_minutes") is not None
            else DEFAULT_TIMER_BREAK_MINUTES
        )

        dur_summary_lbl = Gtk.Label(label="", xalign=0.0)
        dur_summary_lbl.add_css_class("muted")
        dur_summary_lbl.add_css_class("mono-num")

        time_err = Gtk.Label(xalign=0.0)
        time_err.add_css_class("muted")
        time_err.set_visible(False)

        start_ctrl: Time24hControl
        end_ctrl: Time24hControl
        brk_spin = Gtk.SpinButton.new_with_range(0, 60, 5)
        brk_spin.set_value(init_brk)

        def sync_dur_summary(*_args) -> None:
            s_m = start_ctrl.get_minute()
            e_m = end_ctrl.get_minute()
            b_m = int(brk_spin.get_value())
            if s_m is None or e_m is None:
                dur_summary_lbl.set_text("Informe horários válidos em HH:MM.")
            elif e_m <= s_m:
                dur_summary_lbl.set_text("O fim do foco deve ser posterior ao início.")
            else:
                foc = e_m - s_m
                res_end = s_m + foc + b_m
                res_txt = f" · Reserva até {format_clock_minute(min(1439, res_end))}" if res_end <= 1440 else ""
                dur_summary_lbl.set_text(f"Foco: {foc} min · Pausa: {b_m} min{res_txt}")

        start_ctrl = Time24hControl(init_start, allow_2400=False, on_changed=sync_dur_summary)
        end_ctrl = Time24hControl(init_end, allow_2400=True, on_changed=sync_dur_summary)
        brk_spin.connect("value-changed", sync_dur_summary)

        time_hdr = Gtk.Label(label="Horários do bloco (relógio 24h):", xalign=0.0)
        box.append(time_hdr)

        row_t = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row_t.append(Gtk.Label(label="Início:"))
        row_t.append(start_ctrl)
        row_t.append(Gtk.Label(label="Fim do foco:"))
        row_t.append(end_ctrl)
        row_t.append(Gtk.Label(label="Pausa (min):"))
        row_t.append(brk_spin)
        box.append(row_t)
        box.append(dur_summary_lbl)
        box.append(time_err)
        sync_dur_summary()

        # Recorrência livre: Semanal, Diária, Única
        rec_dd = Gtk.DropDown.new_from_strings(["Semanal", "Diária", "Repetição única"])
        if is_edit and existing_block.get("single_date"):
            rec_dd.set_selected(2)
        elif is_edit and int(existing_block["weekdays_mask"]) == MASK_EVERY_DAY:
            rec_dd.set_selected(1)
        box.append(Gtk.Label(label="Repetição:", xalign=0.0))
        box.append(rec_dd)

        days_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        days_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        day_checks: list[Gtk.CheckButton] = []
        for idx, d_name in enumerate(WEEKDAY_NAMES_SHORT):
            c = Gtk.CheckButton(label=d_name)
            c.set_active(bool(int(existing_block["weekdays_mask"]) & (1 << idx)) if is_edit else idx < 6)
            day_checks.append(c)
            days_row.append(c)
        days_box.append(days_row)

        day_presets = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        b_mf = Gtk.Button(label="Seg a sex")
        b_mf.add_css_class("flat")
        b_mf.connect("clicked", lambda *_: [c.set_active(i < 5) for i, c in enumerate(day_checks)])
        b_ms = Gtk.Button(label="Seg a sáb")
        b_ms.add_css_class("flat")
        b_ms.connect("clicked", lambda *_: [c.set_active(i < 6) for i, c in enumerate(day_checks)])
        b_all = Gtk.Button(label="Todos os dias")
        b_all.add_css_class("flat")
        b_all.connect("clicked", lambda *_: [c.set_active(True) for c in day_checks])
        day_presets.append(b_mf)
        day_presets.append(b_ms)
        day_presets.append(b_all)
        days_box.append(day_presets)
        box.append(days_box)

        rec_dd.connect("notify::selected", lambda dd, *_: days_box.set_visible(dd.get_selected() == 0))
        days_box.set_visible(rec_dd.get_selected() == 0)

        # Vigência (datas claramente separadas dos horários)
        box.append(Gtk.Label(label="Vigência do bloco (datas):", xalign=0.0))
        vig_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        eff_e = self._make_date_entry(
            date.fromisoformat(existing_block["effective_from"]) if is_edit else today
        )
        until_e = Gtk.Entry(placeholder_text="Sem término")
        until_e.set_width_chars(12)
        until_e.set_size_request(132, -1)
        if is_edit and existing_block.get("effective_until"):
            until_e.set_text(format_date_br(date.fromisoformat(existing_block["effective_until"])))
        vig_row.append(Gtk.Label(label="Data inicial:"))
        vig_row.append(eff_e)
        vig_row.append(Gtk.Label(label="Data final (opcional):"))
        vig_row.append(until_e)
        box.append(vig_row)

        vig_err = Gtk.Label(xalign=0.0)
        vig_err.add_css_class("muted")
        vig_err.set_visible(False)
        box.append(vig_err)

        paused_chk = Gtk.CheckButton(label="Bloco pausado na rotina")
        paused_chk.set_active(bool(existing_block.get("paused")) if is_edit else False)
        paused_chk.set_visible(is_edit)
        box.append(paused_chk)

        scope_dd = Gtk.DropDown.new_from_strings(
            ["Editar esta série a partir da data inicial", "Alterar somente a ocorrência desta data"]
        )
        scope_dd.set_visible(is_edit)
        box.append(scope_dd)

        err_lbl = Gtk.Label(xalign=0.0)
        err_lbl.set_wrap(True)
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda *_: dlg.close())
        save_btn = Gtk.Button(label="Salvar alterações" if is_edit else "Criar bloco")
        save_btn.add_css_class("primary-action")
        saving_flag = {"active": False}

        def clear_errors() -> None:
            for lbl in (time_err, vig_err, err_lbl):
                lbl.set_text("")
                lbl.set_visible(False)
            err_lbl.set_visible(True)

        def do_save(*_):
            if saving_flag["active"]:
                return
            clear_errors()
            saving_flag["active"] = True
            save_btn.set_sensitive(False)
            try:
                s_min = start_ctrl.get_minute()
                e_min = end_ctrl.get_minute()
                if s_min is None or e_min is None:
                    time_err.set_text("Horário inválido. Informe valores entre 00:00 e 24:00.")
                    time_err.set_visible(True)
                    return
                if e_min <= s_min:
                    time_err.set_text("O fim do foco deve ser posterior ao horário de início.")
                    time_err.set_visible(True)
                    return
                dur = e_min - s_min
                brk = int(brk_spin.get_value())
                if e_min + brk > 24 * 60:
                    time_err.set_text("Horário de término + pausa ultrapassa 24:00.")
                    time_err.set_visible(True)
                    return

                try:
                    eff = parse_date_br_or_iso(eff_e.get_text())
                    until_d = parse_date_br_or_iso(until_e.get_text()) if until_e.get_text().strip() else None
                except Exception as exc:
                    vig_err.set_text(f"Data inválida: {exc}")
                    vig_err.set_visible(True)
                    return

                rec_sel = rec_dd.get_selected()
                if rec_sel == 2:
                    single_d = eff
                    mask = 1 << eff.weekday()
                elif rec_sel == 1:
                    single_d = None
                    mask = MASK_EVERY_DAY
                else:
                    single_d = None
                    mask = 0
                    for idx, c in enumerate(day_checks):
                        if c.get_active():
                            mask |= (1 << idx)
                    if mask == 0:
                        vig_err.set_text("Selecione ao menos um dia da semana.")
                        vig_err.set_visible(True)
                        return

                aid = act_selector.get_selected_activity_id()
                det = act_selector.get_detail()
                counts_study = counts_study_chk.get_active()
                act_name = act_selector.get_selected_activity_name() or "Estudo"

                if not is_edit:
                    overlaps = self.container.routine.find_block_overlaps(mask, s_min, dur + brk, eff, until_d)
                    if overlaps and not err_lbl.get_text().startswith("Sobreposição"):
                        names = ", ".join(o["title"] for o in overlaps)
                        err_lbl.set_text(f"Sobreposição com: {names}. Clique novamente para manter ambos.")
                        return

                if is_edit:
                    self.container.routine.edit_block_series(
                        block_id=int(existing_block["id"]),
                        from_date=eff,
                        title=act_name,
                        area="study",
                        weekdays_mask=mask,
                        start_minute=s_min,
                        duration_minutes=dur,
                        activity_id=aid,
                        default_detail=det,
                        counts_as_study=counts_study,
                        focus_minutes=dur,
                        break_minutes=brk,
                        effective_until=until_d,
                        single_date=single_d,
                        paused=paused_chk.get_active(),
                        only_this_date=(scope_dd.get_selected() == 1),
                    )
                    msg = "Bloco atualizado."
                else:
                    self.container.routine.create_block(
                        title=act_name,
                        area="study",
                        weekdays_mask=mask,
                        start_minute=s_min,
                        duration_minutes=dur,
                        focus_minutes=dur,
                        break_minutes=brk,
                        activity_id=aid,
                        default_detail=det,
                        counts_as_study=counts_study,
                        effective_from=eff,
                        effective_until=until_d,
                        single_date=single_d,
                    )
                    msg = "Bloco criado na rotina."

                dlg.close()
                self.refresh()
                self.on_data_changed(msg, None)
            except Exception as exc:
                err_lbl.set_text(f"Não foi possível salvar: {exc}")
            finally:
                saving_flag["active"] = False
                if save_btn.get_root() is not None:
                    save_btn.set_sensitive(True)

        save_btn.connect("clicked", do_save)
        btns.append(cancel_btn)
        btns.append(save_btn)
        box.append(btns)
        outer_scroll.set_child(box)
        dlg.set_child(outer_scroll)
        if return_focus_to is not None:
            dlg.connect("close-request", lambda *_: (return_focus_to.grab_focus(), False)[1])
        dlg.present()

    def open_edit_block_dialog(self, block: dict, return_focus_to: Gtk.Widget | None = None) -> None:
        self.open_new_block_dialog(existing_block=block, return_focus_to=return_focus_to)

    def _open_rename_activity_dialog(self, act: dict) -> None:
        dlg = Gtk.Window(title=f"Editar atividade · {act['name']}", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(360, 165)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        name_e = Gtk.Entry()
        name_e.set_text(act["name"])
        box.append(Gtk.Label(label="Nome da atividade:", xalign=0.0))
        box.append(name_e)
        err_lbl = Gtk.Label(xalign=0.0)
        err_lbl.add_css_class("muted")
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        save_btn = Gtk.Button(label="Salvar")
        save_btn.add_css_class("primary-action")

        def do_save(*_):
            try:
                self.container.routine.rename_activity(int(act["id"]), name_e.get_text())
                dlg.close()
                self.refresh()
                self.on_data_changed("Atividade atualizada (histórico preservado).", None)
            except Exception as exc:
                err_lbl.set_text(str(exc))

        name_e.connect("activate", do_save)
        save_btn.connect("clicked", do_save)
        btns.append(cancel)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _confirm_delete_activity(self, act: dict) -> None:
        aid = int(act["id"])
        affected = self.container.routine.list_blocks_using_activity(aid)
        sess_cnt = self.container.routine.count_sessions_for_activity(aid)
        others = [a for a in self.container.routine.list_activities(include_archived=False) if int(a["id"]) != aid]

        dlg = Gtk.Window(title=f"Excluir atividade · {act['name']}", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(450, 240)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        parts = []
        if affected:
            parts.append(f"{len(affected)} bloco(s) da rotina usam esta atividade.")
        else:
            parts.append("Nenhum bloco ativo na rotina usa esta atividade.")
        if sess_cnt:
            parts.append(f"As {sess_cnt} sessão(ões) realizadas serão preservadas no histórico.")
        msg = Gtk.Label(label="\n".join(parts), xalign=0.0)
        msg.set_wrap(True)
        box.append(msg)

        rep_ids: list[int | None] = [None]
        rep_labels = ["Deixar escolha pendente nos próximos blocos"]
        for o in others:
            rep_ids.append(int(o["id"]))
            rep_labels.append(f"Substituir nos blocos por: {o['name']}")

        rep_dd = Gtk.DropDown.new_from_strings(rep_labels)
        if affected:
            box.append(Gtk.Label(label="Nos blocos afetados:", xalign=0.0))
            box.append(rep_dd)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        del_btn = Gtk.Button(label="Excluir atividade")
        del_btn.add_css_class("primary-action")

        def do_del(*_):
            rep_id = rep_ids[rep_dd.get_selected()] if affected else None
            self.container.routine.delete_activity(aid, replacement_activity_id=rep_id)
            dlg.close()
            self.refresh()
            self.on_data_changed(f"Atividade '{act['name']}' removida das seleções (histórico preservado).", None)

        del_btn.connect("clicked", do_del)
        btns.append(cancel)
        btns.append(del_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _open_new_activity_dialog(self) -> None:
        dlg = Gtk.Window(title="Nova atividade de estudo", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(360, 160)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        name_e = Gtk.Entry(placeholder_text="Nome (ex.: Aula 1, Matemática)")
        box.append(Gtk.Label(label="Nome da atividade:", xalign=0.0))
        box.append(name_e)
        err_lbl = Gtk.Label(xalign=0.0)
        err_lbl.add_css_class("muted")
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Adicionar")
        save_btn.add_css_class("primary-action")

        def do_save(*_):
            try:
                self.container.routine.create_activity(name_e.get_text(), allow_existing=False)
                dlg.close()
                self.refresh()
                self.on_data_changed("Atividade adicionada.", None)
            except Exception as exc:
                err_lbl.set_text(str(exc))

        name_e.connect("activate", do_save)
        save_btn.connect("clicked", do_save)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        btns.append(cancel)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()
