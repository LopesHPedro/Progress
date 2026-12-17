"""Testes completos da rotina de 10 blocos diários (seg-sáb), metas dinâmicas, XP, calendário e integridade."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress.conky_status import get_conky_status
from progress.constants import DEFAULT_ACTIVITIES, DEFAULT_STUDY_10_BLOCK_SCHEDULE, MASK_EVERY_DAY, MASK_MON_SAT
from progress.domain.dates import format_weekdays_readable
from progress.domain.progress_calc import compute_area_xp, compute_heatmap_level
from progress.services.container import AppContainer
from progress.storage.db import DatabaseManager
from progress.storage.migrations import run_migrations
from progress.ui.views.today_view import classify_study_period


EXPECTED_SCHEDULE = [
    (475, "Aula 1", "morning"),
    (530, "Aula 1", "morning"),
    (610, "Aula 1", "morning"),
    (665, "Aula 1", "morning"),
    (810, "Aula 2", "afternoon"),
    (865, "Aula 2", "afternoon"),
    (945, "Aula 3", "afternoon"),
    (1000, "Aula 1", "afternoon"),
    (1140, "Aula 4", "evening"),
    (1190, "Aula 5", "evening"),
]


class TenBlocksRoutineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-10blocks-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_10_blocks_schedule_periods_mon_sat_and_weekly_totals(self) -> None:
        mon = date(2026, 12, 7)
        sun = mon + timedelta(days=6)

        res = self.c.routine.apply_10_study_blocks(effective_from=mon)
        self.assertEqual(len(res["created_ids"]), 10)
        self.assertEqual(format_weekdays_readable(MASK_MON_SAT), "Seg a sáb")

        # Verificar segunda-feira: 4 Manhã, 4 Tarde, 2 Noite = 10 blocos, 540 min (9h)
        ov_mon = self.c.today.get_day_overview(mon)
        blocks_mon = ov_mon["study_blocks"]
        self.assertEqual(len(blocks_mon), 10)
        self.assertEqual(ov_mon["daily_study_summary"]["total_blocks"], 10)
        self.assertEqual(ov_mon["daily_study_summary"]["planned_focus_minutes"], 540)

        period_counts = {"morning": 0, "afternoon": 0, "evening": 0}
        for blk, (exp_start, exp_act, exp_period) in zip(blocks_mon, EXPECTED_SCHEDULE):
            self.assertEqual(blk["start_minute"], exp_start)
            self.assertEqual(blk["planned_minutes"], 50 if exp_period == "evening" else 55)
            self.assertEqual(blk["break_minutes"], 25 if exp_start in (530, 865) else 0)
            self.assertEqual(blk["activity_name"], exp_act)
            p = classify_study_period(blk["start_minute"])
            self.assertEqual(p, exp_period)
            period_counts[p] += 1
        self.assertEqual(period_counts, {"morning": 4, "afternoon": 4, "evening": 2})

        # Domingo livre por padrão
        ov_sun = self.c.today.get_day_overview(sun)
        self.assertEqual(ov_sun["daily_study_summary"]["total_blocks"], 0)
        self.assertEqual(ov_sun["daily_study_summary"]["planned_focus_minutes"], 0)

        # Totais semanais no resumo típico: 60 blocos, 3240 min foco (54h), 300 min pausas (5h)
        weekly = self.c.routine.get_weekly_routine_summary(mon)
        self.assertEqual(sum(d["block_count"] for d in weekly), 60)
        self.assertEqual(sum(d["focus_minutes"] for d in weekly), 3240)
        self.assertEqual(sum(d["break_minutes"] for d in weekly), 300)
        self.assertEqual(weekly[6]["block_count"], 0)

    def test_suggested_template_creates_all_10_blocks_with_shared_activities(self) -> None:
        mon = date(2026, 12, 7)
        res = self.c.routine.apply_suggested_routine_template(effective_from=mon)
        self.assertEqual(res["blocks"], 10)

        ov_mon = self.c.today.get_day_overview(mon)
        self.assertEqual(len(ov_mon["study_blocks"]), 10)
        self.assertEqual(ov_mon["daily_study_summary"]["planned_focus_minutes"], 540)
        # Todas as 5 atividades padrão presentes
        acts = {a["name"] for a in self.c.routine.list_activities()}
        for name in DEFAULT_ACTIVITIES:
            self.assertIn(name, acts)

    def test_timer_breaks_only_after_m3_and_t2(self) -> None:
        mon = date(2026, 12, 7)
        self.c.routine.apply_10_study_blocks(effective_from=mon)
        blocks = self.c.today.get_day_overview(mon)["study_blocks"]
        for block in blocks:
            start = datetime(2026, 12, 7, tzinfo=timezone.utc) + timedelta(minutes=block["start_minute"])
            self.c.timer.start_focus(
                mode="countdown", local_date=mon, block_id=block["block_id"],
                block_occurrence_date=mon, activity_id=block["activity_id"],
                focus_minutes=block["planned_minutes"], break_minutes=block["break_minutes"], now_utc=start,
            )
            end = start + timedelta(minutes=block["planned_minutes"])
            event = self.c.timer.check_phase_transition(now_utc=end)
            self.assertEqual(event["break_ready"], block["start_minute"] in (530, 865))
            if event["break_ready"]:
                self.assertEqual(event["snapshot"]["clock_text"], "25:00")
                self.c.timer.reset(now_utc=end)
            else:
                self.assertEqual(event["snapshot"]["state"].phase, "idle")

    def test_dynamic_crud_beyond_10_blocks_timer_calendar_evolution_xp_and_conky(self) -> None:
        mon = date(2026, 12, 7)
        sun = mon + timedelta(days=6)
        self.c.routine.apply_10_study_blocks(effective_from=mon)

        # Adicionar 11o bloco personalizado -> meta sobe dinamicamente para 585 min
        acts = {a["name"]: int(a["id"]) for a in self.c.routine.list_activities()}
        extra_id = self.c.routine.create_block(
            title="Aula 5",
            area="study",
            weekdays_mask=MASK_MON_SAT,
            start_minute=21 * 60 + 15,
            duration_minutes=45,
            focus_minutes=45,
            break_minutes=5,
            activity_id=acts["Aula 5"],
            effective_from=mon,
        )
        self.assertEqual(self.c.today.get_day_overview(mon)["daily_study_summary"]["total_blocks"], 11)
        self.assertEqual(self.c.today.get_day_overview(mon)["daily_study_summary"]["planned_focus_minutes"], 585)

        # Editar horário e atividade do 11o bloco e depois excluí-lo -> volta para 10 blocos / 540 min
        self.c.routine.edit_block_series(
            extra_id,
            from_date=mon,
            title="Aula 5",
            area="study",
            weekdays_mask=MASK_MON_SAT,
            start_minute=21 * 60 + 30,
            duration_minutes=30,
            focus_minutes=30,
            break_minutes=5,
            activity_id=acts["Aula 5"],
        )
        self.assertEqual(self.c.today.get_day_overview(mon)["daily_study_summary"]["planned_focus_minutes"], 570)
        self.c.routine.delete_block(extra_id, from_date=mon)
        self.assertEqual(self.c.today.get_day_overview(mon)["daily_study_summary"]["total_blocks"], 10)
        self.assertEqual(self.c.today.get_day_overview(mon)["daily_study_summary"]["planned_focus_minutes"], 540)

        # Calendário: 10 blocos na segunda, 0 no domingo
        cal = self.c.calendar.get_agenda_for_range(mon, sun)
        self.assertEqual(sum(1 for it in cal["items_by_date"][mon] if it["kind"] == "block" and it["area"] == "study"), 10)
        self.assertEqual(sum(1 for it in cal["items_by_date"].get(sun, []) if it["kind"] == "block" and it["area"] == "study"), 0)

        # Temporizador + gravação de sessão em bloco
        ov_mon = self.c.today.get_day_overview(mon)
        first_blk = ov_mon["study_blocks"][0]
        t0 = datetime(2026, 12, 7, 11, 0, 0, tzinfo=timezone.utc)
        self.c.timer.start_focus(
            mode="countdown",
            local_date=mon,
            block_id=first_blk["block_id"],
            block_occurrence_date=mon,
            activity_id=first_blk["activity_id"],
            focus_minutes=55,
            break_minutes=0,
            now_utc=t0,
        )
        # Conky em execução mostra foco e meta X/10
        tz = ZoneInfo(self.c.routine.timezone_name())
        local_check = datetime(2026, 12, 7, 8, 10, 0, tzinfo=tz).astimezone(timezone.utc)
        st_run = get_conky_status(profile_dir=self.tmp, now_utc=t0 + timedelta(minutes=10))
        self.assertEqual(st_run["status"], "foco")
        self.assertEqual(st_run["task"], "Aula 1")

        event = self.c.timer.check_phase_transition(now_utc=t0 + timedelta(minutes=55))
        self.assertFalse(event["break_ready"])

        # Completar mais 4 blocos (total 5/10 = 275 min de foco)
        for blk in ov_mon["study_blocks"][1:5]:
            self.c.study.record_session(
                mon,
                blk["planned_minutes"],
                block_id=blk["block_id"],
                block_occurrence_date=mon,
                activity_id=blk["activity_id"],
            )
        st_idle = get_conky_status(profile_dir=self.tmp, now_utc=local_check)
        self.assertEqual(st_idle["meta"], "5/10")
        self.assertEqual(st_idle["pct"], 51)

        # Limiares exatos para 500 min (9h)
        self.assertEqual(compute_heatmap_level(124, 500), 0)
        self.assertEqual(compute_heatmap_level(125, 500), 1)
        self.assertEqual(compute_heatmap_level(250, 500), 2)
        self.assertEqual(compute_heatmap_level(375, 500), 3)
        self.assertEqual(compute_heatmap_level(500, 500), 4)
        self.assertEqual(compute_area_xp(250, 500), 10)
        self.assertEqual(compute_area_xp(500, 500), 20)

        # Evolução & streak com domingo livre preservado (seg cumprida 540/540, dom livre)
        self.c.routine.set_workout_weekly_goal(0, 0, effective_from=mon, enabled=False)
        for blk in ov_mon["study_blocks"][5:]:
            self.c.study.record_session(
                mon,
                blk["planned_minutes"],
                block_id=blk["block_id"],
                block_occurrence_date=mon,
                activity_id=blk["activity_id"],
            )
        check_day = mon + timedelta(days=7)
        rep = self.c.game.get_evolution_report(mon, check_day, include_today=False, today=check_day)
        mon_row = next(r for r in rep["quadrants"]["study"]["day_rows"] if r["date"] == mon)
        self.assertEqual(mon_row["actual"], 540)
        self.assertEqual(mon_row["goal"], 540)
        self.assertEqual(rep["quadrants"]["study"]["blocks_with_focus"], 10)
        lvl, _ = self.c.game.compute_xp_and_level(today=check_day)
        self.assertGreaterEqual(lvl.total_xp, 20)

        # Reiniciar app preserva tudo
        self.c.close()
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)
        ov_reopen = self.c.today.get_day_overview(mon)
        self.assertEqual(ov_reopen["daily_study_summary"]["completed_blocks"], 10)
        self.assertEqual(ov_reopen["daily_study_summary"]["effective_minutes"], 540)
        lvl_after, _ = self.c.game.compute_xp_and_level(today=check_day)
        self.assertEqual(lvl_after.total_xp, lvl.total_xp)

    def test_existing_db_preservation_and_non_retroactive_transition_to_10_blocks(self) -> None:
        # Simular banco legado com atividades antigas ('A1', 'A2', 'Aula 4', 'Aula 5') e rotina de 8 blocos no passado
        self.c.close()
        legacy_dir = Path(tempfile.mkdtemp(prefix="progress-legacy-10b-"))
        try:
            db_path = legacy_dir / "data" / "progress.db"
            db = DatabaseManager(db_path)
            run_migrations(db)
            with db.transaction() as conn:
                conn.execute("DELETE FROM activities")
                for nm in ("A2", "A1", "Aula 4", "Aula 5"):
                    conn.execute("INSERT INTO activities (name, is_default, archived) VALUES (?, 1, 0)", (nm,))
                conn.execute("INSERT OR REPLACE INTO preferences (key, value_json) VALUES ('default_activities_10blocks_seeded', 'true')")
            db.close()

            c_leg = AppContainer(profile_dir=legacy_dir, acquire_lock=True)
            try:
                # Atividades legadas preservadas, sem adicionar aulas automaticamente.
                act_names = [a["name"] for a in c_leg.routine.list_activities()]
                self.assertIn("A1", act_names)
                self.assertIn("A2", act_names)
                self.assertNotIn("Aula 3", act_names)
                self.assertNotIn("Aula 1", act_names)
                self.assertNotIn("Aula 2", act_names)

                today = date(2026, 12, 7)  # segunda
                yesterday_sat = today - timedelta(days=2)  # sábado
                past_mon = today - timedelta(days=7)

                # Rotina antiga de 8 blocos (400 min) ativa no passado + sessão registrada
                for sm in (8 * 60, 9 * 60, 10 * 60, 11 * 60, 13 * 60, 14 * 60, 19 * 60, 20 * 60):
                    c_leg.routine.create_block(
                        title="A1",
                        area="study",
                        weekdays_mask=MASK_EVERY_DAY,
                        start_minute=sm,
                        duration_minutes=50,
                        focus_minutes=50,
                        break_minutes=10,
                        effective_from=past_mon,
                    )
                c_leg.study.record_session(yesterday_sat, 400, subject="Rotina antiga 8 blocos")
                self.assertEqual(c_leg.today.get_day_overview(yesterday_sat)["study_planned_minutes"], 400)

                # Migrar rotina para 10 blocos a partir de today (não retroativo)
                c_leg.routine.apply_10_study_blocks(
                    weekdays_mask=MASK_MON_SAT,
                    effective_from=today,
                    replace_conflicts=True,
                )

                # Ontem/sábado passado permanece com meta de 400 min (100%, nível 4, 20 XP)
                ov_past = c_leg.today.get_day_overview(yesterday_sat)
                self.assertEqual(ov_past["study_planned_minutes"], 400)
                self.assertEqual(ov_past["study_actual_minutes"], 400)

                hm = c_leg.game.get_dashboard_heatmaps(window_end_date=today, today=today)
                flat_study = {ap.local_date: ap for col in hm["grids"]["study"] for ap in col}
                self.assertEqual(flat_study[yesterday_sat].goal, 400)
                self.assertEqual(flat_study[yesterday_sat].level, 4)
                self.assertEqual(flat_study[yesterday_sat].xp, 20)

                # Hoje (segunda) passa a ter 10 blocos = 540 min
                ov_today = c_leg.today.get_day_overview(today)
                self.assertEqual(ov_today["daily_study_summary"]["total_blocks"], 10)
                self.assertEqual(ov_today["daily_study_summary"]["planned_focus_minutes"], 540)
            finally:
                c_leg.close()
        finally:
            shutil.rmtree(legacy_dir, ignore_errors=True)
            # Reabrir self.c para tearDown limpo
            self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)


if __name__ == "__main__":
    unittest.main()
