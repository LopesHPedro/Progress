#!/usr/bin/env python3
"""Benchmark de desempenho em perfil temporário: 3 anos, 10.000 lançamentos e 1.000 notas."""

from __future__ import annotations

import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress.constants import MASK_EVERY_DAY
from progress.domain.dates import utc_now_iso
from progress.services.container import AppContainer
from progress.storage.repositories import BodyRepository, KnowledgeRepository, ProjectRepository, RoutineRepository, StudyRepository


def seed_large_profile(profile_dir: Path) -> None:
    c = AppContainer(profile_dir=profile_dir, acquire_lock=True)
    today = date.today()
    start = today - timedelta(days=365 * 3)
    rng = random.Random(123)

    with c.db.transaction() as conn:
        pid = ProjectRepository.create(conn, "project", "Projeto Benchmark", "Carga 3 anos", True, utc_now_iso())
        act_id = conn.execute("SELECT id FROM activities LIMIT 1").fetchone()[0]
        RoutineRepository.upsert_area_goal(conn, "hydration", start.isoformat(), MASK_EVERY_DAY, 2000, "ml", True, "", utc_now_iso())
        RoutineRepository.upsert_area_goal(conn, "nutrition", start.isoformat(), MASK_EVERY_DAY, 3, "meals", True, "", utc_now_iso())
        RoutineRepository.upsert_area_goal(conn, "workout", start.isoformat(), MASK_EVERY_DAY, 1, "sessions", True, "", utc_now_iso())
        RoutineRepository.create_block(
            conn,
            {
                "series_group_id": "bench",
                "title": "Bloco estudo",
                "area": "study",
                "weekdays_mask": MASK_EVERY_DAY,
                "start_minute": 8 * 60,
                "duration_minutes": 180,
                "project_id": pid,
                "activity_id": act_id,
                "counts_as_study": True,
                "effective_from": start.isoformat(),
                "effective_until": None,
                "created_at_utc": utc_now_iso(),
            },
        )

        # ~10.000 lançamentos distribuídos em 3 anos (3 anos * ~9 registros/dia)
        for day_off in range(365 * 3):
            d_iso = (start + timedelta(days=day_off)).isoformat()
            now_iso = utc_now_iso()
            StudyRepository.create_session(
                conn,
                {
                    "local_date": d_iso,
                    "duration_minutes": rng.choice([60, 120, 180]),
                    "project_id": pid,
                    "activity_id": act_id,
                    "subject": "Assunto",
                    "tz_name": "America/Sao_Paulo",
                    "created_at_utc": now_iso,
                },
            )
            for _ in range(4):
                BodyRepository.add_hydration(conn, d_iso, 500, now_iso, "America/Sao_Paulo")
            for m_name in ("Café", "Almoço", "Jantar"):
                BodyRepository.add_meal(conn, d_iso, m_name, "", now_iso, "America/Sao_Paulo")
            BodyRepository.add_rest(conn, d_iso, "planned_rest", 0, True, "", now_iso, "America/Sao_Paulo")

        # 1.000 notas
        for i in range(1000):
            tag = "algoritmo_alvo" if i % 50 == 0 else "anotacao"
            KnowledgeRepository.create_note(
                conn,
                f"Nota técnica #{i}",
                f"# Nota {i}\nConteúdo offline {tag} sobre sistemas e rotina.",
                pinned=(i < 5),
                now_utc=utc_now_iso(),
            )
    c.close()


