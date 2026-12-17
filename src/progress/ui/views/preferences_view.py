"""Tela Preferências e Backup: fuso, monocromático, redução de movimento, atalhos, backup e restauração."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable
from zoneinfo import available_timezones

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from progress.services.container import AppContainer


class PreferencesView(Gtk.Box):
    def __init__(
        self,
        container: AppContainer,
        on_prefs_changed: Callable[[str], None],
        on_restored: Callable[[], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.container = container
        self.on_prefs_changed = on_prefs_changed
        self.on_restored = on_restored

        title = Gtk.Label(label="Preferências e Backup", xalign=0.0)
        title.add_css_class("page-title")
        self.append(title)

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        self.body_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll.set_child(self.body_box)
        self.append(scroll)

    def _parent_win(self) -> Gtk.Window | None:
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def refresh(self) -> None:
        while True:
            ch = self.body_box.get_first_child()
            if ch is None:
                break
            self.body_box.remove(ch)

        prefs = self.container.routine.get_preferences()

        # Exibição e Acessibilidade
        ui_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        ui_card.add_css_class("surface-card")
        u_hdr = Gtk.Label(label="Aparência e acessibilidade", xalign=0.0)
        u_hdr.add_css_class("section-title")
        ui_card.append(u_hdr)

        mono_chk = Gtk.CheckButton(label="Modo monocromático nos mapas de atividade")
        mono_chk.set_active(bool(prefs.get("monochrome_maps", False)))
        mono_chk.connect("toggled", lambda w: self._save_pref("monochrome_maps", w.get_active(), "Paleta dos mapas atualizada."))
        ui_card.append(mono_chk)

        mot_chk = Gtk.CheckButton(label="Reduzir movimento e animações")
        mot_chk.set_active(bool(prefs.get("reduced_motion", False)))
        mot_chk.connect("toggled", lambda w: self._save_pref("reduced_motion", w.get_active(), "Preferência de movimento salva."))
        ui_card.append(mot_chk)

        hide_game_chk = Gtk.CheckButton(label="Ocultar nível e resumo do jogo no Painel inicial")
        hide_game_chk.set_active(bool(prefs.get("hide_game_summary_on_dashboard", False)))
        hide_game_chk.connect("toggled", lambda w: self._save_pref("hide_game_summary_on_dashboard", w.get_active(), "Painel atualizado."))
        ui_card.append(hide_game_chk)

        # Fuso horário e critério de recuperação
        tz_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        tz_row.append(Gtk.Label(label="Fuso horário (preserva dias históricos):"))
        tz_e = Gtk.Entry()
        tz_e.set_text(str(prefs.get("timezone", "America/Sao_Paulo")))
        tz_e.set_hexpand(True)
        tz_row.append(tz_e)
        tz_btn = Gtk.Button(label="Salvar fuso")
        tz_btn.connect("clicked", lambda *_: self._save_timezone(tz_e.get_text().strip()))
        tz_row.append(tz_btn)
        ui_card.append(tz_row)

        rec_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        rec_row.append(Gtk.Label(label="Critério de Recuperação:"))
        rec_dd = Gtk.DropDown.new_from_strings(["Descanso planejado confirmado", "Duração do sono frente à meta"])
        rec_dd.set_selected(1 if prefs.get("recovery_criterion") == "sleep" else 0)
        rec_dd.connect(
            "notify::selected",
            lambda w, *_: self._save_pref("recovery_criterion", "sleep" if w.get_selected() == 1 else "rest", "Critério de recuperação atualizado."),
        )
        rec_row.append(rec_dd)
        ui_card.append(rec_row)

        # Atalhos de porção de água
        w_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        w_row.append(Gtk.Label(label="Atalhos de água em ml (separados por vírgula):"))
        w_e = Gtk.Entry()
        w_e.set_text(", ".join(str(x) for x in prefs.get("water_shortcuts_ml", [250, 500])))
        w_row.append(w_e)
        w_btn = Gtk.Button(label="Salvar porções")
        w_btn.connect("clicked", lambda *_: self._save_water_shortcuts(w_e.get_text()))
        w_row.append(w_btn)
        ui_card.append(w_row)

        self.body_box.append(ui_card)

        # Backup e Restauração
        bkp_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        bkp_card.add_css_class("surface-card")
        b_hdr = Gtk.Label(label="Dados locais, backup e restauração", xalign=0.0)
        b_hdr.add_css_class("section-title")
        bkp_card.append(b_hdr)

        bkp_card.append(
            Gtk.Label(
                label=(
                    f"Banco: {self.container.paths.db_path}\n"
                    f"Preferências: {self.container.paths.prefs_path}\n"
                    f"Logs: {self.container.paths.log_path}\n"
                    f"Acervo v5 (notas/treinos antigos): {self.container.paths.data_dir / 'archive' / 'legacy_v5_archive.json'} (e tabela legacy_v5_archive)"
                ),
                xalign=0.0,
            )
        )
        last_bkp = prefs.get("last_backup_utc") or "Nenhum backup realizado ainda."
        bkp_card.append(Gtk.Label(label=f"Último backup: {last_bkp}", xalign=0.0))

        self.bkp_progress = Gtk.ProgressBar()
        self.bkp_progress.set_visible(False)
        bkp_card.append(self.bkp_progress)

        self.bkp_status_lbl = Gtk.Label(xalign=0.0)
        self.bkp_status_lbl.set_wrap(True)
        bkp_card.append(self.bkp_status_lbl)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        create_bkp_btn = Gtk.Button(label="Exportar backup")
        create_bkp_btn.add_css_class("primary-action")
        create_bkp_btn.connect("clicked", lambda *_: self._choose_export_folder())
        btn_row.append(create_bkp_btn)

        restore_btn = Gtk.Button(label="Restaurar backup")
        restore_btn.connect("clicked", lambda *_: self._choose_restore_file())
        btn_row.append(restore_btn)

        open_dir_btn = Gtk.Button(label="Abrir pasta de dados")
        open_dir_btn.connect("clicked", lambda *_: self._open_data_dir())
        btn_row.append(open_dir_btn)
        bkp_card.append(btn_row)

        self.body_box.append(bkp_card)

    def _save_pref(self, key: str, value, message: str) -> None:
        self.container.routine.update_preferences({key: value})
        self.on_prefs_changed(message)

    def _save_timezone(self, tz: str) -> None:
        if tz not in available_timezones():
            self.on_prefs_changed("Fuso horário inválido (ex.: America/Sao_Paulo).")
            return
        self._save_pref("timezone", tz, f"Fuso atualizado para {tz}.")

    def _save_water_shortcuts(self, text: str) -> None:
        try:
            vals = [int(p.strip()) for p in text.split(",") if p.strip()]
            vals = [v for v in vals if v > 0]
            if not vals:
                raise ValueError("Informe ao menos um valor positivo em ml.")
            self._save_pref("water_shortcuts_ml", vals, "Atalhos de hidratação atualizados para os próximos registros.")
        except Exception as exc:
            self.on_prefs_changed(f"Erro nos atalhos: {exc}")

    def _open_data_dir(self) -> None:
        win = self._parent_win()
        if win:
            launcher = Gtk.UriLauncher.new(self.container.paths.data_dir.as_uri())
            launcher.launch(win, None, None, None)

    def _choose_export_folder(self) -> None:
        win = self._parent_win()
        dlg = Gtk.FileDialog(title="Escolher pasta para salvar o backup")

        def on_done(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                folder = d.select_folder_finish(res)
                if folder and folder.get_path():
                    self._run_export_async(Path(folder.get_path()))
            except Exception:
                pass

        dlg.select_folder(win, None, on_done)

    def _run_export_async(self, target_dir: Path) -> None:
        self.bkp_progress.set_visible(True)
        self.bkp_progress.pulse()
        self.bkp_status_lbl.set_text("Gerando backup e validando integridade...")

        def worker() -> None:
            try:
                out_path = self.container.backup.create_backup(target_dir=target_dir)
                GLib.idle_add(self._on_export_done, str(out_path), None)
            except Exception as exc:
                GLib.idle_add(self._on_export_done, None, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_export_done(self, out_path: str | None, err: str | None) -> bool:
        self.bkp_progress.set_visible(False)
        if err:
            self.bkp_status_lbl.set_text(f"Falha ao exportar backup: {err}")
        else:
            self.bkp_status_lbl.set_text(f"Backup salvo e validado em: {out_path}")
            self.on_prefs_changed("Backup criado com sucesso.")
        return False

    def _choose_restore_file(self) -> None:
        win = self._parent_win()
        dlg = Gtk.FileDialog(title="Selecionar arquivo de backup (.zip)")

        def on_done(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                f = d.open_finish(res)
                if f and f.get_path():
                    self._confirm_restore(Path(f.get_path()))
            except Exception:
                pass

        dlg.open(win, None, on_done)

    def _confirm_restore(self, path: Path) -> None:
        try:
            manifest = self.container.backup.inspect_backup(path)
        except Exception as exc:
            self.bkp_status_lbl.set_text(f"Backup inválido (perfil preservado): {exc}")
            return

        win = self._parent_win()
        dlg = Gtk.AlertDialog(
            message="Substituir perfil atual pelo backup?",
            detail=f"Arquivo: {path.name}\nData do backup: {manifest.get('created_at_utc')}\nUm backup de segurança do estado atual será feito antes da troca.",
        )
        dlg.set_buttons(["Cancelar", "Restaurar"])
        dlg.set_cancel_button(0)
        dlg.set_default_button(1)

        def on_choice(dialog: Gtk.AlertDialog, res: Gio.AsyncResult) -> None:
            try:
                idx = dialog.choose_finish(res)
            except Exception:
                return
            if idx == 1:
                self._run_restore_async(path)

        dlg.choose(win, None, on_choice)

    def _run_restore_async(self, path: Path) -> None:
        self.bkp_progress.set_visible(True)
        self.bkp_progress.pulse()
        self.bkp_status_lbl.set_text("Restaurando backup...")

        def worker() -> None:
            try:
                self.container.backup.restore_backup(path)
                GLib.idle_add(self._on_restore_done, None)
            except Exception as exc:
                GLib.idle_add(self._on_restore_done, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_restore_done(self, err: str | None) -> bool:
        self.bkp_progress.set_visible(False)
        if err:
            self.bkp_status_lbl.set_text(f"Erro na restauração (estado anterior preservado): {err}")
        else:
            self.bkp_status_lbl.set_text("Backup restaurado com sucesso.")
            self.on_restored()
        return False
