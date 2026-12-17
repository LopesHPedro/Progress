"""Aplicação GTK 4 principal e ponto de entrada CLI."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from progress import APP_ID
from progress.services.container import AppContainer, ProfileLockError
from progress.ui.checklist_window import ChecklistWindow
from progress.ui.main_window import ProgressMainWindow
from progress.ui.theme import apply_theme


class ProgressGtkApp(Gtk.Application):
    def __init__(self, profile_dir: Path | None = None, smoke_check: bool = False) -> None:
        flags = Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        if profile_dir is not None:
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        self.add_main_option("checklist", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             "Abre o checklist de hoje", None)
        self.profile_dir = profile_dir
        self.smoke_check = smoke_check
        self.container: AppContainer | None = None
        self.window: ProgressMainWindow | None = None
        self.checklist: ChecklistWindow | None = None
        self.connect("window-removed", self._window_removed)

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        apply_theme()

    def _open_profile(self) -> bool:
        if self.container is None:
            try:
                self.container = AppContainer(profile_dir=self.profile_dir, acquire_lock=True)
            except ProfileLockError as exc:
                err_win = Gtk.ApplicationWindow(application=self, title="Progress")
                err_win.set_default_size(420, 140)
                lbl = Gtk.Label(label=str(exc))
                lbl.set_margin_top(24)
                lbl.set_margin_bottom(24)
                lbl.set_margin_start(24)
                lbl.set_margin_end(24)
                err_win.set_child(lbl)
                err_win.present()
                return False
        return True

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        if command_line.get_options_dict().contains("checklist"):
            self._show_checklist()
        else:
            self.activate()
        return 0

    def do_activate(self) -> None:
        if not self._open_profile():
            return
        if self.window is None:
            self.window = ProgressMainWindow(self, self.container, self._refresh_checklist)
        self.window.present()

        if self.smoke_check:
            GLib.timeout_add(300, self._quit_smoke)

    def _show_checklist(self) -> None:
        if not self._open_profile():
            return
        if self.checklist is None:
            self.checklist = ChecklistWindow(self, self.container, self._refresh_main_window)
        self.checklist.refresh()
        self.checklist.present()

    def _refresh_main_window(self) -> None:
        if self.window is not None:
            self.window.refresh_active_view()

    def _refresh_checklist(self) -> None:
        if self.checklist is not None:
            self.checklist.refresh()

    def _window_removed(self, _app: Gtk.Application, window: Gtk.Window) -> None:
        if window is self.window:
            self.window = None
        if window is self.checklist:
            self.checklist = None

    def _quit_smoke(self) -> bool:
        self.quit()
        return False

    def do_shutdown(self) -> None:
        if self.container is not None:
            self.container.close()
            self.container = None
        Gtk.Application.do_shutdown(self)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="progress", description="Progress · Aplicativo pessoal de rotina")
    parser.add_argument("--profile-dir", type=Path, default=None, help="Diretório alternativo de perfil")
    parser.add_argument("--smoke-check", action="store_true", help="Abre a janela e encerra após validar inicialização")
    args, remaining = parser.parse_known_args(argv)

    GLib.set_prgname(APP_ID)
    app = ProgressGtkApp(profile_dir=args.profile_dir, smoke_check=args.smoke_check)
    return int(app.run([sys.argv[0], *remaining]))


if __name__ == "__main__":
    raise SystemExit(main())
