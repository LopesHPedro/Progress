"""Componente visual do temporizador regressivo e cronômetro de foco."""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import date
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from progress.domain.dates import format_date_br
from progress.domain.timer import format_timer_clock
from progress.services.container import AppContainer
from progress.services.timer_service import ActiveSessionExistsError
from progress.ui.widgets.activity_selector import ActivitySelectorWidget

_SOUND_CUES = {
    "focus": "time_to_focus",
    "rest": "time_to_rest",
}
_SOUND_EXTENSIONS = (".wav", ".oga", ".ogg")
_BUNDLED_SOUNDS_DIR = Path(__file__).resolve().parents[2] / "assets" / "sounds"
_SOUND_CANDIDATES = (
    Path("/usr/share/sounds/freedesktop/stereo/complete.oga"),
    Path("/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"),
    Path("/usr/share/sounds/freedesktop/stereo/bell.oga"),
)


def resolve_timer_sound_path(cue: str = "default", config_dir: Path | None = None) -> Path | None:
    """Resolve arquivo de áudio para o aviso ('focus', 'rest' ou fallback)."""
    stem = _SOUND_CUES.get(cue)
    if stem:
        user_base = config_dir if config_dir is not None else (
            Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "progress"
        )
        for directory in (user_base / "sounds", _BUNDLED_SOUNDS_DIR):
            for ext in _SOUND_EXTENSIONS:
                candidate = directory / f"{stem}{ext}"
                if candidate.is_file():
                    return candidate
    return next((p for p in _SOUND_CANDIDATES if p.exists()), None)


