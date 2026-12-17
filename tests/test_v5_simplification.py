"""Testes abrangentes para Progress v5 (Simplificação após os testes de uso)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress import SUPPORTED_SCHEMA_VERSION
from progress.constants import MASK_EVERY_DAY, MASK_MON_FRI
from progress.domain.dates import parse_positive_int_br, utc_now_iso
from progress.domain.progress_calc import compute_workout_weekly_compliance
from progress.services.container import AppContainer
from progress.storage.db import DatabaseManager
from progress.storage.migrations import MIGRATIONS, run_migrations


def _run_broadway(script_body: str, port: int, display: str) -> str:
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
            timeout=45,
        )
        if res.returncode != 0:
            raise AssertionError(f"Broadway falhou ({res.returncode}):\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return res.stdout
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


class HydrationAndWorkoutsV5Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-v5-hw-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_positive_int_br_signature_and_validation(self) -> None:
        self.assertEqual(parse_positive_int_br("350"), 350)
        self.assertEqual(parse_positive_int_br("350", "Volume (ml)"), 350)
        self.assertEqual(parse_positive_int_br("1.350", "Volume (ml)"), 1350)
        for bad in ("", "   ", "0", "-50", "350,5", "abc"):
            with self.assertRaises(ValueError) as ctx:
                parse_positive_int_br(bad, "Volume (ml)")
            self.assertNotIn("positional argument", str(ctx.exception))

    def test_hydration_livre_shortcuts_undo_and_validation_broadway(self) -> None:
        today = self.c.routine.today()
        self.c.routine.set_area_goal("hydration", 2000, "ml", effective_from=today)
        self.c.body.log_water(1000, local_date=today)
        self.c.close()

        script = f"""
import sys, traceback, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp

app = ProgressGtkApp(profile_dir=Path({str(self.tmp)!r}))

def find_widgets(root, pred, out=None):
    if out is None:
        out = []
    if pred(root):
        out.append(root)
    ch = root.get_first_child()
    while ch is not None:
        find_widgets(ch, pred, out)
        ch = ch.get_next_sibling()
    return out