def p95(samples_ms: list[float]) -> float:
    ordered = sorted(samples_ms)
    idx = min(len(ordered) - 1, int(0.95 * len(ordered)))
    return ordered[idx]


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="progress-bench-"))
    broadway = subprocess.Popen(
        ["gtk4-broadwayd", ":15", "-p", "8095"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.5)
    try:
        seed_large_profile(tmp)

        env = os.environ.copy()
        env["GDK_BACKEND"] = "broadway"
        env["BROADWAY_DISPLAY"] = ":15"
        env["GSK_RENDERER"] = "cairo"
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")

        # 1) 5 aberturas completas até painel utilizável
        open_times_ms: list[float] = []
        open_script = f"""
import time, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp
t0 = time.perf_counter()
app = ProgressGtkApp(profile_dir=Path({str(tmp)!r}))
def ready(a):
    t1 = time.perf_counter()
    print(f"OPEN_MS:{{(t1 - t0) * 1000:.2f}}")
    a.quit()
    return False
app.connect("activate", lambda a: GLib.idle_add(ready, a))
app.run(None)
"""
        for _ in range(5):
            r = subprocess.run([sys.executable, "-c", open_script], env=env, capture_output=True, text=True, timeout=20)
            for line in r.stdout.splitlines():
                if line.startswith("OPEN_MS:"):
                    open_times_ms.append(float(line.split(":")[1]))

        # 2) Água + atualizar painel (30 ações), troca de período (30x), busca em 1.000 notas (30x)
        ops_script = f"""
import time, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp

app = ProgressGtkApp(profile_dir=Path({str(tmp)!r}))
def run_ops(a):
    win = a.window
    water_ms = []
    for _ in range(30):
        t0 = time.perf_counter()
        a.container.body.log_water(250)
        win.dashboard_view.refresh()
        water_ms.append((time.perf_counter() - t0) * 1000)

    period_ms = []
    for i in range(30):
        t0 = time.perf_counter()
        win.dashboard_view._shift_weeks(-12 if i % 2 == 0 else 12)
        period_ms.append((time.perf_counter() - t0) * 1000)

    win.navigate_to("evolution")
    search_ms = []
    for i in range(30):
        t0 = time.perf_counter()
        win.evolution_view.selected_quadrant = "study" if i % 2 == 0 else "workout"
        win.evolution_view.refresh()
        search_ms.append((time.perf_counter() - t0) * 1000)

    print("WATER_MS:" + ",".join(f"{{x:.2f}}" for x in water_ms))
    print("PERIOD_MS:" + ",".join(f"{{x:.2f}}" for x in period_ms))
    print("SEARCH_MS:" + ",".join(f"{{x:.2f}}" for x in search_ms))
    a.quit()
    return False

app.connect("activate", lambda a: GLib.idle_add(run_ops, a))
app.run(None)
"""
        r_ops = subprocess.run([sys.executable, "-c", ops_script], env=env, capture_output=True, text=True, timeout=30)
        water_ms, period_ms, search_ms = [], [], []
        for line in r_ops.stdout.splitlines():
            if line.startswith("WATER_MS:"):
                water_ms = [float(x) for x in line.split(":", 1)[1].split(",")]
            elif line.startswith("PERIOD_MS:"):
                period_ms = [float(x) for x in line.split(":", 1)[1].split(",")]
            elif line.startswith("SEARCH_MS:"):
                search_ms = [float(x) for x in line.split(":", 1)[1].split(",")]

        print("=== RESULTADOS DE BENCHMARK ===")
        print(f"Sistema: {platform.platform()}")
        print(f"Python: {platform.python_version()}")
        print("Amostra: 3 anos (~10.950 registros diários de estudo/água/refeição/descanso + 1.000 notas)")
        print(f"Abertura até painel utilizável (mediana de 5): {statistics.median(open_times_ms):.1f} ms (meta <= 2000 ms)")
        print(f"Registrar água + atualizar painel (p95 de 30): {p95(water_ms):.1f} ms (meta <= 150 ms)")
        print(f"Trocar período dos mapas (p95 de 30): {p95(period_ms):.1f} ms (meta <= 300 ms)")
        print(f"Buscar em 1.000 notas (p95 de 30): {p95(search_ms):.1f} ms (meta <= 300 ms)")
        return 0
    finally:
        broadway.terminate()
        try:
            broadway.wait(timeout=3)
        except subprocess.TimeoutExpired:
            broadway.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
