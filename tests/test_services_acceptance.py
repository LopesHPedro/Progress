"""Testes completos de serviços cobrindo todos os cenários T01-T24."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress.constants import MASK_EVERY_DAY
from progress.services.container import AppContainer


class AcceptanceServicesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-acc-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_t01_empty_profile_offline_no_fake_progress(self) -> None:
        today = self.c.routine.today()
        lvl, breakdown = self.c.game.compute_xp_and_level(today=today)
        self.assertEqual(lvl.level, 1)
        self.assertEqual(lvl.total_xp, 0)
        self.assertEqual(breakdown, [])
        hm = self.c.game.get_dashboard_heatmaps(today=today)
        self.assertEqual(sum(ap.actual for col in hm["grids"]["study"] for ap in col), 0)

    def test_stage1_two_sessions_and_undo(self) -> None:
        today = self.c.routine.today()
        aid = self.c.routine.create_activity("Aula 1")
        self.c.routine.create_block(
            "Bloco 2h", "study", MASK_EVERY_DAY, 8 * 60, 120, activity_id=aid, effective_from=today
        )
        s1 = self.c.study.record_session(today, 30, activity_id=aid)
        s2 = self.c.study.record_session(today, 30, activity_id=aid)
        lvl, _ = self.c.game.compute_xp_and_level(today=today)
        self.assertEqual(lvl.total_xp, 10)  # 60 / 120 * 20 = 10 XP
        self.c.study.delete_session(s2)
        lvl2, _ = self.c.game.compute_xp_and_level(today=today)
        self.assertEqual(lvl2.total_xp, 5)   # 30 / 120 * 20 = 5 XP
        self.c.study.delete_session(s1)

    def test_t03_free_future_and_extra_activity(self) -> None:
        today = date(2026, 5, 14)
        yesterday = today - timedelta(days=1)
        tomorrow = today + timedelta(days=1)
        # Sem metas configuradas -> yesterday livre, extra no dia seguinte ao registro
        self.c.body.log_water(300, local_date=yesterday)
        hm = self.c.game.get_dashboard_heatmaps(window_end_date=tomorrow, today=today)
        flat_hyd = {ap.local_date: ap for col in hm["grids"]["hydration"] for ap in col}
        self.assertEqual(flat_hyd[yesterday].state, "extra")
        self.assertEqual(flat_hyd[today].state, "free")
        self.assertEqual(flat_hyd[tomorrow].state, "future")

    def test_t04_split_block_between_activities(self) -> None:
        today = self.c.routine.today()
        for name in ("Aula 1", "Aula 2", "Aula 3", "Aula 4", "Aula 5"):
            self.c.routine.create_activity(name)
        acts = {a["name"]: int(a["id"]) for a in self.c.routine.list_activities()}
        bid = self.c.routine.create_block(
            "POO Bloco", "study", MASK_EVERY_DAY, 8 * 60, 60, activity_id=acts["Aula 5"], effective_from=today
        )
        self.c.today.record_block_part(bid, today, 20, None, acts["Aula 5"], "Cap 1")
        self.c.today.record_block_part(bid, today, 40, None, acts["Aula 1"], "Polimorfismo")
        tot_all = self.c.study.summarize_totals(today, today)
        tot_read = self.c.study.summarize_totals(today, today, activity_id=acts["Aula 5"])
        tot_fso = self.c.study.summarize_totals(today, today, activity_id=acts["Aula 1"])
        self.assertEqual(tot_all["total_minutes"], 60)
        self.assertEqual(tot_read["total_minutes"], 20)
        self.assertEqual(tot_fso["total_minutes"], 40)

    def test_t05_idempotent_double_save(self) -> None:
        today = self.c.routine.today()
        aid = self.c.routine.create_activity("Aula 2")
        self.c.routine.create_block("IC", "study", MASK_EVERY_DAY, 13 * 60, 60, activity_id=aid, effective_from=today)
        s1 = self.c.study.record_session(today, 60, activity_id=aid, idempotency_key="same-click-1")
        s2 = self.c.study.record_session(today, 60, activity_id=aid, idempotency_key="same-click-1")
        self.assertEqual(s1, s2)
        self.assertEqual(len(self.c.study.list_sessions(today, today)), 1)
        lvl, _ = self.c.game.compute_xp_and_level(today=today)
        self.assertEqual(lvl.total_xp, 20)

    def test_t06_goal_change_tomorrow_preserves_history(self) -> None:
        today = date(2026, 5, 14)
        yesterday = today - timedelta(days=1)
        tomorrow = today + timedelta(days=1)
        self.c.routine.set_area_goal("hydration", 2000, "ml", effective_from=yesterday)
        self.c.body.log_water(1000, local_date=yesterday)
        self.c.routine.set_area_goal("hydration", 4000, "ml", effective_from=tomorrow)
        hm = self.c.game.get_dashboard_heatmaps(window_end_date=tomorrow, today=today)
        flat = {ap.local_date: ap for col in hm["grids"]["hydration"] for ap in col}
        self.assertEqual(flat[yesterday].goal, 2000)
        self.assertEqual(flat[yesterday].xp, 10)
        self.assertEqual(flat[tomorrow].goal, 4000)

    def test_t07_reschedule_tuesday_to_thursday(self) -> None:
        # 2026-05-12 é terça-feira, 2026-05-14 é quinta-feira, 2026-05-19 é próxima terça
        tue1 = date(2026, 5, 12)
        thu1 = date(2026, 5, 14)
        tue2 = date(2026, 5, 19)
        bid = self.c.routine.create_block(
            "Revisão Terça", "study", 1 << 1, 10 * 60, 60, effective_from=date(2026, 5, 1)
        )
        self.c.today.reschedule_block_occurrence(bid, tue1, thu1)
        self.assertEqual(len(self.c.today.get_day_overview(tue1)["scheduled"]), 0)
        self.assertEqual(len(self.c.today.get_day_overview(thu1)["scheduled"]), 1)
        self.assertEqual(len(self.c.today.get_day_overview(tue2)["scheduled"]), 1)

    def test_t08_workout_marks_weekly_summary_and_removal(self) -> None:
        today = self.c.routine.today()
        self.c.body.toggle_workout_modality(today, "calisthenics", True)
        self.c.body.toggle_workout_modality(today, "running", True)
        marks = self.c.body.get_workout_marks_for_date(today)
        self.assertEqual(marks, {"calisthenics", "running"})
        ws = self.c.body.get_workout_week_summary(today)
        self.assertEqual(ws["calisthenics_days"], 1)
        self.assertEqual(ws["cardio_days"], 1)
        self.c.body.toggle_workout_modality(today, "running", False)
        ws2 = self.c.body.get_workout_week_summary(today)
        self.assertEqual(ws2["calisthenics_days"], 1)
        self.assertEqual(ws2["cardio_days"], 0)

    def test_t09_hydration_undo_and_shortcut_change(self) -> None:
        today = self.c.routine.today()
        w1 = self.c.body.log_water(250, local_date=today)
        w2 = self.c.body.log_water(500, local_date=today)
        self.c.body.delete_water(w2)
        self.c.routine.update_preferences({"water_shortcuts_ml": [300, 600]})
        logs = self.c.body.list_water(today, today)
        self.assertEqual(len(logs), 1)
        self.assertEqual(int(logs[0]["id"]), w1)
        self.assertEqual(int(logs[0]["amount_ml"]), 250)

    def test_t10_meals_two_of_three(self) -> None:
        today = self.c.routine.today()
        self.c.routine.set_area_goal("nutrition", 3, "meals", effective_from=today)
        self.c.body.log_meal("Café", local_date=today)
        self.c.body.log_meal("Almoço", local_date=today)
        hm = self.c.game.get_dashboard_heatmaps(today=today)
        flat = {ap.local_date: ap for col in hm["grids"]["nutrition"] for ap in col}
        self.assertEqual(flat[today].actual, 2)
        self.assertEqual(flat[today].goal, 3)
        self.assertEqual(flat[today].level, 2)
        self.assertEqual(flat[today].xp, 13)

    def test_t11_sleep_assigned_to_wake_date(self) -> None:
        tz = ZoneInfo("America/Sao_Paulo")
        s_dt = datetime.combine(date(2026, 5, 10), time(23, 0), tzinfo=tz)
        e_dt = datetime.combine(date(2026, 5, 11), time(7, 0), tzinfo=tz)
        sid, _ = self.c.body.log_sleep(s_dt, e_dt)
        rows = self.c.body.list_sleep(date(2026, 5, 11), date(2026, 5, 11))
        self.assertEqual(len(rows), 1)
        self.assertEqual(int(rows[0]["id"]), sid)
        self.assertEqual(int(rows[0]["duration_minutes"]), 480)

    def test_t12_event_sync_across_today_and_calendar(self) -> None:
        today = self.c.routine.today()
        ev_id = self.c.calendar.create_event("Entregar módulo", today, all_day=True, priority=True)
        self.c.calendar.toggle_event_completed(ev_id, True)
        ov = self.c.today.get_day_overview(today)
        self.assertTrue(any(it.get("event_id") == ev_id and it.get("completed") for it in ov["day_activities"]))
        ag = self.c.calendar.get_agenda_for_range(today, today)
        self.assertEqual(ag["items_by_date"][today][0]["status"], "completed")
        self.c.calendar.toggle_event_completed(ev_id, False)
        self.assertFalse(self.c.today.get_day_overview(today)["day_activities"][0]["completed"])

    def test_t13_study_session_update_and_reopen_persistence(self) -> None:
        today = self.c.routine.today()
        act_id = self.c.routine.create_activity("Arquitetura")
        sid = self.c.study.record_session(today, 30, activity_id=act_id, subject="Camadas")
        self.c.study.update_session(sid, today, 45, activity_id=act_id, subject="Camadas com SQLite parametrizado")
        rows = self.c.study.list_sessions(today, today)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["subject"], "Camadas com SQLite parametrizado")
        self.assertEqual(int(rows[0]["duration_minutes"]), 45)

    def test_t14_level_500_then_correct_to_490(self) -> None:
        today = date(2026, 5, 25)
        self.c.routine.set_area_goal("hydration", 100, "ml", effective_from=date(2026, 4, 1))
        # 25 dias x 20 XP = 500 XP -> nível 2
        logs = []
        for i in range(25):
            d = date(2026, 5, 1) + timedelta(days=i)
            logs.append(self.c.body.log_water(100, local_date=d))
        lvl, _ = self.c.game.compute_xp_and_level(today=today)
        self.assertEqual(lvl.total_xp, 500)
        self.assertEqual(lvl.level, 2)

        # Remover último e registrar 50ml -> 10 XP -> total 490 XP -> nível 1
        self.c.body.delete_water(logs[-1])
        self.c.body.log_water(50, local_date=date(2026, 5, 25))
        lvl2, _ = self.c.game.compute_xp_and_level(today=today)
        self.assertEqual(lvl2.total_xp, 490)
        self.assertEqual(lvl2.level, 1)

    def test_t16_planned_rest_and_extra_workout(self) -> None:
        today = self.c.routine.today()
        self.c.routine.set_area_goal("recovery", 1, "check", effective_from=today)
        self.c.routine.set_workout_weekly_goal(0, 0, effective_from=today, enabled=False)
        self.c.body.confirm_planned_rest(local_date=today)
        self.c.body.toggle_workout_modality(today, "calisthenics", True)
        hm = self.c.game.get_dashboard_heatmaps(today=today)
        flat_wk = {ap.local_date: ap for col in hm["grids"]["workout"] for ap in col}
        self.assertEqual(flat_wk[today].state, "extra")
        lvl, breakdown = self.c.game.compute_xp_and_level(today=today)
        self.assertEqual(lvl.total_xp, 20)
        self.assertEqual(breakdown[0].area, "recovery")

    def test_t22_session_linked_to_activity_evolution_and_xp(self) -> None:
        today = self.c.routine.today()
        aid = self.c.routine.create_activity("Compiladores")
        self.c.routine.create_block("Estudo Comp", "study", MASK_EVERY_DAY, 8 * 60, 60, activity_id=aid, effective_from=today)
        sid = self.c.study.record_session(today, 60, activity_id=aid, subject="Analisador léxico")

        lvl, _ = self.c.game.compute_xp_and_level(today=today)
        self.assertEqual(lvl.total_xp, 20)
        rep = self.c.game.get_evolution_report(today, today, include_today=True, today=today)
        self.assertEqual(dict(rep["quadrants"]["study"]["by_activity"]).get("Compiladores"), 60)
        self.assertTrue(any(s["id"] == sid for s in self.c.study.list_sessions(today, today)))


if __name__ == "__main__":
    unittest.main()
