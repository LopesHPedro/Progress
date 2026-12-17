"""Janela principal do Progress com barra lateral, responsividade, atalhos e primeira abertura."""

from __future__ import annotations

from datetime import date
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from progress.constants import DEFAULT_SIDEBAR_WIDTH
from progress.services.container import AppContainer
from progress.ui.views.calendar_view import CalendarView
from progress.ui.views.dashboard_view import DashboardView
from progress.ui.views.evolution_view import EvolutionView
from progress.ui.views.preferences_view import PreferencesView
from progress.ui.views.routine_view import RoutineView
from progress.ui.views.today_view import TodayView
from progress.ui.widgets.day_detail import DayDetailDialog
from progress.ui.widgets.feedback import FeedbackBanner
from progress.ui.widgets.focus_timer import play_timer_alert_sound

NAV_PRIMARY = (
    ("dashboard", "Painel", "view-grid-symbolic"),
    ("today", "Hoje", "view-list-symbolic"),
    ("calendar", "Calendário", "x-office-calendar-symbolic"),
    ("evolution", "Evolução", "starred-symbolic"),
)

NAV_FOOTER = (
    ("routine", "Rotina", "preferences-system-time-symbolic"),
    ("preferences", "Preferências", "preferences-system-symbolic"),
)


class ProgressMainWindow(Gtk.ApplicationWindow):
    def __init__(
        self, app: Gtk.Application, container: AppContainer, refresh_checklist: Callable[[], None] | None = None
    ) -> None:
        super().__init__(application=app, title="Progress")
        header = Gtk.HeaderBar()
        header.add_css_class("workspace-titlebar")
        self.set_titlebar(header)
        self.container = container
        self.refresh_checklist = refresh_checklist
        self.add_css_class("progress-root")
        self.set_default_size(1280, 720)

        self.current_page = "dashboard"
        self._last_known_today: date = container.routine.today()
        self._nav_buttons: dict[str, Gtk.Button] = {}
        prefs = container.routine.get_preferences()
        self._sidebar_width = max(160, min(380, int(prefs.get("sidebar_width", DEFAULT_SIDEBAR_WIDTH))))
        self._saved_sidebar_collapsed = bool(prefs.get("sidebar_collapsed", False))
        self._sidebar_collapsed = self._saved_sidebar_collapsed
        self._applying_sidebar = False
        self._sidebar_save_source_id: int | None = None
        self._timer_source_id: int | None = None

        # Layout raiz com barra lateral redimensionável (Gtk.Paned)
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.paned.add_css_class("workspace-paned")
        self.paned.set_shrink_start_child(False)
        self.paned.set_shrink_end_child(False)
        self.paned.set_resize_start_child(False)
        self.paned.set_resize_end_child(True)

        # Barra lateral
        self.sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.sidebar.add_css_class("sidebar")
        self.sidebar.set_size_request(160, -1)

        brand_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        brand_row.add_css_class("sidebar-header")
        self.brand_lbl = Gtk.Label(label="Progress", xalign=0.0)
        self.brand_lbl.add_css_class("sidebar-brand")
        self.brand_lbl.set_hexpand(True)
        brand_row.append(self.brand_lbl)

        self.toggle_sidebar_btn = Gtk.Button(icon_name="view-list-symbolic")
        self.toggle_sidebar_btn.add_css_class("icon-button")
        self.toggle_sidebar_btn.add_css_class("flat")
        self.toggle_sidebar_btn.set_tooltip_text("Recolher ou expandir barra lateral (Ctrl+B)")
        self.toggle_sidebar_btn.update_property(
            [Gtk.AccessibleProperty.LABEL], ["Recolher ou expandir menu lateral"]
        )
        self.toggle_sidebar_btn.connect("clicked", lambda *_: self._toggle_sidebar_manual())
        brand_row.append(self.toggle_sidebar_btn)
        self.sidebar.append(brand_row)

        for key, label, icon_name in NAV_PRIMARY:
            btn = self._make_nav_button(key, label, icon_name)
            self._nav_buttons[key] = btn
            self.sidebar.append(btn)

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        self.sidebar.append(spacer)

        for key, label, icon_name in NAV_FOOTER:
            btn = self._make_nav_button(key, label, icon_name)
            self._nav_buttons[key] = btn
            self.sidebar.append(btn)

        self.paned.set_start_child(self.sidebar)

        # Área principal
        content_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        content_col.set_hexpand(True)
        content_col.set_vexpand(True)
        content_col.set_margin_top(14)
        content_col.set_margin_bottom(14)
        content_col.set_margin_start(20)
        content_col.set_margin_end(20)

        # Banner de primeira abertura (somente se onboarding_completed == False)
        self.onboarding_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.onboarding_bar.add_css_class("surface-card")
        ob_lbl = Gtk.Label(
            label="Primeira abertura: comece com perfil vazio ou adapte o modelo de rotina sugerido.",
            xalign=0.0,
        )
        ob_lbl.set_hexpand(True)
        ob_lbl.set_wrap(True)
        self.onboarding_bar.append(ob_lbl)

        ob_empty = Gtk.Button(label="Começar vazio")
        ob_empty.connect("clicked", lambda *_: self._finish_onboarding(use_template=False))
        self.onboarding_bar.append(ob_empty)

        ob_tpl = Gtk.Button(label="Adaptar modelo de rotina")
        ob_tpl.add_css_class("primary-action")
        ob_tpl.connect("clicked", lambda *_: self._finish_onboarding(use_template=True))
        self.onboarding_bar.append(ob_tpl)
        content_col.append(self.onboarding_bar)

        # Feedback discreto + desfazer
        self.feedback = FeedbackBanner()
        content_col.append(self.feedback)

        # Faixa opt-in para conversão de prazos futuros do antigo Kanban
        self.legacy_deadlines_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.legacy_deadlines_bar.add_css_class("feedback-bar")
        self.legacy_deadlines_bar.set_visible(False)
        self.legacy_deadlines_lbl = Gtk.Label(label="", xalign=0.0)
        self.legacy_deadlines_lbl.set_hexpand(True)
        self.legacy_deadlines_lbl.set_wrap(True)
        self.legacy_deadlines_bar.append(self.legacy_deadlines_lbl)
        rev_dl_btn = Gtk.Button(label="Revisar prazos")
        rev_dl_btn.add_css_class("primary-action")
        rev_dl_btn.connect("clicked", lambda *_: self._open_legacy_deadlines_dialog())
        self.legacy_deadlines_bar.append(rev_dl_btn)
        dis_dl_btn = Gtk.Button(label="Dispensar")
        dis_dl_btn.add_css_class("flat")
        dis_dl_btn.connect("clicked", lambda *_: self._dismiss_all_legacy_deadlines())
        self.legacy_deadlines_bar.append(dis_dl_btn)
        content_col.append(self.legacy_deadlines_bar)

        # Controle compacto do temporizador ativo em outras telas
        self.mini_timer_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.mini_timer_bar.add_css_class("mini-timer-bar")
        self.mini_timer_bar.set_visible(False)

        self.mini_timer_lbl = Gtk.Label(label="", xalign=0.0)
        self.mini_timer_lbl.set_hexpand(True)
        self.mini_timer_lbl.set_ellipsize(3)
        self.mini_timer_bar.append(self.mini_timer_lbl)

        self.mini_timer_clock = Gtk.Label(label="00:00", xalign=1.0)
        self.mini_timer_clock.add_css_class("mono-num")
        self.mini_timer_bar.append(self.mini_timer_clock)

        self.mini_timer_toggle_btn = Gtk.Button(label="Pausar")
        self.mini_timer_toggle_btn.connect("clicked", self._on_mini_timer_toggle)
        self.mini_timer_bar.append(self.mini_timer_toggle_btn)

        self.mini_timer_go_btn = Gtk.Button(label="Abrir Hoje")
        self.mini_timer_go_btn.add_css_class("flat")
        self.mini_timer_go_btn.connect("clicked", lambda *_: self.navigate_to("today"))
        self.mini_timer_bar.append(self.mini_timer_go_btn)
        content_col.append(self.mini_timer_bar)

        # Pilha de telas
        self.stack = Gtk.Stack()
        self.stack.set_vexpand(True)
        self.stack.set_hexpand(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)

        self.dashboard_view = DashboardView(
            container,
            on_go_today=lambda: self.navigate_to("today"),
            on_open_date=self.open_day_detail,
            on_go_routine=lambda: self.navigate_to("routine"),
            on_go_evolution=lambda: self.navigate_to("evolution"),
        )
        self.today_view = TodayView(
            container,
            on_data_changed=self._on_data_changed,
            on_timer_state_changed=self._ensure_timer_ticker,
        )
        self.calendar_view = CalendarView(
            container,
            on_data_changed=self._on_data_changed,
            on_open_day_detail=self.open_day_detail,
        )
        self.evolution_view = EvolutionView(
            container,
            on_data_changed=self._on_data_changed,
            on_open_date=self._open_date_in_today,
        )
        self.routine_view = RoutineView(
            container,
            on_data_changed=self._on_data_changed,
            on_open_today=lambda: self.navigate_to("today"),
        )
        self.preferences_view = PreferencesView(
            container,
            on_prefs_changed=lambda msg: self._on_data_changed(msg, None),
            on_restored=self._on_backup_restored,
        )

        self.views = {
            "dashboard": self.dashboard_view,
            "today": self.today_view,
            "calendar": self.calendar_view,
            "evolution": self.evolution_view,
            "routine": self.routine_view,
            "preferences": self.preferences_view,
        }
        for name, view in self.views.items():
            self.stack.add_named(view, name)

        content_col.append(self.stack)
        self.paned.set_end_child(content_col)
        self.paned.connect("notify::position", self._on_paned_position_changed)
        self.set_child(self.paned)

        # Aplicar estado inicial da barra lateral
        self._apply_sidebar_collapsed(self._saved_sidebar_collapsed)

        # Atalhos globais de teclado (Ctrl+F, Ctrl+N, Ctrl+S, Ctrl+B, Ctrl+Alt+Left/Right)
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_global_key)
        self.add_controller(key_ctrl)

        # Adaptação responsiva à largura (1366x768 vs 1024x600 / janela estreita)
        self.connect("notify::default-width", self._on_size_changed)
        self.connect("notify::is-active", self._on_window_focus_changed)
        self.connect("close-request", self._on_close_request)

        # Carga inicial
        self._update_onboarding_visibility()
        self._update_legacy_deadlines_visibility()
        self.navigate_to("dashboard")
        self._ensure_timer_ticker()
        self._render_mini_timer()

    def _make_nav_button(self, key: str, label: str, icon_name: str) -> Gtk.Button:
        btn = Gtk.Button()
        btn.add_css_class("sidebar-btn")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        icon = Gtk.Image.new_from_icon_name(icon_name)
        lbl = Gtk.Label(label=label, xalign=0.0)
        lbl.set_hexpand(True)
        box.append(icon)
        box.append(lbl)
        btn.set_child(box)
        btn.lbl_widget = lbl  # type: ignore[attr-defined]
        btn.set_tooltip_text(label)
        btn.update_property([Gtk.AccessibleProperty.LABEL], [label])
        btn.connect("clicked", lambda *_: self.navigate_to(key))
        return btn

    def _toggle_sidebar_manual(self) -> None:
        self._saved_sidebar_collapsed = not self._sidebar_collapsed
        self.container.routine.update_preferences({"sidebar_collapsed": self._saved_sidebar_collapsed})
        self._apply_sidebar_collapsed(self._saved_sidebar_collapsed)

    def _apply_sidebar_collapsed(self, collapsed: bool) -> None:
        self._applying_sidebar = True
        try:
            self._sidebar_collapsed = collapsed
            self.brand_lbl.set_visible(not collapsed)
            for btn in self._nav_buttons.values():
                btn.lbl_widget.set_visible(not collapsed)  # type: ignore[attr-defined]
            if collapsed:
                self.sidebar.set_size_request(58, -1)
                self.paned.set_position(58)
            else:
                self.sidebar.set_size_request(160, -1)
                self.paned.set_position(self._sidebar_width)
            self.today_view.set_header_clock_offset(58 if collapsed else self._sidebar_width)
        finally:
            self._applying_sidebar = False

    def _on_paned_position_changed(self, *_args) -> None:
        if self._applying_sidebar or self._sidebar_collapsed:
            return
        pos = self.paned.get_position()
        if 150 <= pos <= 380 and pos != self._sidebar_width:
            self._sidebar_width = pos
            self.today_view.set_header_clock_offset(self._sidebar_width)
            if self._sidebar_save_source_id is not None:
                GLib.source_remove(self._sidebar_save_source_id)
            self._sidebar_save_source_id = GLib.timeout_add(300, self._flush_sidebar_width)

    def _flush_sidebar_width(self) -> bool:
        self._sidebar_save_source_id = None
        self.container.routine.update_preferences({"sidebar_width": int(self._sidebar_width)})
        return False

    def _on_size_changed(self, *_args) -> None:
        w = self.get_width()
        if w > 0:
            compact = w < 980
            self._apply_sidebar_collapsed(True if compact else self._saved_sidebar_collapsed)
            self.dashboard_view.set_compact_layout(w < 920)
            self.today_view.set_compact_layout(w < 980)
            if hasattr(self.calendar_view, "set_compact_layout"):
                self.calendar_view.set_compact_layout(w < 900)
            if hasattr(self.evolution_view, "set_compact_layout"):
                self.evolution_view.set_compact_layout(w < 900)

    def check_day_rollover(self) -> None:
        """Atualiza o dia ativo na virada da meia-noite ou retorno de suspensão sem polling contínuo."""
        now_today = self.container.routine.today()
        if now_today != self._last_known_today:
            prev_today = self._last_known_today
            self._last_known_today = now_today
            # Só avança a data de Hoje se ela estava acompanhando o dia anterior
            if self.today_view.active_date == prev_today:
                self.today_view.active_date = now_today
            self.refresh_active_view()

    def _on_window_focus_changed(self, *_args) -> None:
        if self.is_active():
            self.check_day_rollover()
            self._process_timer_tick()
            self._ensure_timer_ticker()
            w = self.get_width()
            if w > 0:
                self.dashboard_view.set_compact_layout(w < 920)
                self.today_view.set_compact_layout(w < 980)
                self._apply_sidebar_collapsed(True if w < 980 else self._saved_sidebar_collapsed)

    def _on_close_request(self, *_args) -> bool:
        if self._timer_source_id is not None:
            GLib.source_remove(self._timer_source_id)
            self._timer_source_id = None
        if self._sidebar_save_source_id is not None:
            GLib.source_remove(self._sidebar_save_source_id)
            self._sidebar_save_source_id = None
        self.container.routine.update_preferences(
            {"sidebar_width": int(self._sidebar_width), "sidebar_collapsed": bool(self._saved_sidebar_collapsed)}
        )
        return False

    def _ensure_timer_ticker(self) -> None:
        snap = self.container.timer.get_snapshot()
        running = snap["state"].status == "running"
        if running and self._timer_source_id is None:
            self._timer_source_id = GLib.timeout_add(500, self._on_timer_timeout)
        elif not running and self._timer_source_id is not None:
            GLib.source_remove(self._timer_source_id)
            self._timer_source_id = None

    def _on_timer_timeout(self) -> bool:
        still_running = self._process_timer_tick()
        if not still_running:
            self._timer_source_id = None
            return False
        return True

    def _process_timer_tick(self) -> bool:
        transition = self.container.timer.check_phase_transition()
        if transition:
            prefs = self.container.routine.get_preferences()
            if prefs.get("timer_sound_enabled", True):
                cue = "rest" if transition["event"] == "focus_completed" else "focus"
                play_timer_alert_sound(cue)
            if transition["event"] == "focus_completed":
                mins = int(transition["recorded_minutes"])
                msg = f"Foco concluído: +{mins} min registrados."
                if transition.get("break_ready"):
                    msg += " Deseja iniciar a pausa?"
                elif transition.get("entered_break"):
                    msg += " Descanso iniciado."
                self.feedback.show_message(msg, timeout_ms=8000)
            else:
                self.feedback.show_message("Descanso concluído. Pronto para o próximo bloco.", timeout_ms=8000)
            self.refresh_active_view()
            if self.current_page != "today":
                self.today_view.refresh()
        else:
            self.today_view.timer_widget.render()
        self._render_mini_timer()

        snap = self.container.timer.get_snapshot()
        return snap["state"].status == "running"

    def _render_mini_timer(self) -> None:
        snap = self.container.timer.get_snapshot()
        st = snap["state"]
        active = st.phase in ("focus", "break") and (st.status == "running" or st.accumulated_seconds > 0 or snap.get("break_ready"))
        show = bool(active and self.current_page != "today")
        self.mini_timer_bar.set_visible(show)
        if not show:
            return
        self.mini_timer_clock.set_text(snap["clock_text"])
        self.mini_timer_clock.set_css_classes(["mono-num"] + (["running"] if st.status == "running" else []))
        phase_lbl = "Descanso" if st.phase == "break" else ("Cronômetro" if st.mode == "stopwatch" else "Foco")
        desc = snap.get("context_label") or st.subject or snap.get("block_title") or "Estudo livre"
        status_txt = "Pronto para pausa" if snap.get("break_ready") else ("Em pausa" if st.status == "paused" else "Ativo")
        date_hint = f" ({st.local_date})" if st.local_date and st.local_date != self.container.routine.today().isoformat() else ""
        self.mini_timer_lbl.set_text(f"{phase_lbl} · {desc}{date_hint} · {status_txt}")
        if snap.get("break_ready"):
            self.mini_timer_toggle_btn.set_label("Iniciar pausa")
        elif st.status == "running":
            self.mini_timer_toggle_btn.set_label("Pausar")
        else:
            self.mini_timer_toggle_btn.set_label("Retomar")

    def _on_mini_timer_toggle(self, *_args) -> None:
        snap = self.container.timer.get_snapshot()
        st = snap["state"]
        if snap.get("break_ready"):
            self.container.timer.start_break()
        elif st.status == "running":
            self.container.timer.pause()
        else:
            self.container.timer.resume()
        self._ensure_timer_ticker()
        self._render_mini_timer()
        self.today_view.timer_widget.render()

    def _update_onboarding_visibility(self) -> None:
        prefs = self.container.routine.get_preferences()
        blocks = self.container.routine.list_blocks(include_paused=True)
        done = bool(prefs.get("onboarding_completed", False)) or bool(blocks)
        self.onboarding_bar.set_visible(not done)

    def _finish_onboarding(self, use_template: bool) -> None:
        if use_template:
            self.container.routine.apply_suggested_routine_template()
            self.feedback.show_message("Modelo de rotina aplicado. Você pode ajustar blocos e metas em Rotina.")
        else:
            self.container.routine.mark_onboarding_empty()
            self.feedback.show_message("Perfil iniciado vazio. Adicione suas metas em Rotina quando quiser.")
        self._update_onboarding_visibility()
        self.refresh_active_view()

    def set_focus_mode(self, active: bool) -> None:
        self.sidebar.set_visible(not active)
        self._render_mini_timer()

    def navigate_to(self, page: str) -> None:
        if page not in self.views:
            page = "today"
        self.current_page = page
        for key, btn in self._nav_buttons.items():
            if key == page:
                btn.add_css_class("active")
                btn.update_property([Gtk.AccessibleProperty.DESCRIPTION], ["Página atual"])
            else:
                btn.remove_css_class("active")
                btn.reset_property(Gtk.AccessibleProperty.DESCRIPTION)
        self.stack.set_visible_child_name(page)
        self.refresh_active_view()
        self._render_mini_timer()

    def refresh_active_view(self) -> None:
        view = self.views.get(self.current_page)
        if view and hasattr(view, "refresh"):
            view.refresh()

    def _on_data_changed(self, message: str, undo_cb: Callable[[], None] | None) -> None:
        if undo_cb is not None:
            def wrapped_undo() -> None:
                undo_cb()
                self.refresh_active_view()
                self.feedback.show_message("Ação desfeita.")
                if self.refresh_checklist:
                    self.refresh_checklist()

            self.feedback.show_message(message, undo_cb=wrapped_undo)
        else:
            self.feedback.show_message(message)

        if self.current_page == "dashboard":
            self.dashboard_view.refresh()
        if self.refresh_checklist:
            self.refresh_checklist()

    def _on_backup_restored(self) -> None:
        self._update_onboarding_visibility()
        self._update_legacy_deadlines_visibility()
        self.navigate_to("dashboard")
        self.feedback.show_message("Backup restaurado e validado com sucesso.")

    def _update_legacy_deadlines_visibility(self) -> None:
        pending = self.container.calendar.list_pending_legacy_deadlines(self.container.routine.today())
        if pending:
            self.legacy_deadlines_lbl.set_text(
                f"Há {len(pending)} prazo(s) futuro(s) de cartões antigos. Deseja convertê-los em compromissos do Calendário?"
            )
            self.legacy_deadlines_bar.set_visible(True)
        else:
            self.legacy_deadlines_bar.set_visible(False)

    def _dismiss_all_legacy_deadlines(self) -> None:
        pending = self.container.calendar.list_pending_legacy_deadlines(self.container.routine.today())
        if pending:
            self.container.calendar.dismiss_legacy_deadlines([int(t["id"]) for t in pending])
        self._update_legacy_deadlines_visibility()

    def _open_legacy_deadlines_dialog(self) -> None:
        pending = self.container.calendar.list_pending_legacy_deadlines(self.container.routine.today())
        if not pending:
            self._update_legacy_deadlines_visibility()
            return
        dlg = Gtk.Window(title="Prazos futuros do acervo antigo", transient_for=self, modal=True)
        dlg.set_default_size(460, 320)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        box.append(Gtk.Label(label="Escolha quais prazos futuros deseja incluir no Calendário:", xalign=0.0))

        checks: list[tuple[int, Gtk.CheckButton]] = []
        for t in pending:
            p_txt = f" ({t['project_name']})" if t.get("project_name") else ""
            chk = Gtk.CheckButton(label=f"{t['due_date']} · {t['title']}{p_txt}")
            chk.set_active(True)
            checks.append((int(t["id"]), chk))
            box.append(chk)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel = Gtk.Button(label="Depois")
        cancel.connect("clicked", lambda *_: dlg.close())
        convert_btn = Gtk.Button(label="Converter selecionados")
        convert_btn.add_css_class("primary-action")

        def do_convert(*_):
            chosen = [tid for tid, c in checks if c.get_active()]
            skipped = [tid for tid, c in checks if not c.get_active()]
            created = self.container.calendar.convert_legacy_deadlines_to_events(chosen)
            if skipped:
                self.container.calendar.dismiss_legacy_deadlines(skipped)
            dlg.close()
            self._update_legacy_deadlines_visibility()
            self.refresh_active_view()
            self.feedback.show_message(f"{len(created)} compromisso(s) criado(s) no Calendário.")

        convert_btn.connect("clicked", do_convert)
        btns.append(cancel)
        btns.append(convert_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _open_date_in_today(self, target_date: date) -> None:
        self.today_view.active_date = target_date
        self.navigate_to("today")

    def open_day_detail(self, target_date: date) -> None:
        dlg = DayDetailDialog(
            parent=self,
            container=self.container,
            target_date=target_date,
            on_changed=self.refresh_active_view,
        )
        dlg.present()

    def _on_global_key(self, _ctrl, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if not ctrl:
            return False
        if keyval in (Gdk.KEY_n, Gdk.KEY_N):
            if self.current_page == "calendar":
                self.calendar_view.open_new_event_dialog()
                return True
            if self.current_page == "routine":
                self.routine_view.open_new_block_dialog()
                return True
        elif keyval in (Gdk.KEY_b, Gdk.KEY_B):
            self._toggle_sidebar_manual()
            return True
        elif bool(state & Gdk.ModifierType.ALT_MASK) and keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            if not self._sidebar_collapsed:
                step = -16 if keyval == Gdk.KEY_Left else 16
                self._sidebar_width = max(160, min(380, self._sidebar_width + step))
                self.paned.set_position(self._sidebar_width)
                self.today_view.set_header_clock_offset(self._sidebar_width)
                self.container.routine.update_preferences({"sidebar_width": int(self._sidebar_width)})
                return True
        return False