def on_activate(a):
    exit_code = 0
    try:
        win = a.window
        win.navigate_to("today")
        tv = win.today_view

        # Abrir diálogo Livre, testar entradas inválidas preservando texto
        livre_btn = next(b for b in find_widgets(tv, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Livre"))
        livre_btn.emit("clicked")
        dlg = next(w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible())
        entry = find_widgets(dlg, lambda w: isinstance(w, Gtk.Entry))[0]
        save_btn = next(b for b in find_widgets(dlg, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Registrar"))

        for bad_txt in ("", "0", "-25", "abc"):
            entry.set_text(bad_txt)
            save_btn.emit("clicked")
            assert dlg.get_visible(), f"Diálogo deveria permanecer aberto para {{bad_txt!r}}"
            assert entry.get_text() == bad_txt, f"Texto digitado alterado para {{bad_txt!r}}"
            errs = [l.get_text() for l in find_widgets(dlg, lambda w: isinstance(w, Gtk.Label)) if l.get_text()]
            assert not any("positional argument" in txt.lower() for txt in errs)
            assert any("volume" in txt.lower() or "inteiro" in txt.lower() for txt in errs)

        # Registrar 350 ml válidos
        entry.set_text("350")
        save_btn.emit("clicked")
        assert not dlg.get_visible()
        hyd_lbls = [l.get_text() for l in find_widgets(tv, lambda w: isinstance(w, Gtk.Label))]
        assert any("1.350" in txt for txt in hyd_lbls), f"Total 1.350 ml não exibido: {{hyd_lbls}}"
        undo_btn = next(b for b in find_widgets(win.feedback, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Desfazer"))
        assert undo_btn.get_visible()

        # Testar Desfazer -> volta para 1.000 ml
        undo_btn.emit("clicked")
        hyd_after = [l.get_text() for l in find_widgets(tv, lambda w: isinstance(w, Gtk.Label))]
        assert any("1.000 / 2.000 ml" in txt for txt in hyd_after), f"Esperado 1.000 / 2.000 ml em {{hyd_after}}"

        # Registrar 350 ml de novo para validar persistência após reabrir e testar atalhos +250 ml / +500 ml
        livre_btn2 = next(b for b in find_widgets(tv, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Livre"))
        livre_btn2.emit("clicked")
        dlg2 = next(w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible())
        find_widgets(dlg2, lambda w: isinstance(w, Gtk.Entry))[0].set_text("350")
        next(b for b in find_widgets(dlg2, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Registrar")).emit("clicked")

        assert any(b.get_label() == "+250 ml" for b in find_widgets(tv, lambda w: isinstance(w, Gtk.Button)))
        assert any(b.get_label() == "+500 ml" for b in find_widgets(tv, lambda w: isinstance(w, Gtk.Button)))
        print("HYDRATION_LIVRE_UI_OK", flush=True)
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
        out = _run_broadway(script, port=8120, display=":40")
        self.assertIn("HYDRATION_LIVRE_UI_OK", out)

        # Reabrir container e confirmar 1.350 ml persistidos
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)
        logs = self.c.body.list_water(today, today)
        self.assertEqual(sum(int(r["amount_ml"]) for r in logs), 1350)

    def test_workout_combined_cardio_dedup_rollover_4_cal_2_cardio_and_xp(self) -> None:
        # Semana segunda 2026-11-30 .. domingo 2026-12-06
        mon = date(2026, 11, 30)
        tue = date(2026, 12, 1)
        wed = date(2026, 12, 2)
        thu = date(2026, 12, 3)
        fri = date(2026, 12, 4)
        next_mon = date(2026, 12, 7)
        self.c.routine.set_workout_weekly_goal(3, 3, effective_from=mon)

        # Dia 1 (seg): Calistenia + Corrida => 1 dia ativo, 1 Calistenia, 1 Cardio
        self.c.body.toggle_workout_modality(mon, "calisthenics", True)
        self.c.body.toggle_workout_modality(mon, "running", True)
        # Dia 2 (ter): Corda + Bike no mesmo dia => conta no máximo 1 dia de Cardio
        self.c.body.toggle_workout_modality(tue, "rope", True)
        self.c.body.toggle_workout_modality(tue, "bike", True)
        # Dias 3, 4, 5 (qua, qui, sex): Calistenia (total 4 calistenia e 2 cardio na semana)
        self.c.body.toggle_workout_modality(wed, "calisthenics", True)
        self.c.body.toggle_workout_modality(thu, "calisthenics", True)
        self.c.body.toggle_workout_modality(fri, "calisthenics", True)

        ws = self.c.body.get_workout_week_summary(fri)
        self.assertEqual(ws["calisthenics_days"], 4)
        self.assertEqual(ws["cardio_days"], 2)
        self.assertEqual(ws["calisthenics_goal"], 3)
        self.assertEqual(ws["cardio_goal"], 3)
        # Excesso de calistenia NÃO compensa meta de cardio pendente
        comp = compute_workout_weekly_compliance(
            mon,
            date(2026, 12, 6),
            self.c.body.get_workout_marks_range(mon, date(2026, 12, 6)),
            lambda w: (3, 3, True),
            next_mon,
            include_today=False,
        )
        # 5.0 * min(4/3, 1) + 5.0 * min(2/3, 1) = 5.0 + 3.3333... = 8.3333... (~8,3/10)
        self.assertAlmostEqual(comp["score"], 8.3333, places=3)

        # XP máximo semanal de treino (3*10 + 2*10 = 50 XP, 4o dia de calistenia não dá XP extra)
        xp1, _ = self.c.game.compute_xp_and_level(today=date(2026, 12, 6))
        self.assertEqual(xp1.total_xp, 50)

        # Correção em data passada e troca/remoção recalculam indicadores e XP
        self.c.body.toggle_workout_modality(fri, "calisthenics", False)
        ws2 = self.c.body.get_workout_week_summary(fri)
        self.assertEqual(ws2["calisthenics_days"], 3)
        self.assertEqual(ws2["cardio_days"], 2)
        # Remover corrida de segunda -> cardio cai para 1
        self.c.body.toggle_workout_modality(mon, "running", False)
        ws3 = self.c.body.get_workout_week_summary(mon)
        self.assertEqual(ws3["cardio_days"], 1)
        xp2, _ = self.c.game.compute_xp_and_level(today=date(2026, 12, 6))
        self.assertEqual(xp2.total_xp, 40)

        # Virada de semana: segunda seguinte começa zerada 0/3 · 0/3
        ws_next = self.c.body.get_workout_week_summary(next_mon)
        self.assertEqual(ws_next["calisthenics_days"], 0)
        self.assertEqual(ws_next["cardio_days"], 0)

    def test_workout_selector_popover_ui_broadway(self) -> None:
        self.c.close()
        script = f"""
import sys, traceback, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp

app = ProgressGtkApp(profile_dir=Path({str(self.tmp)!r}))

def find_widgets(root, pred, out=None):
    if out is None:
        out = []
    if pred(root):
        out.append(root)
    ch = root.get_first_child()
    while ch is not None:
        find_widgets(ch, pred, out)
        ch = ch.get_next_sibling()
    return out

def on_activate(a):
    exit_code = 0
    try:
        win = a.window
        win.navigate_to("today")
        tv = win.today_view
        lbls = [l.get_text() for l in find_widgets(tv, lambda w: isinstance(w, Gtk.Label))]
        assert "Sem treino registrado" in lbls

        # Não deve existir Abrir nem Treino avulso
        btns = [b.get_label() for b in find_widgets(tv, lambda w: isinstance(w, Gtk.Button) and w.get_label())]
        assert "Treino avulso" not in btns
        assert "Abrir" not in btns

        menu_btn = next(
            w for w in find_widgets(tv, lambda w: isinstance(w, Gtk.MenuButton) and w.get_popover() is not None)
            if any(isinstance(l, Gtk.Label) and l.get_text() == "Sem treino registrado" for l in find_widgets(w, lambda x: isinstance(x, Gtk.Label)))
        )
        pop = menu_btn.get_popover()
        checks = find_widgets(pop.get_child(), lambda w: isinstance(w, Gtk.CheckButton))
        by_lbl = {{c.get_label(): c for c in checks}}
        assert set(by_lbl.keys()) == {{"Calistenia", "Corrida", "Corda", "Bike"}}

        by_lbl["Calistenia"].set_active(True)
        by_lbl["Corda"].set_active(True)
        lbls_after = [l.get_text() for l in find_widgets(tv, lambda w: isinstance(w, Gtk.Label))]
        assert any("Calistenia, Corda" in txt for txt in lbls_after)
        assert any("Calistenia 1/3 · Cardio 1/3" in txt for txt in lbls_after)

        # Desmarcar para corrigir -> retorna "Sem treino registrado"
        by_lbl["Calistenia"].set_active(False)
        by_lbl["Corda"].set_active(False)
        lbls_cleared = [l.get_text() for l in find_widgets(tv, lambda w: isinstance(w, Gtk.Label))]
        assert "Sem treino registrado" in lbls_cleared
        print("WORKOUT_SELECTOR_UI_OK", flush=True)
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
        out = _run_broadway(script, port=8121, display=":41")
        self.assertIn("WORKOUT_SELECTOR_UI_OK", out)


class EvolutionV5ChartsAndScoringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-v5-evol-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_workout_weekly_scoring_cut_weeks_partial_and_charts_data(self) -> None:
        # Semana completa anterior: 2026-11-23 .. 2026-11-29 (3 cal, 2 cardio => 8.33/10)
        prev_mon = date(2026, 11, 23)
        cur_mon = date(2026, 11, 30)
        today = date(2026, 12, 3)  # quinta
        self.c.routine.set_workout_weekly_goal(3, 3, effective_from=prev_mon)

        for d in (prev_mon, prev_mon + timedelta(days=2), prev_mon + timedelta(days=4)):
            self.c.body.toggle_workout_modality(d, "calisthenics", True)
        for d in (prev_mon + timedelta(days=1), prev_mon + timedelta(days=3)):
            self.c.body.toggle_workout_modality(d, "bike", True)

        # Recorte começando na quarta (corta semana anterior e termina na semana em andamento)
        cut_start = date(2026, 11, 25)
        rep_cut = self.c.game.get_evolution_report(cut_start, today, include_today=False, today=today)
        # Nenhuma semana completa avaliável no recorte -> nota semanal indefinida (None)
        self.assertIsNone(rep_cut["quadrants"]["workout"]["score"])
        self.assertTrue(any(w["cut_by_filter"] for w in rep_cut["quadrants"]["workout"]["weeks"]))

        # Recorte pegando semana completa + hoje com include_today=True (semana atual vira parcial)
        self.c.body.toggle_workout_modality(cur_mon, "calisthenics", True)
        rep_full = self.c.game.get_evolution_report(prev_mon, today, include_today=True, today=today)
        self.assertIsNotNone(rep_full["quadrants"]["workout"]["score"])
        self.assertEqual(rep_full["quadrants"]["workout"]["current_week"]["eval_state"], "partial")

        # Estudo por atividade, Hidratação e Alimentação para os 4 gráficos + persistência de XP ao reiniciar
        for name in ("Aula 1", "Aula 2", "Aula 3", "Aula 4", "Aula 5"):
            self.c.routine.create_activity(name)
        acts = {a["name"]: int(a["id"]) for a in self.c.routine.list_activities()}
        self.c.routine.set_area_goal("hydration", 2000, "ml", effective_from=prev_mon)
        self.c.routine.set_area_goal("nutrition", 3, "meals", effective_from=prev_mon)
        self.c.study.record_session(prev_mon, 50, activity_id=acts["Aula 1"], subject="Exercícios")
        self.c.study.record_session(prev_mon, 30, activity_id=acts["Aula 2"], subject="Escrita")
        self.c.body.log_water(1500, local_date=prev_mon)
        self.c.body.log_meal("Almoço", local_date=prev_mon)

        rep2 = self.c.game.get_evolution_report(prev_mon, today, include_today=True, today=today)
        study_row = next(r for r in rep2["quadrants"]["study"]["day_rows"] if r["date"] == prev_mon)
        self.assertEqual(dict(study_row["by_activity"]), {"Aula 1": 50, "Aula 2": 30})
        hyd_row = next(r for r in rep2["quadrants"]["hydration"]["day_rows"] if r["date"] == prev_mon)
        self.assertEqual(hyd_row["actual"], 1500)
        nut_row = next(r for r in rep2["quadrants"]["nutrition"]["day_rows"] if r["date"] == prev_mon)
        self.assertEqual(nut_row["actual"], 1)

        lvl1, _ = self.c.game.compute_xp_and_level(today=today)
        self.c.close()
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)
        lvl2, _ = self.c.game.compute_xp_and_level(today=today)
        self.assertEqual((lvl1.level, lvl1.total_xp), (lvl2.level, lvl2.total_xp))

    def test_evolution_charts_open_date_and_no_missions_skills_broadway(self) -> None:
        today = self.c.routine.today()
        yesterday = today - timedelta(days=1)
        for name in ("Aula 1", "Aula 2", "Aula 3", "Aula 4", "Aula 5"):
            self.c.routine.create_activity(name)
        acts = {a["name"]: int(a["id"]) for a in self.c.routine.list_activities()}
        self.c.study.record_session(yesterday, 50, activity_id=acts["Aula 1"])
        self.c.body.log_water(2000, local_date=yesterday)
        self.c.body.log_meal("Café", local_date=yesterday)
        monday = today - timedelta(days=today.weekday())
        self.c.routine.set_workout_weekly_goal(3, 2, effective_from=monday)
        self.c.body.toggle_workout_modality(yesterday, "calisthenics", True)
        self.c.body.toggle_workout_modality(today, "calisthenics", True)
        self.c.body.toggle_workout_modality(today, "bike", True)
        self.c.body.toggle_workout_modality(today, "running", True)
        self.c.close()

        script = f"""
import sys, traceback, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp
from progress.ui.widgets.charts import DailyBarChart, WorkoutWeeklyMatrixChart

app = ProgressGtkApp(profile_dir=Path({str(self.tmp)!r}))

def find_widgets(root, pred, out=None):
    if out is None:
        out = []
    if pred(root):
        out.append(root)
    ch = root.get_first_child()
    while ch is not None:
        find_widgets(ch, pred, out)
        ch = ch.get_next_sibling()
    return out

def on_activate(a):
    exit_code = 0
    try:
        win = a.window
        win.navigate_to("evolution")
        ev = win.evolution_view

        # Missões, Habilidades, Marcos e Detalhar composição por dia não existem
        all_lbls = [l.get_text() for l in find_widgets(ev, lambda w: isinstance(w, Gtk.Label))]
        assert "Cardio · 1 de 2 dias" in all_lbls
        assert any(t.startswith("Semana atual ·") for t in all_lbls)
        all_btns = [b.get_label() for b in find_widgets(ev, lambda w: isinstance(w, Gtk.Button) and w.get_label())]
        for forbidden in ("Missões diárias", "Habilidades", "Marcos pessoais", "Nova missão", "Nova habilidade", "+ Marco", "Detalhar composição por dia"):
            assert not any(forbidden in t for t in all_lbls + all_btns), f"Elemento retirado encontrado: {{forbidden}}"

        # Alternar Ver gráfico nos 4 quadrantes (Estudos, Treinos, Hidratação, Alimentação)
        for idx in range(4):
            ver_btns = find_widgets(ev, lambda w: isinstance(w, Gtk.Button) and w.get_label() in ("Ver gráfico", "Recolher gráfico", "Ver histórico", "Recolher histórico"))
            assert len(ver_btns) == 4
            ver_btns[idx].emit("clicked")
            if idx == 1:
                assert len(find_widgets(ev, lambda w: isinstance(w, WorkoutWeeklyMatrixChart))) == 1
                history_labels = [l.get_text() for l in find_widgets(ev, lambda w: isinstance(w, Gtk.Label))]
                assert "Histórico de treino" in history_labels
                assert any("Cardio · 0 de 2 dias" in t for t in history_labels)
                ev.include_today_chk.set_active(True)
                history_labels = [l.get_text() for l in find_widgets(ev, lambda w: isinstance(w, Gtk.Label))]
                assert any("|   Cardio · 1 de 2 dias" in t for t in history_labels)
                ev.include_today_chk.set_active(False)
            else:
                assert len(find_widgets(ev, lambda w: isinstance(w, DailyBarChart))) == 1

        # Testar Abrir data a partir do gráfico -> navega para Hoje naquela data
        charts = find_widgets(ev, lambda w: isinstance(w, DailyBarChart))
        assert len(charts) == 1
        charts[0].selected_idx = 0
        target_d = charts[0].rows[0]["date"]
        charts[0].open_btn.emit("clicked")
        assert win.current_page == "today"
        assert win.today_view.active_date == target_d
        print("EVOLUTION_4_CHARTS_UI_OK", flush=True)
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
        out = _run_broadway(script, port=8122, display=":42")
        self.assertIn("EVOLUTION_4_CHARTS_UI_OK", out)


class ActivitiesAnd8BlockGridV5Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-v5-act-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_activity_crud_rename_delete_with_replacement_and_pending(self) -> None:
        today = self.c.routine.today()
        acts_init = [a["name"] for a in self.c.routine.list_activities()]
        self.assertEqual(acts_init, [])
        self.c.routine.create_activity("Aula 1")

        # Duplicata e nome vazio bloqueados
        with self.assertRaises(ValueError):
            self.c.routine.create_activity("   ")
        with self.assertRaises(ValueError):
            self.c.routine.create_activity("Aula 1", allow_existing=False)

        # Criar Cálculo I, vincular em bloco + sessão histórica, renomear -> atualiza bloco e sessão
        calc_id = self.c.routine.create_activity("Cálculo I", allow_existing=False)
        bid = self.c.routine.create_block(
            title="",
            area="study",
            weekdays_mask=MASK_EVERY_DAY,
            start_minute=8 * 60,
            duration_minutes=50,
            activity_id=calc_id,
            default_detail="Integrais",
            effective_from=today,
        )
        sid = self.c.study.record_session(today, 50, block_id=bid, block_occurrence_date=today, activity_id=calc_id)
        self.c.routine.rename_activity(calc_id, "Cálculo IA")
        self.assertEqual(self.c.routine.list_blocks()[0]["title"], "Cálculo IA")
        self.assertEqual(self.c.study.list_sessions(today, today)[0]["activity_name"], "Cálculo IA")

        # Excluir deixando pendente (replacement=None): sai dos seletores, bloco vira pendente, sessão preservada
        info_del = self.c.routine.delete_activity(calc_id, replacement_activity_id=None)
        self.assertEqual(info_del["affected_blocks"], 1)
        self.assertFalse(info_del["hard_deleted"])  # arquivada para preservar histórico
        self.assertNotIn("Cálculo IA", [a["name"] for a in self.c.routine.list_activities()])
        self.assertIsNone(self.c.routine.list_blocks()[0]["activity_id"])
        self.assertEqual(self.c.study.list_sessions(today, today)[0]["id"], sid)

        # Criar e excluir atividade com substituição por Aula 1 sem sessões -> exclusão real + bloco substituído
        temp_id = self.c.routine.create_activity("Temporária", allow_existing=False)
        fso_id = self.c.routine.create_activity("Aula 1")
        bid2 = self.c.routine.create_block(
            title="",
            area="study",
            weekdays_mask=MASK_EVERY_DAY,
            start_minute=10 * 60,
            duration_minutes=50,
            activity_id=temp_id,
            effective_from=today,
        )
        info_rep = self.c.routine.delete_activity(temp_id, replacement_activity_id=fso_id)
        self.assertEqual(info_rep["affected_blocks"], 1)
        self.assertTrue(info_rep["hard_deleted"])
        b2 = next(b for b in self.c.routine.list_blocks() if int(b["id"]) == bid2)
        self.assertEqual(int(b2["activity_id"]), fso_id)

    def test_8_blocks_grid_totals_overlap_reapply_and_today_plan(self) -> None:
        today = self.c.routine.today()
        for name in ("Aula 1", "Aula 2", "Aula 3", "Aula 4", "Aula 5"):
            self.c.routine.create_activity(name)
        acts = {a["name"]: int(a["id"]) for a in self.c.routine.list_activities()}
        rows = [
            {"start_minute": 8 * 60, "end_minute": 8 * 60 + 50, "activity_id": acts["Aula 1"], "default_detail": "Exercícios"},
            {"start_minute": 9 * 60, "end_minute": 9 * 60 + 50, "activity_id": acts["Aula 1"], "default_detail": "Revisão"},
            {"start_minute": 10 * 60, "end_minute": 10 * 60 + 50, "activity_id": acts["Aula 1"], "default_detail": ""},
            {"start_minute": 11 * 60, "end_minute": 11 * 60 + 50, "activity_id": acts["Aula 1"], "default_detail": ""},
            {"start_minute": 13 * 60, "end_minute": 13 * 60 + 50, "activity_id": acts["Aula 2"], "default_detail": "Artigos"},
            {"start_minute": 14 * 60, "end_minute": 14 * 60 + 50, "activity_id": acts["Aula 2"], "default_detail": "Escrita"},
            {"start_minute": 15 * 60, "end_minute": 15 * 60 + 50, "activity_id": acts["Aula 2"], "default_detail": "Código"},
            {"start_minute": 16 * 60, "end_minute": 16 * 60 + 50, "activity_id": acts["Aula 3"], "default_detail": ""},
            {"start_minute": 19 * 60, "end_minute": 19 * 60 + 50, "activity_id": acts["Aula 4"], "default_detail": "Conversação"},
            {"start_minute": 20 * 60, "end_minute": 20 * 60 + 50, "activity_id": acts["Aula 5"], "default_detail": ""},
        ]
        v0 = self.c.routine.validate_study_blocks_grid(rows, break_minutes=10)
        self.assertTrue(v0["valid"])
        self.assertEqual(v0["total_focus_minutes"], 500)  # 8h20
        self.assertEqual(v0["total_break_minutes"], 100)   # 1h40

        # Alterar apenas o primeiro fim para 08:40 -> 490 min = 8h50 de foco
        rows_mod = [dict(r) for r in rows]
        rows_mod[0]["end_minute"] = 8 * 60 + 40
        v_mod = self.c.routine.validate_study_blocks_grid(rows_mod, break_minutes=10)
        self.assertTrue(v_mod["valid"])
        self.assertEqual(v_mod["total_focus_minutes"], 490)

        # Conflito considerando pausa: 08:00–08:55 + 10m pausa (09:05) sobrepõe 09:00
        rows_bad = [dict(r) for r in rows]
        rows_bad[0]["end_minute"] = 8 * 60 + 55
        v_bad = self.c.routine.validate_study_blocks_grid(rows_bad, break_minutes=10)
        self.assertFalse(v_bad["valid"])
        self.assertIn(0, v_bad["row_errors"])
        self.assertIn(1, v_bad["row_errors"])

        # Aplicar e reaplicar -> exatamente 10 blocos sem duplicação e meta em Hoje = 500 min (pausas fora da meta)
        res1 = self.c.routine.apply_study_blocks_grid(rows, weekdays_mask=MASK_EVERY_DAY, effective_from=today, break_minutes=10)
        self.assertEqual(len(res1["created_ids"]), 10)
        rows2 = [{**r, "existing_block_id": bid} for r, bid in zip(rows, res1["all_ids"])]
        self.c.routine.apply_study_blocks_grid(rows2, weekdays_mask=MASK_EVERY_DAY, effective_from=today, break_minutes=10)
        self.assertEqual(len(self.c.routine.list_blocks(include_paused=False, study_only=True)), 10)

        self.c.today.apply_day_study_plan(today, res1["all_ids"])
        ov = self.c.today.get_day_overview(today)
        self.assertEqual(ov["daily_study_summary"]["planned_focus_minutes"], 500)

    def test_activity_crud_and_8_block_grid_dialog_broadway(self) -> None:
        self.c.close()
        script = f"""
import sys, traceback, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp
from progress.ui.widgets.activity_selector import Time24hControl

app = ProgressGtkApp(profile_dir=Path({str(self.tmp)!r}))

def find_widgets(root, pred, out=None):
    if out is None:
        out = []
    if pred(root):
        out.append(root)
    ch = root.get_first_child()
    while ch is not None:
        find_widgets(ch, pred, out)
        ch = ch.get_next_sibling()
    return out

def on_activate(a):
    exit_code = 0
    try:
        win = a.window
        win.navigate_to("routine")
        rv = win.routine_view

        # Criar Cálculo I pela interface
        nova_act = next(b for b in find_widgets(rv, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Nova atividade"))
        nova_act.emit("clicked")
        dlg_act = next(w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible())
        find_widgets(dlg_act, lambda w: isinstance(w, Gtk.Entry))[0].set_text("Cálculo I")
        next(b for b in find_widgets(dlg_act, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Adicionar")).emit("clicked")
        assert any(a_row["name"] == "Cálculo I" for a_row in a.container.routine.list_activities())

        # Abrir diálogo Aplicar 10 blocos de estudo e conferir totais ao vivo + conflito + cancelar + aplicar
        rv.open_apply_10_blocks_dialog()
        dlg8 = next(w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible())
        lbls8 = [l.get_text() for l in find_widgets(dlg8, lambda w: isinstance(w, Gtk.Label))]
        assert any("9h de foco · 50min de pausas" in txt for txt in lbls8), f"Totais padrão ausentes: {{lbls8}}"

        # Alterar primeiro fim para 08:40 -> 8h50 de foco
        tctrls = find_widgets(dlg8, lambda w: isinstance(w, Time24hControl))
        assert len(tctrls) == 20  # 10 linhas x 2
        tctrls[1].min_spin.set_value(40)
        lbls8_mod = [l.get_text() for l in find_widgets(dlg8, lambda w: isinstance(w, Gtk.Label))]
        assert any("8h50 de foco" in txt for txt in lbls8_mod)

        # Conflito ao avançar fim da linha 1 para 08:55 (sobrepõe 08:50)
        tctrls[1].min_spin.set_value(55)
        err_rows = [l.get_text() for l in find_widgets(dlg8, lambda w: isinstance(w, Gtk.Label) and w.get_visible()) if "Sobrepõe" in l.get_text()]
        assert len(err_rows) >= 2

        # Cancelar descarta alterações
        next(b for b in find_widgets(dlg8, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Cancelar")).emit("clicked")
        assert len(a.container.routine.list_blocks()) == 0

        # Reabrir e Aplicar 10 blocos
        rv.open_apply_10_blocks_dialog()
        dlg8b = next(w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible())
        next(b for b in find_widgets(dlg8b, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Aplicar 10 blocos")).emit("clicked")
        assert len(a.container.routine.list_blocks()) == 10

        saved = a.container.routine.list_blocks()
        assert sum(b["focus_minutes"] for b in saved) == 540
        assert sorted(b["start_minute"] for b in saved if b["break_minutes"]) == [530, 865]
        rv.open_apply_10_blocks_dialog()
        existing = next(w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible())
        find_widgets(existing, lambda w: isinstance(w, Time24hControl))[1].min_spin.set_value(40)
        next(b for b in find_widgets(existing, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Carregar grade de exemplo")).emit("clicked")
        preview = next(w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible())
        assert find_widgets(preview, lambda w: isinstance(w, Time24hControl))[1].get_minute() == 530
        next(b for b in find_widgets(preview, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Cancelar")).emit("clicked")
        assert a.container.routine.list_blocks() == saved

        # Verificar se Cálculo I aparece no seletor da tela Hoje e ao excluir atividade ele some imediatamente
        win.navigate_to("today")
        acts_names = [r["name"] for r in a.container.routine.list_activities()]
        assert "Cálculo I" in acts_names
        calc_row = next(r for r in a.container.routine.list_activities() if r["name"] == "Cálculo I")
        rv._confirm_delete_activity(calc_row)
        dlg_del = next(w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible())
        next(b for b in find_widgets(dlg_del, lambda w: isinstance(w, Gtk.Button) and w.get_label() == "Excluir atividade")).emit("clicked")
        assert "Cálculo I" not in [r["name"] for r in a.container.routine.list_activities()]

        # Conferir exibição dos blocos com HH:MM–HH:MM
        win.navigate_to("routine")
        rv_lbls = [l.get_text() for l in find_widgets(rv, lambda w: isinstance(w, Gtk.Label))]
        assert any("07:55–08:50 ·" in txt for txt in rv_lbls)
        print("ACTIVITIES_8BLOCKS_UI_OK", flush=True)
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
        out = _run_broadway(script, port=8123, display=":43")
        self.assertIn("ACTIVITIES_8BLOCKS_UI_OK", out)


class MigrationV4ToV5AndNavTests(unittest.TestCase):
    def _create_v4_database(self, db_path: Path, past_d: date, today: date) -> None:
        db = DatabaseManager(db_path)
        try:
            run_migrations(db, migrations_override=MIGRATIONS[:4])
            now = utc_now_iso()
            with db.transaction() as conn:
                conn.execute("INSERT INTO activities(name, is_default, archived) VALUES ('Aula 1', 1, 0)")
                act_fso = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
                conn.execute(
                    "INSERT INTO study_sessions(local_date, duration_minutes, activity_id, subject, tz_name, idempotency_key, created_at_utc) VALUES (?,?,?,?,?,?,?)",
                    (past_d.isoformat(), 60, act_fso, "React", "America/Sao_Paulo", "v4-study-1", now),
                )
                # Cadernos legados + vínculo
                conn.execute("INSERT INTO notebooks(name, archived, position, created_at_utc) VALUES ('Obsidian Backup', 0, 0, ?)", (now,))
                nb_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
                conn.execute(
                    "INSERT INTO notes(title, body_markdown, notebook_id, paper_type, canvas_json, created_at_utc, updated_at_utc) VALUES ('Teorema', 'Texto', ?, 'grid', '{\"elements\":[]}', ?, ?)",
                    (nb_id, now, now),
                )
                # Bloco de treino planejado na rotina NÃO deve virar estudo nem marcação diária
                conn.execute(
                    "INSERT INTO routine_blocks(series_group_id, title, area, weekdays_mask, start_minute, duration_minutes, focus_minutes, break_minutes, counts_as_study, effective_from, created_at_utc) VALUES ('sg-wk','Treino Planejado','workout',?,?,45,45,0,0,?,?)",
                    (MASK_EVERY_DAY, 18 * 60, past_d.isoformat(), now),
                )
                # Treino realizado (completed), treino parcial (partial) e rascunho em andamento (in_progress)
                conn.execute(
                    "INSERT INTO workout_sessions(template_name_snapshot, modality, local_date, status, started_at_utc, ended_at_utc, tz_name, duration_minutes, notes) VALUES ('Calistenia','calisthenics',?,'completed',?,?,'America/Sao_Paulo',40,'Bom treino')",
                    (past_d.isoformat(), now, now),
                )
                conn.execute(
                    "INSERT INTO workout_sessions(template_name_snapshot, modality, local_date, status, started_at_utc, ended_at_utc, tz_name, duration_minutes, notes) VALUES ('Corda','jump_rope',?,'partial',?,?,'America/Sao_Paulo',15,'')",
                    (past_d.isoformat(), now, now),
                )
                conn.execute(
                    "INSERT INTO workout_sessions(template_name_snapshot, modality, local_date, status, started_at_utc, ended_at_utc, tz_name, duration_minutes, notes, custom_modality) VALUES ('Corrida Rascunho','mixed',?,'in_progress',?,?,'America/Sao_Paulo',0,'','Corrida')",
                    (today.isoformat(), now, now),
                )
                # Missão legada
                conn.execute(
                    "INSERT INTO missions(title, period_type, period_start, period_end, metric_type, target_value, archived, created_at_utc) VALUES ('Meta antiga','daily',?,?,'study_minutes',60,0,?)",
                    (past_d.isoformat(), past_d.isoformat(), now),
                )
        finally:
            db.close()

    def test_v4_to_v5_migration_archive_and_backup_restore_keeps_v5(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="progress-v4v5-"))
        c: AppContainer | None = None
        try:
            today = date.today()
            past_d = today - timedelta(days=2)
            db_path = tmp / "data" / "progress.db"
            self._create_v4_database(db_path, past_d, today)

            # Criar ZIP backup v4 antes de migrar
            prefs_path = tmp / "config" / "preferences.json"
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            prefs_path.write_text('{"timezone": "America/Sao_Paulo"}', encoding="utf-8")
            snap_db = tmp / "snap_v4.db"
            db_tmp = DatabaseManager(db_path)
            try:
                db_tmp.backup_to(snap_db)
            finally:
                db_tmp.close()
            manifest = {
                "format": "progress-backup-v1",
                "app_version": "0.4.0",
                "schema_version": 4,
                "created_at_utc": utc_now_iso(),
                "db_sha256": hashlib.sha256(snap_db.read_bytes()).hexdigest(),
                "prefs_sha256": hashlib.sha256(prefs_path.read_bytes()).hexdigest(),
            }
            v4_zip = tmp / "backup_v4.zip"
            with zipfile.ZipFile(v4_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(snap_db, arcname="progress.db")
                zf.write(prefs_path, arcname="preferences.json")
                zf.writestr("manifest.json", json.dumps(manifest))

            c = AppContainer(profile_dir=tmp, acquire_lock=True)
            self.assertEqual(c.db.get_schema_version(), SUPPORTED_SCHEMA_VERSION)
            self.assertTrue((tmp / "data" / "progress.pre_v4_backup.db").exists())
            arch_file = tmp / "data" / "archive" / "legacy_v5_archive.json"
            self.assertTrue(arch_file.exists())

            # Somente completed/partial viraram marcações diárias; in_progress NÃO; bloco planejado de treino NÃO virou estudo
            self.assertEqual(c.body.get_workout_marks_for_date(past_d), {"calisthenics", "rope"})
            self.assertEqual(c.body.get_workout_marks_for_date(today), set())
            study_blocks = c.routine.list_blocks(include_paused=True, study_only=True)
            self.assertEqual(len(study_blocks), 0)

            # Aula 1 existente foi reaproveitada (sem duplicar A1)
            act_names = [a["name"] for a in c.routine.list_activities()]
            self.assertIn("Aula 1", act_names)
            self.assertNotIn("A1", act_names)

            # Acervo preserva notas, treinos antigos, blocos e missões
            arch_json = json.loads(arch_file.read_text(encoding="utf-8"))
            self.assertEqual(len(arch_json["notebooks"]), 1)
            self.assertEqual(len(arch_json["notes"]), 1)
            self.assertEqual(len(arch_json["workout_sessions"]), 3)
            self.assertEqual(len(arch_json["missions"]), 1)

            # Sessões de estudo preservadas
            self.assertEqual(len(c.study.list_sessions(past_d, past_d)), 1)

            # Restaurar backup v4 em perfil limpo re-migra para v5 automaticamente
            c.close()
            c = None
            tmp_res = Path(tempfile.mkdtemp(prefix="progress-v4v5-res-"))
            c2: AppContainer | None = None
            try:
                c2 = AppContainer(profile_dir=tmp_res, acquire_lock=True)
                c2.backup.restore_backup(v4_zip)
                self.assertEqual(c2.db.get_schema_version(), SUPPORTED_SCHEMA_VERSION)
                self.assertEqual(c2.body.get_workout_marks_for_date(past_d), {"calisthenics", "rope"})
                self.assertTrue((tmp_res / "data" / "archive" / "legacy_v5_archive.json").exists())
            finally:
                if c2 is not None:
                    c2.close()
                shutil.rmtree(tmp_res, ignore_errors=True)
        finally:
            if c is not None:
                c.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_v5_navigation_order_dashboard_and_calendar_broadway(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="progress-v5-nav-"))
        try:
            script = f"""
import sys, traceback, gi
gi.require_version('Gtk', '4.0')
from pathlib import Path
from gi.repository import Gtk, GLib
from progress.app import ProgressGtkApp
from progress.services.demo_service import populate_demo_profile

app = ProgressGtkApp(profile_dir=Path({str(tmp)!r}))

def find_widgets(root, pred, out=None):
    if out is None:
        out = []
    if pred(root):
        out.append(root)
    ch = root.get_first_child()
    while ch is not None:
        find_widgets(ch, pred, out)
        ch = ch.get_next_sibling()
    return out

def on_activate(a):
    exit_code = 0
    try:
        win = a.window
        populate_demo_profile(a.container)
        assert list(win._nav_buttons.keys()) == ["dashboard", "today", "calendar", "evolution", "routine", "preferences"]
        for gone in ("workouts", "notes", "journal", "projects"):
            assert gone not in win.views
            win.navigate_to(gone)
            assert win.current_page == "today"

        win.navigate_to("dashboard")
        dash_lbls = [l.get_text() for l in find_widgets(win.dashboard_view, lambda w: isinstance(w, Gtk.Label))]
        assert "Estudo" in dash_lbls and "Treino" in dash_lbls

        win.navigate_to("calendar")
        target_d = a.container.routine.today()
        win.calendar_view.on_open_day_detail(target_d)
        dd_dlg = next(w for w in Gtk.Window.list_toplevels() if w is not win and w.get_visible())
        dd_lbls = [l.get_text() for l in find_widgets(dd_dlg, lambda w: isinstance(w, Gtk.Label))]
        assert any("Registros de" in txt for txt in dd_lbls)
        assert not any("Diário" in txt for txt in dd_lbls)
        dd_dlg.close()

        win._open_date_in_today(target_d)
        assert win.current_page == "today"
        assert win.today_view.active_date == target_d
        print("NAV_DASH_CAL_V5_OK", flush=True)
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
            out = _run_broadway(script, port=8124, display=":44")
            self.assertIn("NAV_DASH_CAL_V5_OK", out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
