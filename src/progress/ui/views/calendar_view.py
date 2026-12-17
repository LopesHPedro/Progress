"""Tela Calendário: grade mensal homogênea, agenda ajustável/empilhável, eventos prioritários e filtro Tudo/Compromissos."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from progress.constants import DEFAULT_AGENDA_WIDTH, MASK_EVERY_DAY, WEEKDAY_NAMES_SHORT
from progress.domain.dates import format_clock_minute, format_date_br, parse_date_br_or_iso
from progress.services.container import AppContainer

MONTH_NAMES_PT = (
    "",
    "Janeiro",
    "Fevereiro",
    "Março",
    "Abril",
    "Maio",
    "Junho",
    "Julho",
    "Agosto",
    "Setembro",
    "Outubro",
    "Novembro",
    "Dezembro",
)


class CalendarView(Gtk.Box):
    def __init__(
        self,
        container: AppContainer,
        on_data_changed: Callable[[str, Callable[[], None] | None], None],
        on_open_day_detail: Callable[[date], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.container = container
        self.on_data_changed = on_data_changed
        self.on_open_day_detail = on_open_day_detail

        today = container.routine.today()
        self.cur_year = today.year
        self.cur_month = today.month
        self.selected_date = today
        self.agenda_filter = "all"  # "all" ou "commitments"
        self._compact_layout = False
        prefs = container.routine.get_preferences()
        self._agenda_width = max(220, min(520, int(prefs.get("calendar_agenda_width", DEFAULT_AGENDA_WIDTH))))
        self._save_width_source: int | None = None
        self._applying_paned = False

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.title_lbl = Gtk.Label(label="Calendário", xalign=0.0)
        self.title_lbl.add_css_class("page-title")
        self.title_lbl.set_hexpand(True)
        hdr.append(self.title_lbl)

        prev_btn = Gtk.Button(label="← Mês")
        prev_btn.connect("clicked", lambda *_: self._shift_month(-1))
        hdr.append(prev_btn)

        today_btn = Gtk.Button(label="Hoje")
        today_btn.connect("clicked", lambda *_: self._go_today())
        hdr.append(today_btn)

        next_btn = Gtk.Button(label="Mês →")
        next_btn.connect("clicked", lambda *_: self._shift_month(1))
        hdr.append(next_btn)

        new_ev_btn = Gtk.Button(label="Novo evento")
        new_ev_btn.add_css_class("primary-action")
        new_ev_btn.connect("clicked", lambda *_: self.open_new_event_dialog())
        hdr.append(new_ev_btn)
        self.append(hdr)

        self.warnings_lbl = Gtk.Label(xalign=0.0)
        self.warnings_lbl.add_css_class("muted")
        self.warnings_lbl.set_wrap(True)
        self.warnings_lbl.set_visible(False)
        self.append(self.warnings_lbl)

        # Conteúdo dividido por Gtk.Paned (memoriza largura da agenda separadamente da barra lateral)
        self.split_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.split_paned.set_vexpand(True)
        self.split_paned.set_hexpand(True)
        self.split_paned.set_resize_start_child(True)
        self.split_paned.set_resize_end_child(False)
        self.split_paned.set_shrink_start_child(False)
        self.split_paned.set_shrink_end_child(False)

        month_scroll = Gtk.ScrolledWindow()
        month_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        month_scroll.set_hexpand(True)
        month_scroll.set_vexpand(True)

        self.month_grid = Gtk.Grid()
        self.month_grid.set_row_spacing(4)
        self.month_grid.set_column_spacing(4)
        self.month_grid.set_column_homogeneous(True)
        self.month_grid.set_hexpand(True)
        self.month_grid.set_vexpand(True)
        month_scroll.set_child(self.month_grid)
        self.split_paned.set_start_child(month_scroll)

        self.agenda_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.agenda_card.add_css_class("surface-card")
        self.agenda_card.set_size_request(240, -1)

        ag_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.agenda_title = Gtk.Label(label="Agenda do dia", xalign=0.0)
        self.agenda_title.add_css_class("section-title")
        self.agenda_title.set_hexpand(True)
        ag_hdr.append(self.agenda_title)

        filter_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.filter_all_btn = Gtk.ToggleButton(label="Tudo")
        self.filter_all_btn.set_active(True)
        self.filter_comm_btn = Gtk.ToggleButton(label="Compromissos")
        self.filter_comm_btn.set_group(self.filter_all_btn)
        self.filter_all_btn.connect("toggled", self._on_filter_changed)
        filter_box.append(self.filter_all_btn)
        filter_box.append(self.filter_comm_btn)
        ag_hdr.append(filter_box)
        self.agenda_card.append(ag_hdr)

        open_real_btn = Gtk.Button(label="Consultar realizado da data")
        open_real_btn.connect("clicked", lambda *_: self.on_open_day_detail(self.selected_date))
        self.agenda_card.append(open_real_btn)

        ag_scroll = Gtk.ScrolledWindow()
        ag_scroll.set_vexpand(True)
        ag_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.agenda_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        ag_scroll.set_child(self.agenda_box)
        self.agenda_card.append(ag_scroll)

        self.split_paned.set_end_child(self.agenda_card)
        self.split_paned.connect("notify::position", self._on_paned_position_changed)
        self.split_paned.connect("notify::width", self._sync_paned_position)
        self.append(self.split_paned)

    def set_compact_layout(self, compact: bool) -> None:
        if compact != self._compact_layout:
            self._compact_layout = compact
            self._applying_paned = True
            try:
                self.split_paned.set_orientation(
                    Gtk.Orientation.VERTICAL if compact else Gtk.Orientation.HORIZONTAL
                )
                if not compact:
                    self._sync_paned_position()
            finally:
                self._applying_paned = False

    def _sync_paned_position(self, *_args) -> None:
        if self._compact_layout:
            return
        total_w = self.split_paned.get_width()
        if total_w > 400:
            self._applying_paned = True
            try:
                self.split_paned.set_position(max(320, total_w - self._agenda_width))
            finally:
                self._applying_paned = False

    def _on_paned_position_changed(self, *_args) -> None:
        if self._applying_paned or self._compact_layout:
            return
        total_w = self.split_paned.get_width()
        pos = self.split_paned.get_position()
        if total_w > 400 and pos > 200:
            new_ag_w = max(220, min(520, total_w - pos))
            if new_ag_w != self._agenda_width:
                self._agenda_width = new_ag_w
                if self._save_width_source is not None:
                    GLib.source_remove(self._save_width_source)
                self._save_width_source = GLib.timeout_add(300, self._flush_agenda_width)

    def _flush_agenda_width(self) -> bool:
        self._save_width_source = None
        self.container.routine.update_preferences({"calendar_agenda_width": int(self._agenda_width)})
        return False

    def _on_filter_changed(self, *_args) -> None:
        self.agenda_filter = "all" if self.filter_all_btn.get_active() else "commitments"
        self.refresh()

    def _shift_month(self, delta: int) -> None:
        m = self.cur_month + delta
        y = self.cur_year
        if m < 1:
            m = 12
            y -= 1
        elif m > 12:
            m = 1
            y += 1
        self.cur_year, self.cur_month = y, m
        self.refresh()

    def _go_today(self) -> None:
        today = self.container.routine.today()
        self.cur_year, self.cur_month = today.year, today.month
        self.selected_date = today
        self.refresh()

    def refresh(self) -> None:
        today = self.container.routine.today()
        self.title_lbl.set_text(f"Calendário · {MONTH_NAMES_PT[self.cur_month]} {self.cur_year}")
        mv = self.container.calendar.get_month_view(self.cur_year, self.cur_month)

        if mv["warnings"]:
            self.warnings_lbl.set_text(" · ".join(mv["warnings"]))
            self.warnings_lbl.set_visible(True)
        else:
            self.warnings_lbl.set_visible(False)

        while True:
            ch = self.month_grid.get_first_child()
            if ch is None:
                break
            self.month_grid.remove(ch)

        for col_idx, day_name in enumerate(WEEKDAY_NAMES_SHORT):
            h_lbl = Gtk.Label(label=day_name)
            h_lbl.add_css_class("muted")
            self.month_grid.attach(h_lbl, col_idx, 0, 1, 1)

        items_by_date = mv["items_by_date"]
        for row_idx, week in enumerate(mv["weeks"], start=1):
            for col_idx, d in enumerate(week):
                btn = Gtk.Button()
                btn.add_css_class("calendar-cell")
                btn.set_vexpand(True)
                if d == today:
                    btn.add_css_class("today")
                if d == self.selected_date:
                    btn.add_css_class("selected")

                cell_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                top_r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                num_lbl = Gtk.Label(label=str(d.day), xalign=0.0)
                if d.month != self.cur_month:
                    num_lbl.add_css_class("muted")
                top_r.append(num_lbl)
                if d == today:
                    today_tag = Gtk.Label(label="Hoje", xalign=1.0)
                    today_tag.add_css_class("muted")
                    today_tag.set_hexpand(True)
                    top_r.append(today_tag)
                cell_box.append(top_r)

                day_items = items_by_date.get(d, [])
                if day_items:
                    # Priorizar eventos marcados como Prioritário, depois eventos antes de blocos
                    prio_evs = [it for it in day_items if it.get("priority")]
                    comm_evs = [it for it in day_items if it["kind"] == "event" and not it.get("priority")]
                    shown_titles = 0
                    for pe in prio_evs[:2]:
                        p_lbl = Gtk.Label(label=f"★ {pe['title']}", xalign=0.0)
                        p_lbl.set_ellipsize(3)
                        p_lbl.update_property([Gtk.AccessibleProperty.LABEL], [f"Prioritário: {pe['title']}"])
                        cell_box.append(p_lbl)
                        shown_titles += 1
                    if shown_titles == 0 and comm_evs:
                        c_lbl = Gtk.Label(label=comm_evs[0]["title"], xalign=0.0)
                        c_lbl.set_ellipsize(3)
                        cell_box.append(c_lbl)
                        shown_titles += 1

                    remaining_cnt = len(day_items) - shown_titles
                    if remaining_cnt > 0:
                        rem_txt = f"+{remaining_cnt}" if shown_titles > 0 else f"{remaining_cnt} item(ns)"
                        cnt_lbl = Gtk.Label(label=rem_txt, xalign=0.0)
                        cnt_lbl.add_css_class("muted")
                        cnt_lbl.set_ellipsize(3)
                        cell_box.append(cnt_lbl)

                btn.set_child(cell_box)
                btn.connect("clicked", lambda _b, target=d: self._select_date(target))
                self.month_grid.attach(btn, col_idx, row_idx, 1, 1)

        self._render_selected_agenda(items_by_date.get(self.selected_date, []))
        self._sync_paned_position()

    def _select_date(self, d: date) -> None:
        self.selected_date = d
        self.refresh()

    def _render_selected_agenda(self, items: list[dict]) -> None:
        self.agenda_title.set_text(f"Agenda · {format_date_br(self.selected_date)}")
        while True:
            ch = self.agenda_box.get_first_child()
            if ch is None:
                break
            self.agenda_box.remove(ch)

        if self.agenda_filter == "commitments":
            filtered = [it for it in items if it["kind"] == "event"]
        else:
            filtered = list(items)

        filtered.sort(
            key=lambda it: (
                it.get("start_minute") if it.get("start_minute") is not None else 9999,
                0 if it.get("priority") else 1,
                it.get("title") or "",
            )
        )

        if not filtered:
            msg = "Sem compromissos neste dia." if self.agenda_filter == "commitments" else "Sem eventos ou blocos neste dia."
            self.agenda_box.append(Gtk.Label(label=msg, xalign=0.0))
            return

        for it in filtered:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            row.add_css_class("item-card")
            t_txt = format_clock_minute(it.get("start_minute")) if not it.get("all_day") else "Dia inteiro"

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            if it["kind"] == "event":
                chk = Gtk.CheckButton()
                chk.set_active(bool(it.get("completed")))
                chk.update_property([Gtk.AccessibleProperty.LABEL], [f"Concluir {it['title']}"])
                chk.connect(
                    "toggled",
                    lambda w, eid=int(it["source_id"]): self._toggle_event(eid, w.get_active()),
                )
                top.append(chk)

            star = "★ " if it.get("priority") else ""
            title_lbl = Gtk.Label(label=f"{t_txt} · {star}{it['title']}", xalign=0.0)
            title_lbl.set_hexpand(True)
            title_lbl.set_wrap(True)
            if it.get("priority"):
                title_lbl.update_property([Gtk.AccessibleProperty.LABEL], [f"Prioritário: {it['title']}"])
            top.append(title_lbl)
            row.append(top)

            if it.get("location"):
                loc = Gtk.Label(label=f"Local: {it['location']}", xalign=0.0)
                loc.add_css_class("muted")
                row.append(loc)

            if it["kind"] == "event":
                act_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                edit_btn = Gtk.Button(label="Editar")
                edit_btn.add_css_class("flat")
                edit_btn.connect("clicked", lambda _b, item=it: self._open_edit_event_dialog(item))
                act_row.append(edit_btn)

                res_btn = Gtk.Button(label="Reagendar")
                res_btn.add_css_class("flat")
                res_btn.connect("clicked", lambda _b, item=it: self._open_reschedule_event_dialog(item))
                act_row.append(res_btn)

                del_btn = Gtk.Button(label="Excluir")
                del_btn.add_css_class("flat")
                del_btn.connect("clicked", lambda _b, eid=int(it["source_id"]): self._delete_event(eid))
                act_row.append(del_btn)
                row.append(act_row)
            self.agenda_box.append(row)

    def _toggle_event(self, event_id: int, completed: bool) -> None:
        self.container.calendar.toggle_event_completed(event_id, completed)
        self.refresh()
        self.on_data_changed("Compromisso atualizado.", None)

    def _delete_event(self, event_id: int) -> None:
        self.container.calendar.delete_event(event_id)
        self.refresh()
        self.on_data_changed("Evento removido.", None)

    def _parent_win(self) -> Gtk.Window | None:
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def _open_reschedule_event_dialog(self, item: dict) -> None:
        dlg = Gtk.Window(title="Reagendar compromisso", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(340, 170)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        d_entry = Gtk.Entry()
        d_entry.set_text(format_date_br(self.selected_date + timedelta(days=1)))
        box.append(Gtk.Label(label="Nova data (dd/mm/aaaa):", xalign=0.0))
        box.append(d_entry)
        err_lbl = Gtk.Label(xalign=0.0)
        box.append(err_lbl)
        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: dlg.close())
        save = Gtk.Button(label="Reagendar")
        save.add_css_class("primary-action")

        def do_move(*_):
            try:
                nd = parse_date_br_or_iso(d_entry.get_text())
                self.container.calendar.reschedule_event_occurrence(
                    int(item["source_id"]), date.fromisoformat(item["original_date"]), nd
                )
                dlg.close()
                self.selected_date = nd
                self.refresh()
                self.on_data_changed(f"Evento reagendado para {format_date_br(nd)}.", None)
            except Exception as exc:
                err_lbl.set_text(str(exc))

        save.connect("clicked", do_move)
        btns.append(cancel)
        btns.append(save)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _open_edit_event_dialog(self, item: dict) -> None:
        self.open_new_event_dialog(existing_item=item)

    def open_new_event_dialog(self, existing_item: dict | None = None) -> None:
        is_edit = existing_item is not None
        dlg = Gtk.Window(
            title="Editar evento" if is_edit else "Novo evento",
            transient_for=self._parent_win(),
            modal=True,
        )
        dlg.set_default_size(440, 440)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        title_e = Gtk.Entry(placeholder_text="Título do evento")
        if is_edit:
            title_e.set_text(existing_item.get("title") or "")
        box.append(title_e)

        prio_chk = Gtk.CheckButton(label="★ Prioritário (prova, reunião ou entrega)")
        if is_edit:
            prio_chk.set_active(bool(existing_item.get("priority")))
        box.append(prio_chk)

        date_e = Gtk.Entry()
        date_e.set_text(
            format_date_br(date.fromisoformat(existing_item["original_date"]))
            if is_edit
            else format_date_br(self.selected_date)
        )
        date_e.set_sensitive(not is_edit)
        box.append(Gtk.Label(label="Data inicial (dd/mm/aaaa):", xalign=0.0))
        box.append(date_e)

        all_day_chk = Gtk.CheckButton(label="Dia inteiro")
        if is_edit:
            all_day_chk.set_active(bool(existing_item.get("all_day")))
        box.append(all_day_chk)

        time_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        start_t = Gtk.Entry()
        start_t.set_text(
            format_clock_minute(existing_item.get("start_minute"))
            if is_edit and existing_item.get("start_minute") is not None
            else "14:00"
        )
        end_t = Gtk.Entry()
        end_t.set_text(
            format_clock_minute(existing_item.get("end_minute"))
            if is_edit and existing_item.get("end_minute") is not None
            else "15:00"
        )
        time_row.append(Gtk.Label(label="Início:"))
        time_row.append(start_t)
        time_row.append(Gtk.Label(label="Fim:"))
        time_row.append(end_t)
        box.append(time_row)

        rec_dd = Gtk.DropDown.new_from_strings(["Sem repetição", "Diária", "Semanal", "Mensal"])
        rec_keys = ["none", "daily", "weekly", "monthly"]
        rec_dd.set_sensitive(not is_edit)
        box.append(Gtk.Label(label="Repetição:", xalign=0.0))
        box.append(rec_dd)

        preview_lbl = Gtk.Label(xalign=0.0)
        preview_lbl.add_css_class("muted")
        preview_lbl.set_wrap(True)
        box.append(preview_lbl)

        def update_preview(*_):
            if rec_keys[rec_dd.get_selected()] == "monthly":
                try:
                    sd = parse_date_br_or_iso(date_e.get_text())
                    notes = self.container.calendar.preview_monthly_notes(sd, sd.day, 4)
                    preview_lbl.set_text("Prévia mensal: " + " | ".join(notes))
                except Exception:
                    preview_lbl.set_text("")
            else:
                preview_lbl.set_text("")

        rec_dd.connect("notify::selected", update_preview)
        date_e.connect("changed", update_preview)

        loc_e = Gtk.Entry(placeholder_text="Local (opcional)")
        if is_edit:
            loc_e.set_text(existing_item.get("location") or "")
        box.append(loc_e)
        desc_e = Gtk.Entry(placeholder_text="Descrição (opcional)")
        box.append(desc_e)

        err_lbl = Gtk.Label(xalign=0.0)
        err_lbl.set_wrap(True)
        box.append(err_lbl)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Salvar evento")
        save_btn.add_css_class("primary-action")

        def do_save(*_):
            try:
                sd = parse_date_br_or_iso(date_e.get_text())
                all_day = all_day_chk.get_active()
                s_min = e_min = None
                if not all_day:
                    sh, sm = (int(x) for x in start_t.get_text().strip().split(":"))
                    eh, em = (int(x) for x in end_t.get_text().strip().split(":"))
                    s_min = sh * 60 + sm
                    e_min = eh * 60 + em
                    if not is_edit:
                        conflicts = self.container.calendar.find_time_conflicts(sd, s_min, e_min)
                        if conflicts and not err_lbl.get_text().startswith("Conflito"):
                            err_lbl.set_text(
                                f"Conflito com: {', '.join(conflicts)}. Clique novamente em Salvar para confirmar mesmo assim."
                            )
                            return

                if is_edit:
                    self.container.calendar.update_event(
                        int(existing_item["source_id"]),
                        {
                            "title": title_e.get_text().strip(),
                            "all_day": int(all_day),
                            "start_minute": s_min,
                            "end_minute": e_min,
                            "location": loc_e.get_text().strip(),
                            "priority": int(prio_chk.get_active()),
                        },
                    )
                else:
                    rule = rec_keys[rec_dd.get_selected()]
                    mask = (1 << sd.weekday()) if rule == "weekly" else (MASK_EVERY_DAY if rule == "daily" else 0)
                    self.container.calendar.create_event(
                        title=title_e.get_text(),
                        start_date=sd,
                        all_day=all_day,
                        start_minute=s_min,
                        end_minute=e_min,
                        location=loc_e.get_text(),
                        description=desc_e.get_text(),
                        recurrence_rule=rule,
                        weekdays_mask=mask,
                        month_day=sd.day if rule == "monthly" else None,
                        priority=prio_chk.get_active(),
                    )
                    self.selected_date = sd
                dlg.close()
                self.refresh()
                self.on_data_changed("Evento salvo no calendário.", None)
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