def play_timer_alert_sound(cue: str = "default") -> None:
    """Emite alerta sonoro não-bloqueante para 'focus', 'rest' ou fallback do sistema."""
    player = next((found for cmd in ("paplay", "pw-play", "aplay") if (found := shutil.which(cmd))), None)
    sound_file = resolve_timer_sound_path(cue)
    if player and sound_file is not None:
        try:
            subprocess.Popen(
                [player, str(sound_file)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    display = Gdk.Display.get_default()
    if display is not None:
        display.beep()


class FocusTimerWidget(Gtk.Box):
    """Apresentação minimalista do temporizador/cronômetro desacoplada de TimerService."""

    def __init__(
        self,
        container: AppContainer,
        on_session_recorded: Callable[[str], None],
        on_notify: Callable[[str], None],
        on_state_changed: Callable[[], None],
        get_default_context: Callable[[], dict],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("timer-card")
        self.container = container
        self.on_session_recorded = on_session_recorded
        self.on_notify = on_notify
        self.on_state_changed = on_state_changed
        self.get_default_context = get_default_context
        self._syncing_controls = False
        self.viewing_date_iso: str | None = None

        # Linha superior: seletor de modo + fase + botão de ajustes
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.countdown_btn = Gtk.ToggleButton(label="Temporizador")
        self.stopwatch_btn = Gtk.ToggleButton(label="Cronômetro")
        self.stopwatch_btn.set_group(self.countdown_btn)
        self.countdown_btn.set_active(True)
        self.countdown_btn.connect("toggled", self._on_mode_toggled)
        mode_box.append(self.countdown_btn)
        mode_box.append(self.stopwatch_btn)
        top.append(mode_box)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        top.append(spacer)

        self.phase_lbl = Gtk.Label(label="Pronto", xalign=1.0)
        self.phase_lbl.add_css_class("badge-pill")
        top.append(self.phase_lbl)

        self.settings_btn = Gtk.MenuButton(label="⚙")
        self.settings_btn.set_tooltip_text("Configurar durações e alertas")
        self.settings_btn.set_popover(self._build_settings_popover())
        top.append(self.settings_btn)
        self.append(top)

        # Linha central: tempo em destaque + contexto + controles principais
        mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)

        time_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.clock_lbl = Gtk.Label(label="50:00", xalign=0.0)
        self.clock_lbl.add_css_class("timer-display")
        time_col.append(self.clock_lbl)

        self.context_lbl = Gtk.Label(label="Escolha um bloco ou clique em Iniciar", xalign=0.0)
        self.context_lbl.add_css_class("muted")
        self.context_lbl.set_ellipsize(3)
        time_col.append(self.context_lbl)
        time_col.set_hexpand(True)
        mid.append(time_col)

        ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        ctrl_box.set_valign(Gtk.Align.CENTER)

        self.primary_btn = Gtk.Button(label="Iniciar")
        self.primary_btn.add_css_class("primary-action")
        self.primary_btn.connect("clicked", self._on_primary_clicked)
        ctrl_box.append(self.primary_btn)

        self.finish_btn = Gtk.Button(label="Finalizar")
        self.finish_btn.connect("clicked", self._on_finish_clicked)
        ctrl_box.append(self.finish_btn)

        self.skip_break_btn = Gtk.Button(label="Pular pausa")
        self.skip_break_btn.connect("clicked", self._on_skip_break_clicked)
        ctrl_box.append(self.skip_break_btn)

        self.more_btn = Gtk.MenuButton(label="⋮")
        self.more_btn.set_tooltip_text("Mais opções do temporizador")
        self.more_btn.set_popover(self._build_more_popover())
        ctrl_box.append(self.more_btn)

        mid.append(ctrl_box)
        self.append(mid)

        self.render()

    def _build_more_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        self.adjust_session_btn = Gtk.Button(label="Ajustar esta sessão")
        self.adjust_session_btn.add_css_class("flat")
        self.adjust_session_btn.connect("clicked", lambda *_: (pop.popdown(), self._open_adjust_session_dialog()))
        box.append(self.adjust_session_btn)

        self.change_block_goal_btn = Gtk.Button(label="Alterar meta do bloco")
        self.change_block_goal_btn.add_css_class("flat")
        self.change_block_goal_btn.connect("clicked", lambda *_: (pop.popdown(), self._open_change_block_goal_dialog()))
        box.append(self.change_block_goal_btn)

        self.reset_btn = Gtk.Button(label="Reiniciar")
        self.reset_btn.add_css_class("flat")
        self.reset_btn.connect("clicked", lambda btn: (pop.popdown(), self._on_reset_menu_clicked(btn)))
        box.append(self.reset_btn)

        pop.set_child(box)
        return pop

    def _build_settings_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_size_request(260, -1)

        def_f, def_b = self.container.timer.get_defaults()
        prefs = self.container.routine.get_preferences()

        r1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        l1 = Gtk.Label(label="Foco (min):", xalign=0.0)
        l1.set_hexpand(True)
        self.focus_spin = Gtk.SpinButton.new_with_range(1, 240, 5)
        self.focus_spin.set_value(def_f)
        r1.append(l1)
        r1.append(self.focus_spin)
        box.append(r1)

        r2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        l2 = Gtk.Label(label="Descanso (min):", xalign=0.0)
        l2.set_hexpand(True)
        self.break_spin = Gtk.SpinButton.new_with_range(0, 90, 5)
        self.break_spin.set_value(def_b)
        r2.append(l2)
        r2.append(self.break_spin)
        box.append(r2)

        self.sound_chk = Gtk.CheckButton(label="Alerta sonoro ao finalizar")
        self.sound_chk.set_active(bool(prefs.get("timer_sound_enabled", True)))
        self.sound_chk.connect(
            "toggled",
            lambda w: self.container.routine.update_preferences({"timer_sound_enabled": w.get_active()}),
        )
        box.append(self.sound_chk)

        test_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        test_focus_btn = Gtk.Button(label="Testar Focus")
        test_focus_btn.add_css_class("flat")
        test_focus_btn.set_hexpand(True)
        test_focus_btn.connect("clicked", lambda *_: play_timer_alert_sound("focus"))
        test_rest_btn = Gtk.Button(label="Testar Rest")
        test_rest_btn.add_css_class("flat")
        test_rest_btn.set_hexpand(True)
        test_rest_btn.connect("clicked", lambda *_: play_timer_alert_sound("rest"))
        test_row.append(test_focus_btn)
        test_row.append(test_rest_btn)
        box.append(test_row)

        apply_btn = Gtk.Button(label="Aplicar agora")
        apply_btn.connect("clicked", lambda *_: self._apply_durations(pop, save_default=False))
        box.append(apply_btn)

        save_btn = Gtk.Button(label="Salvar como padrão")
        save_btn.add_css_class("primary-action")
        save_btn.connect("clicked", lambda *_: self._apply_durations(pop, save_default=True))
        box.append(save_btn)

        restore_btn = Gtk.Button(label="Restaurar padrão (50 / 10)")
        restore_btn.add_css_class("flat")
        restore_btn.connect("clicked", lambda *_: self._restore_defaults(pop))
        box.append(restore_btn)

        pop.set_child(box)
        return pop

    def _apply_durations(self, pop: Gtk.Popover, save_default: bool) -> None:
        f_min = int(self.focus_spin.get_value())
        b_min = int(self.break_spin.get_value())
        try:
            if save_default:
                self.container.timer.save_defaults(f_min, b_min)
                self.on_notify(f"Padrão salvo: {f_min} min foco / {b_min} min descanso.")
            else:
                self.container.timer.set_idle_config(focus_minutes=f_min, break_minutes=b_min)
                self.on_notify(f"Duração ajustada para {f_min} / {b_min} min.")
        except ActiveSessionExistsError as exc:
            self.on_notify(str(exc))
        pop.popdown()
        self.render()

    def _restore_defaults(self, pop: Gtk.Popover) -> None:
        f_min, b_min = self.container.timer.restore_defaults()
        self.focus_spin.set_value(f_min)
        self.break_spin.set_value(b_min)
        pop.popdown()
        self.render()
        self.on_notify("Padrão original restaurado (50 min foco / 10 min descanso).")

    def _on_mode_toggled(self, _btn: Gtk.ToggleButton) -> None:
        if self._syncing_controls:
            return
        mode = "countdown" if self.countdown_btn.get_active() else "stopwatch"
        try:
            self.container.timer.set_idle_config(mode=mode)
        except ActiveSessionExistsError as exc:
            self.on_notify(str(exc))
        self.render()

    def _parent_win(self) -> Gtk.Window | None:
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def _play_sound_if_enabled(self, cue: str) -> None:
        if self.container.routine.get_preferences().get("timer_sound_enabled", True):
            play_timer_alert_sound(cue)

    def _on_primary_clicked(self, _btn: Gtk.Button) -> None:
        snap = self.container.timer.get_snapshot()
        state = snap["state"]
        if snap.get("break_ready"):
            self.container.timer.start_break()
        elif state.phase == "idle":
            ctx = self.get_default_context()
            mode = "countdown" if self.countdown_btn.get_active() else "stopwatch"
            f_min = int(ctx.get("focus_minutes") or self.focus_spin.get_value())
            b_min = int(ctx.get("break_minutes") if ctx.get("break_minutes") is not None else self.break_spin.get_value())
            try:
                self.container.timer.start_focus(
                    mode=mode,
                    local_date=self.container.routine.today(),
                    block_id=ctx.get("block_id"),
                    block_occurrence_date=ctx.get("block_occurrence_date"),
                    project_id=ctx.get("project_id"),
                    task_id=ctx.get("task_id"),
                    activity_id=ctx.get("activity_id"),
                    subject=ctx.get("subject", ""),
                    focus_minutes=f_min,
                    break_minutes=b_min,
                )
                self._play_sound_if_enabled("focus")
            except ActiveSessionExistsError as exc:
                self.on_notify(str(exc))
        elif state.status == "running":
            self.container.timer.pause()
        elif state.status == "paused":
            self.container.timer.resume()
        self.render()
        self.on_state_changed()

    def _on_finish_clicked(self, _btn: Gtk.Button) -> None:
        res = self.container.timer.finish_focus(enter_break=False)
        mins = int(res["recorded_minutes"])
        self.render()
        if mins > 0:
            self.on_session_recorded(f"Sessão finalizada: +{mins} min registrados em Estudos.")
        else:
            self.on_notify("Sessão encerrada (< 30s não contabilizados).")
        self.on_state_changed()

    def _on_skip_break_clicked(self, _btn: Gtk.Button) -> None:
        self.container.timer.skip_break()
        self.render()
        self.on_notify("Pausa pulada.")
        self.on_state_changed()

    def _on_reset_clicked(self, _btn: Gtk.Button) -> None:
        self.container.timer.reset()
        self.render()
        self.on_notify("Temporizador reiniciado.")
        self.on_state_changed()

    def _on_reset_menu_clicked(self, _btn: Gtk.Button) -> None:
        snap = self.container.timer.get_snapshot()
        st = snap["state"]
        if st.phase == "focus" and int(snap["elapsed_seconds"]) >= 30:
            dlg = Gtk.Window(title="Reiniciar temporizador", transient_for=self._parent_win(), modal=True)
            dlg.set_default_size(380, 160)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_margin_top(16)
            box.set_margin_bottom(16)
            box.set_margin_start(16)
            box.set_margin_end(16)
            mins = max(1, round(int(snap["elapsed_seconds"]) / 60))
            lbl = Gtk.Label(
                label=f"Há cerca de {mins} min acumulados nesta sessão. Salvar como parcial antes de reiniciar ou descartar?",
                xalign=0.0,
            )
            lbl.set_wrap(True)
            box.append(lbl)
            btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            cancel_btn = Gtk.Button(label="Cancelar")
            cancel_btn.connect("clicked", lambda *_: dlg.close())
            save_reset_btn = Gtk.Button(label="Salvar e reiniciar")
            save_reset_btn.add_css_class("primary-action")

            def do_save_reset(*_):
                res = self.container.timer.finish_focus(enter_break=False)
                dlg.close()
                self.render()
                self.on_session_recorded(f"Parcial salvo (+{int(res['recorded_minutes'])} min) e temporizador reiniciado.")
                self.on_state_changed()

            def do_discard(*_):
                dlg.close()
                self._on_reset_clicked(self.reset_btn)

            discard_btn = Gtk.Button(label="Descartar")
            discard_btn.connect("clicked", do_discard)
            save_reset_btn.connect("clicked", do_save_reset)
            btns.append(cancel_btn)
            btns.append(discard_btn)
            btns.append(save_reset_btn)
            box.append(btns)
            dlg.set_child(box)
            dlg.present()
            cancel_btn.grab_focus()
            return
        self._on_reset_clicked(self.reset_btn)

    def _open_adjust_session_dialog(self) -> None:
        snap = self.container.timer.get_snapshot()
        st = snap["state"]
        if st.phase == "idle":
            self.on_notify("Nenhuma sessão em andamento para ajustar.")
            return
        dlg = Gtk.Window(title="Ajustar esta sessão", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(400, 360)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        box.append(Gtk.Label(label="Atividade e detalhe da sessão atual (não altera a rotina):", xalign=0.0))
        sel_w = ActivitySelectorWidget(
            self.container,
            initial_activity_id=st.activity_id,
            initial_detail=st.subject or "",
            show_detail=True,
            allow_none=True,
        )
        box.append(sel_w)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda *_: dlg.close())
        save_btn = Gtk.Button(label="Salvar")
        save_btn.add_css_class("primary-action")

        def do_save(*_):
            self.container.timer.update_active_context(
                activity_id=sel_w.get_selected_activity_id(),
                subject=sel_w.get_detail(),
            )
            dlg.close()
            self.render()
            self.on_state_changed()
            self.on_notify("Sessão atual atualizada (sem alterar a meta do bloco).")

        save_btn.connect("clicked", do_save)
        btns.append(cancel_btn)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def _open_change_block_goal_dialog(self) -> None:
        snap = self.container.timer.get_snapshot()
        st = snap["state"]
        if st.block_id is None:
            self.on_notify("Esta sessão não está vinculada a um bloco da rotina.")
            return
        dlg = Gtk.Window(title="Alterar meta do bloco hoje", transient_for=self._parent_win(), modal=True)
        dlg.set_default_size(340, 170)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        box.append(Gtk.Label(label="Minutos de foco planejados só para hoje:", xalign=0.0))
        spin = Gtk.SpinButton.new_with_range(5, 360, 5)
        spin.set_value(st.focus_minutes)
        box.append(spin)
        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda *_: dlg.close())
        save_btn = Gtk.Button(label="Aplicar ao bloco")
        save_btn.add_css_class("primary-action")

        def do_save(*_):
            occ_d = date.fromisoformat(st.block_occurrence_date or st.local_date or self.container.routine.today().isoformat())
            overview = self.container.today.get_day_overview(occ_d)
            selected_ids = [int(b["block_id"]) for b in overview["study_blocks"] if b.get("included_in_goal")]
            if int(st.block_id) not in selected_ids:
                selected_ids.append(int(st.block_id))
            self.container.today.apply_day_study_plan(
                occ_d,
                selected_block_ids=selected_ids,
                focus_minutes_by_block={int(st.block_id): int(spin.get_value())},
            )
            dlg.close()
            self.on_session_recorded("Meta do bloco alterada somente para este dia.")

        save_btn.connect("clicked", do_save)
        btns.append(cancel_btn)
        btns.append(save_btn)
        box.append(btns)
        dlg.set_child(box)
        dlg.present()

    def start_for_block(self, block_ctx: dict) -> None:
        mode = "countdown" if self.countdown_btn.get_active() else "stopwatch"
        f_min = int(block_ctx.get("focus_minutes") or self.focus_spin.get_value())
        b_min = int(block_ctx.get("break_minutes") if block_ctx.get("break_minutes") is not None else self.break_spin.get_value())
        kwargs = {
            "mode": mode,
            "local_date": self.container.routine.today(),
            "block_id": block_ctx.get("block_id"),
            "block_occurrence_date": block_ctx.get("block_occurrence_date"),
            "project_id": block_ctx.get("project_id"),
            "task_id": block_ctx.get("task_id"),
            "activity_id": block_ctx.get("activity_id"),
            "subject": block_ctx.get("subject", ""),
            "focus_minutes": f_min,
            "break_minutes": b_min,
        }
        try:
            self.container.timer.start_focus(**kwargs)
            self._play_sound_if_enabled("focus")
            self.render()
            self.on_state_changed()
        except ActiveSessionExistsError:
            snap = self.container.timer.get_snapshot()
            cur_ctx = snap.get("context_label") or "sessão atual"
            dlg = Gtk.Window(title="Sessão em andamento", transient_for=self._parent_win(), modal=True)
            dlg.set_default_size(400, 170)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_margin_top(16)
            box.set_margin_bottom(16)
            box.set_margin_start(16)
            box.set_margin_end(16)
            lbl = Gtk.Label(
                label=f"Há uma sessão ativa ({cur_ctx}). Deseja finalizar a atual (registrando o tempo parcial) e iniciar este bloco?",
                xalign=0.0,
            )
            lbl.set_wrap(True)
            box.append(lbl)
            btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            keep_btn = Gtk.Button(label="Continuar na atual")
            keep_btn.connect("clicked", lambda *_: dlg.close())
            switch_btn = Gtk.Button(label="Finalizar e trocar")
            switch_btn.add_css_class("primary-action")

            def do_switch(*_):
                res = self.container.timer.finish_and_start_focus(**kwargs)
                self._play_sound_if_enabled("focus")
                dlg.close()
                mins = int((res.get("finished") or {}).get("recorded_minutes") or 0)
                self.render()
                if mins > 0:
                    self.on_session_recorded(f"Sessão anterior salva (+{mins} min) e novo bloco iniciado.")
                self.on_state_changed()

            switch_btn.connect("clicked", do_switch)
            btns.append(keep_btn)
            btns.append(switch_btn)
            box.append(btns)
            dlg.set_child(box)
            dlg.present()
            keep_btn.grab_focus()

    def render(self, viewing_date: date | None = None) -> None:
        if viewing_date is not None:
            self.viewing_date_iso = viewing_date.isoformat()
        snap = self.container.timer.get_snapshot()
        state = snap["state"]
        self._syncing_controls = True
        try:
            self.countdown_btn.set_active(state.mode == "countdown")
            self.stopwatch_btn.set_active(state.mode == "stopwatch")
            can_switch = state.phase == "idle"
            self.countdown_btn.set_sensitive(can_switch)
            self.stopwatch_btn.set_sensitive(can_switch)
            self.settings_btn.set_sensitive(can_switch)

            clock_text = snap["clock_text"]
            if can_switch and state.mode == "countdown":
                next_focus = self.get_default_context().get("focus_minutes")
                if next_focus:
                    clock_text = format_timer_clock(next_focus * 60)
            self.clock_lbl.set_text(clock_text)
            self.clock_lbl.set_css_classes(["timer-display"] + (["running"] if state.status == "running" else []))
            is_break_ready = bool(snap.get("break_ready"))

            if state.phase == "idle":
                self.phase_lbl.set_text("Pronto" if state.mode == "countdown" else "Cronômetro pronto")
                self.primary_btn.set_label("Iniciar")
                self.finish_btn.set_visible(False)
                self.skip_break_btn.set_visible(False)
                self.more_btn.set_visible(False)
                self.context_lbl.set_text("Escolha um bloco ou clique em Iniciar")
            else:
                if is_break_ready:
                    self.phase_lbl.set_text("Foco concluído · Pausa pronta")
                    self.primary_btn.set_label("Iniciar pausa")
                else:
                    phase_txt = "Foco" if state.phase == "focus" else "Descanso"
                    if state.status == "paused":
                        phase_txt += " · Pausado"
                    self.phase_lbl.set_text(phase_txt)
                    self.primary_btn.set_label("Pausar" if state.status == "running" else "Retomar")

                self.finish_btn.set_visible(state.phase == "focus")
                self.skip_break_btn.set_visible(state.phase == "break")
                self.more_btn.set_visible(True)
                self.adjust_session_btn.set_sensitive(state.phase == "focus")
                self.change_block_goal_btn.set_sensitive(state.block_id is not None)

                parts: list[str] = []
                if state.local_date and self.viewing_date_iso and state.local_date != self.viewing_date_iso:
                    s_d = date.fromisoformat(state.local_date)
                    day_lbl = "Hoje" if s_d == self.container.routine.today() else format_date_br(s_d)
                    parts.append(f"Sessão ativa de {day_lbl} ({format_date_br(s_d)})")
                ctx_text = snap.get("context_label") or ""
                if ctx_text and ctx_text != "Sem atividade":
                    parts.append(ctx_text)
                elif snap.get("block_title"):
                    parts.append(snap["block_title"])
                self.context_lbl.set_text(" · ".join(parts) if parts else "Sessão livre de foco")
        finally:
            self._syncing_controls = False
