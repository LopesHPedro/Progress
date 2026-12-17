#!/usr/bin/env python3
"""Gera capturas PNG do perfil de demonstração (Painel, Calendário, Hoje 1920/1366/760, Rotina e Evolução)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress.services.container import AppContainer
from progress.services.demo_service import populate_demo_profile

OUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "screenshots"


def capture_one(
    profile_dir: Path,
    page: str,
    width: int,
    height: int,
    compact: bool,
    filename: str,
    display: str,
    port: int,
    expand_chart: str | None = None,
) -> None:
    broadway = subprocess.Popen(
        ["gtk4-broadwayd", display, "-p", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.45)
    try:
        if broadway.poll() is not None:
            raise RuntimeError("GTK Broadway não iniciou; verifique as permissões e a porta.")
        env = os.environ.copy()
        env["GDK_BACKEND"] = "broadway"
        env["BROADWAY_DISPLAY"] = display
        env["GSK_RENDERER"] = "cairo"
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")

        code = f"""
import traceback, gi, cairo
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp
from progress.ui.main_window import ProgressMainWindow
from progress.ui.theme import apply_theme
from progress.services.container import AppContainer

out_file = Path({str(OUT_DIR / filename)!r})
app = ProgressGtkApp(profile_dir=Path({str(profile_dir)!r}))

def on_activate(a):
    if a.container is None:
        a.container = AppContainer(profile_dir=a.profile_dir, acquire_lock=True)
    apply_theme()
    win = ProgressMainWindow(a, a.container)
    a.window = win
    win.set_default_size({width}, {height})
    if {compact!r}:
        win._apply_sidebar_collapsed(True)
        win.dashboard_view.set_compact_layout(True)
        win.today_view.set_compact_layout(True)
        win.evolution_view.set_compact_layout(True)
        win.calendar_view.set_compact_layout(True)
    if {expand_chart!r} is not None:
        win.evolution_view.selected_quadrant = {expand_chart!r}
    win.navigate_to({page!r})
    win.present()
    paintable = Gtk.WidgetPaintable.new(win)

    def do_scroll_then_snap():
        if {expand_chart!r} is not None:
            ch = win.evolution_view.get_first_child()
            while ch is not None:
                if isinstance(ch, Gtk.ScrolledWindow):
                    vadj = ch.get_vadjustment()
                    vadj.set_value(max(0.0, vadj.get_upper() - vadj.get_page_size()))
                    break
                ch = ch.get_next_sibling()
        GLib.timeout_add(300, snap)
        return False

    def snap():
        try:
            w = max(1, win.get_width() or {width})
            h = max(1, win.get_height() or {height})
            snapshot = Gtk.Snapshot.new()
            paintable.snapshot(snapshot, w, h)
            node = snapshot.to_node()
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            ctx = cairo.Context(surface)
            ctx.set_source_rgb(16/255.0, 16/255.0, 16/255.0)
            ctx.paint()
            if node is not None:
                node.draw(ctx)
            surface.write_to_png(str(out_file))
            print("CAPTURED", out_file, w, h, "node=", node is not None, flush=True)
        except Exception:
            traceback.print_exc()
        finally:
            a.quit()
        return False

    GLib.timeout_add(450, do_scroll_then_snap)

app.connect("activate", on_activate)
app.run(None)
"""
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=20)
        print(r.stdout.strip())
        if r.returncode != 0 or not (OUT_DIR / filename).is_file() or "CAPTURED" not in r.stdout:
            raise RuntimeError(f"Erro ao capturar {filename}: {r.stderr}")
    finally:
        broadway.terminate()
        try:
            broadway.wait(timeout=3)
        except subprocess.TimeoutExpired:
            broadway.kill()


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="progress-demo-shot-"))
    try:
        c = AppContainer(profile_dir=tmp, acquire_lock=True)
        populate_demo_profile(c)
        c.close()

        for old_png in ("treinos_1366x768.png", "cadernos_1366x768.png"):
            old_p = OUT_DIR / old_png
            if old_p.exists():
                old_p.unlink()

        capture_one(tmp, "dashboard", 1366, 768, False, "painel_1366x768.png", ":17", 8097)
        capture_one(tmp, "calendar", 1366, 768, False, "calendario_1366x768.png", ":18", 8098)
        capture_one(tmp, "today", 1920, 1080, False, "hoje_1920x1080.png", ":19", 8099)
        capture_one(tmp, "today", 1366, 768, False, "hoje_1366x768.png", ":20", 8100)
        capture_one(tmp, "today", 760, 720, True, "hoje_760x720.png", ":21", 8101)
        capture_one(tmp, "routine", 1366, 768, False, "rotina_1366x768.png", ":23", 8103)
        capture_one(tmp, "evolution", 1366, 768, False, "evolucao_1366x768.png", ":25", 8105)
        capture_one(tmp, "evolution", 1366, 980, False, "evolucao_grafico_1366x768.png", ":27", 8107, expand_chart="study")
        capture_one(tmp, "evolution", 1366, 980, False, "evolucao_treinos_1366x768.png", ":28", 8108, expand_chart="workout")
        capture_one(tmp, "dashboard", 1024, 600, True, "painel_1024x600.png", ":26", 8106)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
