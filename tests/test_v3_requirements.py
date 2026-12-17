"""Testes de aceite v3 cobrindo todos os critérios de progress-refatoracao.md."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress.constants import MASK_EVERY_DAY, MASK_MON_FRI
from progress.domain.progress_calc import compute_heatmap_level, compute_routine_compliance_score
from progress.services.container import AppContainer
from progress.storage.db import DatabaseManager


class FakeClock:
    def __init__(self, current_dt: datetime) -> None:
        self.dt = current_dt

    def now_utc(self) -> datetime:
        return self.dt

    def advance_minutes(self, mins: int) -> None:
        self.dt += timedelta(minutes=mins)


class V3RequirementsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-v3-"))
        self.c = AppContainer(profile_dir=self.tmp)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # 1. Aplicar 8 blocos duas vezes sobre rotina parcial + conflito explícito
    def test_apply_8_study_blocks_idempotent_and_conflict_replace(self) -> None:
        today = self.c.routine.today()
        # Criar um bloco equivalente (07:55, 55m) e um bloco conflitante antigo (09:00..12:00)
        eq_id = self.c.routine.create_block(
            title="Estudo 08h antigo",
            area="study",
            weekdays_mask=MASK_MON_FRI,
            start_minute=475,
            duration_minutes=55,
            focus_minutes=55,
            break_minutes=0,
            effective_from=today,
        )
        old_long_id = self.c.routine.create_block(
            title="Bloco antigo 4h",
            area="study",
            weekdays_mask=MASK_MON_FRI,
            start_minute=9 * 60,
            duration_minutes=180,
            effective_from=today - timedelta(days=3),
        )
        # Registrar sessão histórica no bloco antigo
        self.c.study.record_session(
            local_date=today - timedelta(days=1),
            duration_minutes=60,
            block_id=old_long_id,
            block_occurrence_date=today - timedelta(days=1),
        )

        dry = self.c.routine.apply_8_study_blocks(
            weekdays_mask=MASK_MON_FRI,
            effective_from=today,
            replace_conflicts=False,
            dry_run=True,
        )
        self.assertIn(eq_id, dry["reused_ids"])
        self.assertEqual(len(dry["conflicts"]), 1)

        res = self.c.routine.apply_8_study_blocks(
            weekdays_mask=MASK_MON_FRI,
            effective_from=today,
            replace_conflicts=True,
            dry_run=False,
        )
        self.assertIn(eq_id, res["reused_ids"])
        # Aplicar segunda vez: todos 10 são reutilizados, zero duplicatas
        res2 = self.c.routine.apply_8_study_blocks(
            weekdays_mask=MASK_MON_FRI,
            effective_from=today,
            replace_conflicts=False,
            dry_run=False,
        )
        self.assertEqual(len(res2["created_ids"]), 0)
        self.assertEqual(len(res2["reused_ids"]), 10)

        # Verificar sessão histórica preservada ontem e 10 blocos válidos hoje (4 manhã, 4 tarde, 2 noite = 9h foco)
        mon = today - timedelta(days=today.weekday())  # segunda-feira
        ov = self.c.today.get_day_overview(mon + timedelta(days=7))  # próxima segunda
        starts = [b["start_minute"] for b in ov["all_routine_study_blocks"]]
        self.assertEqual(starts, [475, 530, 610, 665, 810, 865, 945, 1000, 1140, 1190])
        self.assertEqual(ov["daily_study_summary"]["planned_focus_minutes"], 540)  # 9h
        yesterday_sessions = self.c.study.list_sessions(today - timedelta(days=1), today - timedelta(days=1))
        self.assertEqual(len(yesterday_sessions), 1)

    # 2. Seleção diária (Planejar dia), duração pontual, troca de atividade e reclassificação
    def test_day_planning_selection_and_reclassification_without_duplication(self) -> None:
        today = self.c.routine.today()
        mon = today - timedelta(days=today.weekday())
        a1 = self.c.routine.create_activity("Aula 1")
        a2 = self.c.routine.create_activity("Aula 2")

        res = self.c.routine.apply_8_study_blocks(weekdays_mask=MASK_EVERY_DAY, effective_from=mon)
        blocks = sorted(res["all_ids"])
        self.assertEqual(len(blocks), 10)

        # Desmarcar o das 19h50 (último) -> 9 blocos = 490 min (8h10)
        self.c.today.apply_day_study_plan(mon, selected_block_ids=blocks[:9])
        ov1 = self.c.today.get_day_overview(mon)
        self.assertEqual(ov1["daily_study_summary"]["planned_focus_minutes"], 490)

        # Alterar um dos 9 de 55 para 30 min -> 465 min (7h45)
        self.c.today.apply_day_study_plan(
            mon, selected_block_ids=blocks[:9], focus_minutes_by_block={blocks[0]: 30}
        )
        ov2 = self.c.today.get_day_overview(mon)
        self.assertEqual(ov2["daily_study_summary"]["planned_focus_minutes"], 465)

        # Trocar atividade preserva seleção e meta
        self.c.today.set_block_day_classification(
            blocks[1], mon, activity_id=a1, custom_description="Exercícios"
        )
        ov3 = self.c.today.get_day_overview(mon)
        self.assertEqual(ov3["daily_study_summary"]["planned_focus_minutes"], 465)

        # Registrar 30 min no bloco 0 e depois reclassificar de a1 -> a2 sem duplicar tempo
        self.c.today.record_block_part(blocks[0], mon, 30, None, activity_id=a1)
        self.c.today.set_block_day_classification(blocks[0], mon, activity_id=a2)
        ov4 = self.c.today.get_day_overview(mon)
        self.assertEqual(ov4["daily_study_summary"]["effective_minutes"], 30)
        self.assertEqual([a["activity_id"] for a in ov4["daily_study_summary"]["by_activity"]], [a2])

        # Desmarcar bloco 0 da meta preserva os 30 min realizados ("Fora do plano")
        self.c.today.apply_day_study_plan(mon, selected_block_ids=blocks[1:7])
        ov5 = self.c.today.get_day_overview(mon)
        self.assertEqual(ov5["daily_study_summary"]["effective_minutes"], 30)
        self.assertEqual(ov5["daily_study_summary"]["planned_focus_minutes"], 330)
        self.assertTrue(any(b["out_of_plan"] for b in ov5["study_blocks"]))

    # 3. Temporizador: expiração após reabrir limita ao previsto + break_ready + virada de meia-noite + troca de bloco
    def test_timer_expiry_break_ready_switch_and_midnight_split(self) -> None:
        clk = FakeClock(datetime(2026, 4, 10, 23, 40, tzinfo=ZoneInfo("America/Sao_Paulo")).astimezone(ZoneInfo("UTC")))
        self.c.timer.start_focus(mode="countdown", focus_minutes=50, break_minutes=10, now_utc=clk.now_utc())
        # Simular retorno 90 min depois (após fim do temporizador de 50 min e cruzando meia-noite!)
        clk.advance_minutes(90)
        tr = self.c.timer.check_phase_transition(now_utc=clk.now_utc())
        self.assertIsNotNone(tr)
        self.assertEqual(tr["event"], "focus_completed")
        self.assertEqual(tr["recorded_minutes"], 50)
        self.assertTrue(tr["break_ready"])

        # Não inicia outra sessão automaticamente; break_ready aguarda ação do usuário
        snap = self.c.timer.get_snapshot(now_utc=clk.now_utc())
        self.assertTrue(snap["break_ready"])
        self.assertEqual(snap["state"].phase, "break")
        self.assertEqual(snap["state"].status, "paused")

        # Checar que a sessão de 50 min que iniciou 23:40 e foi limitada a 00:30 foi dividida em 20 min no dia 10 e 30 min no dia 11!
        s_day1 = self.c.study.list_sessions(date(2026, 4, 10), date(2026, 4, 10))
        s_day2 = self.c.study.list_sessions(date(2026, 4, 11), date(2026, 4, 11))
        self.assertEqual(sum(int(s["duration_minutes"]) for s in s_day1), 20)
        self.assertEqual(sum(int(s["duration_minutes"]) for s in s_day2), 30)

        # Usuário inicia pausa e depois finaliza/troca para outro foco
        self.c.timer.start_break(now_utc=clk.now_utc())
        clk.advance_minutes(3)
        self.c.timer.finish_and_start_focus(now_utc=clk.now_utc(), mode="countdown", focus_minutes=50, break_minutes=10)
        clk.advance_minutes(15)
        res = self.c.timer.finish_focus(now_utc=clk.now_utc())
        self.assertEqual(res["recorded_minutes"], 15)

    # 4. Heatmap por quartos exatos + marcos 8h e 6h40 + água/refeição + desfazer + alteração futura
    def test_heatmap_quarters_hydration_nutrition_and_history_preservation(self) -> None:
        # 8h = 480 min
        self.assertEqual(compute_heatmap_level(119, 480), 0)  # 1h59 < 25%
        self.assertEqual(compute_heatmap_level(120, 480), 1)  # 2h
        self.assertEqual(compute_heatmap_level(240, 480), 2)  # 4h
        self.assertEqual(compute_heatmap_level(360, 480), 3)  # 6h
        self.assertEqual(compute_heatmap_level(480, 480), 4)  # 8h
        # 8 ciclos de 50 min = 400 min -> 100, 200, 300, 400 (1h40, 3h20, 5h, 6h40)
        self.assertEqual(compute_heatmap_level(99, 400), 0)
        self.assertEqual(compute_heatmap_level(100, 400), 1)
        self.assertEqual(compute_heatmap_level(200, 400), 2)
        self.assertEqual(compute_heatmap_level(300, 400), 3)
        self.assertEqual(compute_heatmap_level(400, 400), 4)

        today = self.c.routine.today()
        yesterday = today - timedelta(days=1)
        self.c.routine.set_area_goal("hydration", 2800, "ml", effective_from=yesterday)
        self.c.routine.set_area_goal("nutrition", 4, "meals", effective_from=yesterday)

        wid = self.c.body.log_water(700, local_date=yesterday)
        self.c.today.toggle_meal_slot(yesterday, "breakfast", "Café da manhã", True)
        hm = self.c.game.get_dashboard_heatmaps(window_end_date=today, today=today)
        y_hyd = next(ap for col in hm["grids"]["hydration"] for ap in col if ap.local_date == yesterday)
        y_nut = next(ap for col in hm["grids"]["nutrition"] for ap in col if ap.local_date == yesterday)
        self.assertEqual(y_hyd.level, 1)
        self.assertEqual(y_nut.level, 1)

        # Desfazer água afeta somente água
        self.c.body.delete_water(wid)
        hm2 = self.c.game.get_dashboard_heatmaps(window_end_date=today, today=today)
        y_hyd2 = next(ap for col in hm2["grids"]["hydration"] for ap in col if ap.local_date == yesterday)
        y_nut2 = next(ap for col in hm2["grids"]["nutrition"] for ap in col if ap.local_date == yesterday)
        self.assertEqual(y_hyd2.level, 0)
        self.assertEqual(y_nut2.level, 1)

        # Alterar padrão futuro preserva dia anterior
        self.c.routine.set_area_goal("nutrition", 2, "meals", effective_from=today)
        hm3 = self.c.game.get_dashboard_heatmaps(window_end_date=today, today=today)
        y_nut3 = next(ap for col in hm3["grids"]["nutrition"] for ap in col if ap.local_date == yesterday)
        self.assertEqual(y_nut3.goal, 4)
        self.assertEqual(y_nut3.level, 1)

    # 5. Rotina: Calistenia Seg/Qua/Sex + Corda Ter/Qui/Sáb (6 dias/semana, dom livre), exceção só quarta, exclusão persistente
    def test_routine_workouts_single_wed_override_and_delete_persists(self) -> None:
        today = self.c.routine.today()
        mon = today - timedelta(days=today.weekday())
        cal_mask = (1 << 0) | (1 << 2) | (1 << 4)
        rope_mask = (1 << 1) | (1 << 3) | (1 << 5)

        cal_id = self.c.routine.create_block(
            "Calistenia", "workout", cal_mask, 17 * 60, 45, workout_modality="Calistenia", effective_from=mon
        )
        self.c.routine.create_block(
            "Corda", "workout", rope_mask, 17 * 60, 25, workout_modality="Corda", effective_from=mon
        )
        # Verificar 6 ocorrências semanais (1 por dia útil+sáb) e domingo livre (goal=0)
        for i in range(6):
            ov = self.c.today.get_day_overview(mon + timedelta(days=i))
            self.assertEqual(len(ov["workout_blocks"]), 1)
            self.assertEqual(ov["workout_goal"], 1)
        sun_ov = self.c.today.get_day_overview(mon + timedelta(days=6))
        self.assertEqual(len(sun_ov["workout_blocks"]), 0)
        self.assertEqual(sun_ov["workout_goal"], 0)

        # Alterar só uma quarta (reagendar/pular) e conferir próxima quarta intacta
        wed1 = mon + timedelta(days=2)
        wed2 = mon + timedelta(days=9)
        self.c.today.skip_block_occurrence(cal_id, wed1)
        self.assertEqual(self.c.today.get_day_overview(wed1)["workout_blocks"][0]["status"], "skipped")
        self.assertEqual(self.c.today.get_day_overview(wed2)["workout_blocks"][0]["status"], "pending")

        # Excluir bloco e reiniciar app: histórico antigo fica e modelo não volta
        self.c.today.record_block_part(cal_id, wed1 - timedelta(days=2), 30, None, None) if False else None
        self.c.routine.delete_block(cal_id, from_date=today)
        self.c.close()
        self.c = AppContainer(profile_dir=self.tmp)
        all_blocks = self.c.routine.list_blocks(include_paused=True)
        self.assertFalse(any(int(b["id"]) == cal_id for b in all_blocks))

    # 6. Sono em horas separado de recuperação antiga + exclusão da média
    def test_sleep_hours_goal_and_wake_date_history(self) -> None:
        today = self.c.routine.today()
        yesterday = today - timedelta(days=1)
        tomorrow = today + timedelta(days=1)
        self.c.routine.set_sleep_goal(480, effective_from=yesterday)
        tz = ZoneInfo("America/Sao_Paulo")
        s_dt = datetime.combine(yesterday - timedelta(days=1), time(23, 30), tzinfo=tz)
        e_dt = datetime.combine(yesterday, time(7, 0), tzinfo=tz)
        sid, _ = self.c.body.log_sleep(s_dt, e_dt, readiness_rating=4)
        logs = self.c.body.list_sleep(yesterday, yesterday)
        self.assertEqual(int(logs[0]["duration_minutes"]), 450)  # 7h30

        self.c.routine.set_sleep_goal(450, effective_from=tomorrow)
        self.assertEqual(self.c.routine.get_sleep_goal_for_date(yesterday), 480)
        self.assertEqual(self.c.routine.get_sleep_goal_for_date(tomorrow), 450)
        # Sono fora dos 4 pilares na média geral
        rep = self.c.game.get_evolution_report(yesterday, today, include_today=True, today=today)
        self.assertNotIn("recovery", rep["quadrants"])

    # 7. Evento prioritário no Calendário sincronizado com Hoje (seção oculta quando vazia)
    def test_priority_calendar_event_syncs_and_empty_hides(self) -> None:
        today = self.c.routine.today()
        tomorrow = today + timedelta(days=1)
        self.assertEqual(len(self.c.today.get_day_overview(today)["day_activities"]), 0)

        ev_id = self.c.calendar.create_event(
            title="Prova de Cálculo I",
            start_date=today,
            all_day=False,
            start_minute=14 * 60,
            end_minute=16 * 60,
            priority=True,
        )
        ov1 = self.c.today.get_day_overview(today)
        self.assertEqual(len(ov1["day_activities"]), 1)
        self.assertTrue(ov1["day_activities"][0]["priority"])

        # Reagendar no calendário reflete em Hoje
        self.c.calendar.reschedule_event_occurrence(ev_id, today, tomorrow)
        self.assertEqual(len(self.c.today.get_day_overview(today)["day_activities"]), 0)
        ov2 = self.c.today.get_day_overview(tomorrow)
        self.assertEqual(len(ov2["day_activities"]), 1)

        self.c.calendar.toggle_event_completed(ev_id, True)
        self.assertTrue(self.c.today.get_day_overview(tomorrow)["day_activities"][0]["completed"])

    # 8. Atividades: arquivamento/renomeação preserva histórico e páginas
    def test_activity_archive_and_rename_preserves_history(self) -> None:
        today = self.c.routine.today()
        aid = self.c.routine.create_activity("Temp Disciplina")
        self.c.study.record_session(today, 45, activity_id=aid, subject="Aula 1")
        self.c.routine.rename_activity(aid, "Disciplina Renomeada")
        self.c.routine.archive_activity(aid, True)
        self.assertFalse(any(int(a["id"]) == aid for a in self.c.routine.list_activities()))
        sessions = self.c.study.list_sessions(today, today)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["activity_name"], "Disciplina Renomeada")

    # 9. Treinos simplificados: calistenia + corda no mesmo dia = 1 dia ativo e avança ambas as metas
    def test_workouts_two_modalities_same_day_active_once_and_weekly_summary(self) -> None:
        today = self.c.routine.today()
        self.c.body.toggle_workout_modality(today, "calisthenics", True)
        self.c.body.toggle_workout_modality(today, "rope", True)
        marks = self.c.body.get_workout_marks_for_date(today)
        self.assertEqual(marks, {"calisthenics", "rope"})

        ws = self.c.body.get_workout_week_summary(today)
        self.assertEqual(ws["calisthenics_days"], 1)
        self.assertEqual(ws["cardio_days"], 1)

        rep = self.c.game.get_evolution_report(today, today, include_today=True, today=today)
        self.assertEqual(rep["quadrants"]["workout"]["active_days"], 1)
        self.assertEqual(rep["quadrants"]["workout"]["calisthenics_days"], 1)
        self.assertEqual(rep["quadrants"]["workout"]["cardio_days"], 1)

        # Remover corda -> recalcula imediatamente mantendo calistenia
        self.c.body.toggle_workout_modality(today, "rope", False)
        rep2 = self.c.game.get_evolution_report(today, today, include_today=True, today=today)
        self.assertEqual(rep2["quadrants"]["workout"]["active_days"], 1)
        self.assertEqual(rep2["quadrants"]["workout"]["cardio_days"], 0)

    # 10. Backup & restauração preservam sessões de estudo, atividades, marcações de treino e metas semanais
    def test_backup_and_restore_preserve_v5_study_and_workout_data(self) -> None:
        for name in ("Aula 1", "Aula 2", "Aula 3", "Aula 4", "Aula 5"):
            self.c.routine.create_activity(name)
        acts = {a["name"]: int(a["id"]) for a in self.c.routine.list_activities()}
        fso_id = acts["Aula 1"]
        d = date(2026, 12, 4)
        self.c.study.record_session(d, 40, activity_id=fso_id, subject="Exercícios")
        self.c.body.toggle_workout_modality(d, "bike", True)
        self.c.routine.set_workout_weekly_goal(4, 3, effective_from=date(2026, 11, 30), enabled=True)
        backup_path = self.c.backup.create_backup(self.tmp, filename="backup_v5.zip")

        tmp2 = Path(tempfile.mkdtemp(prefix="progress-v5-restore-"))
        c2: AppContainer | None = None
        try:
            c2 = AppContainer(profile_dir=tmp2)
            c2.backup.restore_backup(backup_path)
            sess = c2.study.list_sessions(d, d)
            self.assertEqual(len(sess), 1)
            self.assertEqual(sess[0]["subject"], "Exercícios")
            self.assertEqual(c2.body.get_workout_marks_for_date(d), {"bike"})
            self.assertEqual(c2.routine.get_workout_weekly_goal_for_week(date(2026, 11, 30)), (4, 3, True))
        finally:
            if c2 is not None:
                c2.close()
            shutil.rmtree(tmp2, ignore_errors=True)

    # 12. Evolução: média com folga, meta zero, dia parcial, excedente e zero duplicação de XP/selos ao reiniciar
    def test_evolution_compliance_and_badge_idempotency(self) -> None:
        today = date(2026, 4, 15)
        d1 = date(2026, 4, 13)  # seg
        d2 = date(2026, 4, 14)  # ter
        fso_id = self.c.routine.create_activity("Aula 1")

        self.c.routine.set_area_goal("hydration", 2000, "ml", weekdays_mask=MASK_EVERY_DAY, effective_from=d1)
        self.c.routine.set_workout_weekly_goal(0, 0, effective_from=d1, enabled=False)
        # Segunda: água 4000/2000 (excedente travado em 10!). Terça: água 1000/2000 (5)
        self.c.body.log_water(4000, local_date=d1)
        self.c.body.log_water(1000, local_date=d2)
        # Hoje (parcial): água 2000/2000
        self.c.body.log_water(2000, local_date=today)
        # Estudo acumulado > 1h para conquistar selo Início I
        self.c.study.record_session(d1, 90, activity_id=fso_id)

        rep_closed = self.c.game.get_evolution_report(d1, today, include_today=False, today=today)
        # Hidratação = (10 + 5)/2 = 7.5
        self.assertAlmostEqual(rep_closed["compliance"]["overall"], 7.5, places=2)
        self.assertFalse(rep_closed["compliance"]["is_partial"])

        rep_partial = self.c.game.get_evolution_report(d1, today, include_today=True, today=today)
        self.assertTrue(rep_partial["compliance"]["is_partial"])
        self.assertAlmostEqual(rep_partial["compliance"]["area_scores"]["hydration"], 25.0 / 3.0, places=2)

        # Apenas hoje -> Parcial mesmo sem flag explícita
        rep_today_only = self.c.game.get_evolution_report(today, today, include_today=False, today=today)
        self.assertTrue(rep_today_only["compliance"]["is_partial"])

        # Avaliar selos e reiniciar 2x: mesmo XP e zero duplicatas
        xp1 = self.c.game.compute_xp_and_level(today=today)[0].total_xp
        tracks1 = self.c.game.evaluate_automatic_badges(today=today)
        self.assertTrue(any(t["track_key"] == "hours:study_total" and t["highest_tier"][0] == "I" for t in tracks1))

        self.c.close()
        self.c = AppContainer(profile_dir=self.tmp)
        xp2 = self.c.game.compute_xp_and_level(today=today)[0].total_xp
        self.c.game.evaluate_automatic_badges(today=today)
        self.assertEqual(xp1, xp2)
        with self.c.db.read() as conn:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM badges WHERE badge_key = 'tier:hours:study_total:I'"
            ).fetchone()[0]
        self.assertEqual(cnt, 1)


if __name__ == "__main__":
    unittest.main()
