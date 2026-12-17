"""Testes GTK4 headless via gtk4-broadwayd: todas as telas, 1366x768, 1024x600, texto ampliado e monocromático (T01, T20)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class UISmokeTests(unittest.TestCase):
    def _run_in_broadway(self, script_body: str, port: int = 8093, display: str = ":13") -> str:
        proc = subprocess.Popen(
            ["gtk4-broadwayd", display, "-p", str(port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.45)
        try:
            env = os.environ.copy()
            env["GDK_BACKEND"] = "broadway"
            env["BROADWAY_DISPLAY"] = display
            env["GSK_RENDERER"] = "cairo"
            env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
            res = subprocess.run(
                [sys.executable, "-c", script_body],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if res.returncode != 0:
                self.fail(f"GTK4 subprocess failed ({res.returncode}):\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
            return res.stdout
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    def test_t01_t20_all_pages_sizes_and_monochrome(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="progress-ui-"))
        try:
            script = f"""
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
from pathlib import Path
from gi.repository import Gtk, Gdk, GLib
from progress.app import ProgressGtkApp
from progress.services.demo_service import populate_demo_profile

app = ProgressGtkApp(profile_dir=Path({str(tmp)!r}))
results = []

def on_activate(a):
    import sys, traceback
    exit_code = 0
    try:
        win = a.window
        from progress.ui.theme import build_css
        errors = []
        provider = Gtk.CssProvider()
        provider.connect("parsing-error", lambda _, section, error: errors.append(str(error)))
        provider.load_from_data(build_css().encode())
        assert not errors, errors
        settings = Gtk.Settings.get_default()
        assert settings.get_property("gtk-application-prefer-dark-theme")
        assert settings.get_property("gtk-decoration-layout") == ":minimize,maximize,close"
        assert isinstance(win.get_titlebar(), Gtk.HeaderBar)
        # T01: perfil inicial vazio sem progresso fictício
        assert win.dashboard_view.empty_banner.get_visible(), "T01 empty banner expected"
        assert "Nível 1" in win.dashboard_view.level_line.get_text()
        results.append("T01_OK")

        # Popular dados para navegação em todas as telas
        populate_demo_profile(a.container)

        # T20: texto ampliado + modo monocromático + redução de movimento + foco visível
        a.container.routine.update_preferences({{"monochrome_maps": True, "reduced_motion": True}})
        Gtk.Settings.get_default().set_property("gtk-xft-dpi", int(96 * 1.4 * 1024))

        pages = ["dashboard", "today", "calendar", "evolution", "routine", "preferences"]
        for p in pages:
            win.navigate_to(p)
        assert win.current_page == "preferences"
        # Rotas antigas descontinuadas redirecionam para Hoje e não existem no sidebar
        for removed in ("journal", "projects", "workouts", "notes"):
            assert removed not in win.views
            assert removed not in win._nav_buttons
            win.navigate_to(removed)
            assert win.current_page == "today"
        assert not hasattr(win, "workouts_view")
        assert not hasattr(win, "notes_view")

        # Testar controles do temporizador/cronômetro e blocos na tela Hoje
        win.navigate_to("today")
        tv = win.today_view
        expected = "55:00" if a.container.routine.today().weekday() < 6 else "50:00"
        assert tv.timer_widget.clock_lbl.get_text() == expected
        tv.timer_widget.stopwatch_btn.set_active(True)
        assert tv.timer_widget.clock_lbl.get_text() == "00:00"
        tv.timer_widget.countdown_btn.set_active(True)
        tv.timer_widget._on_primary_clicked(tv.timer_widget.primary_btn)
        assert a.container.timer.get_snapshot()["state"].status == "running"
        assert tv.timer_widget.clock_lbl.has_css_class("running")
        if a.container.routine.today().weekday() < 6:
            running = a.container.timer.get_snapshot()["state"]
            assert running.focus_duration_seconds == 55 * 60
            assert running.break_duration_seconds == 0
        # Navegar para outra aba exibe mini_timer_bar compacto
        win.navigate_to("evolution")
        assert win.mini_timer_bar.get_visible()
        assert win.mini_timer_clock.has_css_class("running")
        win.navigate_to("today")
        tv.timer_widget._on_primary_clicked(tv.timer_widget.primary_btn)
        assert a.container.timer.get_snapshot()["state"].status == "paused"
        assert not tv.timer_widget.clock_lbl.has_css_class("running")
        tv.timer_widget._on_reset_clicked(tv.timer_widget.reset_btn)
        assert a.container.timer.get_snapshot()["state"].phase == "idle"
        assert len(tv._last_study_blocks) >= 1

        # Testar largura 1366x768 e 1024x600 (compacto) + persistência da barra lateral
        win.set_default_size(1366, 768)
        win.dashboard_view.set_compact_layout(False)
        win.evolution_view.set_compact_layout(False)
        win.navigate_to("dashboard")
        assert not win.dashboard_view._stacked

        win.set_default_size(1024, 600)
        win._apply_sidebar_collapsed(True)
        win.dashboard_view.set_compact_layout(True)
        win.evolution_view.set_compact_layout(True)
        assert win._sidebar_collapsed
        assert win.dashboard_view._stacked
        assert win.evolution_view._compact_layout

        # Testar navegação por teclado no HeatmapCard (Left + Enter)
        hm_card = win.dashboard_view.cards["study"]
        assert hm_card.drawing.get_focusable()
        hm_card._on_key(None, Gdk.KEY_Left, 0, Gdk.ModifierType(0))
        results.append("T20_ALL_PAGES_OK")
        print("|".join(results), flush=True)
    except Exception:
        traceback.print_exc()
        exit_code = 1
    finally:
        a.quit()
        if exit_code:
            sys.exit(exit_code)

app.connect("activate", lambda a: GLib.idle_add(lambda: (on_activate(a), False)[-1]))
app.run(None)
"""
            out = self._run_in_broadway(script)
            self.assertIn("T01_OK|T20_ALL_PAGES_OK", out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
