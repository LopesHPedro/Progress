"""Testes completos do temporizador, cronômetro, blocos genéricos, integração Kanban e resumo diário."""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
import unittest
import wave
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress import SUPPORTED_SCHEMA_VERSION
from progress.domain.timer import (
    TimerState,
    compute_display_seconds,
    compute_elapsed_seconds,
    compute_recorded_focus_minutes,
    format_timer_clock,
    is_phase_expired,
)
from progress.services.container import AppContainer
from progress.services.timer_service import ActiveSessionExistsError
from progress.storage.db import DatabaseManager
from progress.storage.migrations import MIGRATIONS, run_migrations


class TimerDomainTests(unittest.TestCase):
    def test_countdown_stopwatch_pause_and_utc_reference(self) -> None:
        t0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)
        st = TimerState(
            mode="countdown",
            phase="focus",
            status="running",
            focus_duration_seconds=50 * 60,
            break_duration_seconds=10 * 60,
            accumulated_seconds=0,
            phase_started_at_utc=t0.isoformat(),
            local_date="2026-12-04",
        )
        t_15m = t0 + timedelta(minutes=15)
        self.assertEqual(compute_elapsed_seconds(st, t_15m), 900)
        self.assertEqual(compute_display_seconds(st, t_15m), 35 * 60)
        self.assertEqual(format_timer_clock(compute_display_seconds(st, t_15m)), "35:00")
        self.assertFalse(is_phase_expired(st, t_15m))

        # Após 50 min exatos (mesmo se minimizado), expira e limita gravação a 50 min
        t_55m = t0 + timedelta(minutes=55)
        self.assertTrue(is_phase_expired(st, t_55m))
        self.assertEqual(compute_recorded_focus_minutes(st, t_55m), 50)

        # Cronômetro crescente
        sw = TimerState(
            mode="stopwatch",
            phase="focus",
            status="running",
            accumulated_seconds=120,
            phase_started_at_utc=t0.isoformat(),
            local_date="2026-12-04",
        )
        self.assertEqual(compute_display_seconds(sw, t0 + timedelta(minutes=2)), 240)
        self.assertFalse(is_phase_expired(sw, t0 + timedelta(hours=3)))
        self.assertEqual(compute_recorded_focus_minutes(sw, t0 + timedelta(minutes=2)), 4)

        # Descanso nunca gera minutos de estudo
        brk = TimerState(
            mode="countdown",
            phase="break",
            status="running",
            break_duration_seconds=600,
            phase_started_at_utc=t0.isoformat(),
            local_date="2026-12-04",
        )
        self.assertEqual(compute_recorded_focus_minutes(brk, t0 + timedelta(minutes=5)), 0)


class TimerAndTodayServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-timer-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_defaults_save_and_restore(self) -> None:
        self.assertEqual(self.c.timer.get_defaults(), (50, 10))
        self.c.timer.save_defaults(40, 8)
        self.assertEqual(self.c.timer.get_defaults(), (40, 8))
        snap = self.c.timer.get_snapshot()
        self.assertEqual(snap["clock_text"], "40:00")
        self.c.timer.restore_defaults()
        self.assertEqual(self.c.timer.get_defaults(), (50, 10))

    def test_pause_persistence_single_active_and_transitions(self) -> None:
        today = self.c.routine.today()
        aid_ic = self.c.routine.create_activity("Aula 2")
        blk_ids = self.c.routine.configure_generic_study_blocks(count=7, effective_from=today)
        self.assertEqual(len(blk_ids), 7)

        t0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)
        self.c.timer.start_focus(
            mode="countdown",
            local_date=today,
            block_id=blk_ids[0],
            block_occurrence_date=today,
            activity_id=aid_ic,
            subject="Desenvolvimento",
            focus_minutes=50,
            break_minutes=10,
            now_utc=t0,
        )

        # Não permite segunda sessão simultânea
        with self.assertRaises(ActiveSessionExistsError):
            self.c.timer.start_focus(mode="countdown", local_date=today, now_utc=t0 + timedelta(minutes=1))

        # Pausa após 20 min, fecha e reabre o app (simula minimizar/recarregar)
        self.c.timer.pause(now_utc=t0 + timedelta(minutes=20))
        self.c.close()
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

        snap_paused = self.c.timer.get_snapshot(now_utc=t0 + timedelta(minutes=45))
        # Pausado por 25 min -> tempo acumulado continua exatamente 20 min (restam 30:00)
        self.assertEqual(snap_paused["elapsed_seconds"], 20 * 60)
        self.assertEqual(snap_paused["clock_text"], "30:00")

        # Retoma e completa mais 30 min -> transição automática para descanso e registro de 50 min
        t_resume = t0 + timedelta(minutes=45)
        self.c.timer.resume(now_utc=t_resume)
        tr = self.c.timer.check_phase_transition(now_utc=t_resume + timedelta(minutes=30))
        self.assertIsNotNone(tr)
        self.assertEqual(tr["event"], "focus_completed")  # type: ignore[index]
        self.assertEqual(tr["recorded_minutes"], 50)      # type: ignore[index]
        self.assertTrue(tr["entered_break"])              # type: ignore[index]

        # Na fase de descanso, pular descanso volta a idle e NÃO grava tempo de estudo extra
        self.c.timer.skip_break(now_utc=t_resume + timedelta(minutes=33))
        sessions = self.c.study.list_sessions(today, today)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(int(sessions[0]["duration_minutes"]), 50)
        self.assertEqual(int(sessions[0]["activity_id"]), aid_ic)
        self.assertEqual(sessions[0]["subject"], "Desenvolvimento")

    def test_partial_stopwatch_session_and_reclassification_without_duplication(self) -> None:
        today = self.c.routine.today()
        tomorrow = today + timedelta(days=1)
        a_ic = self.c.routine.create_activity("Aula 2")
        a_fso = self.c.routine.create_activity("Aula 1")
        blk_ids = self.c.routine.configure_generic_study_blocks(count=7, effective_from=today)

        # Classificar bloco 1 somente para hoje como IC -> Desenvolvimento
        self.c.today.set_block_day_classification(
            blk_ids[0], today, activity_id=a_ic, custom_description="Desenvolvimento"
        )
        # Modelo da rotina e dia seguinte permanecem genéricos (sem atividade)!
        ov_tomorrow = self.c.today.get_day_overview(tomorrow)
        self.assertIsNone(ov_tomorrow["study_blocks"][0]["activity_id"])

        # Sessão parcial no modo cronômetro (25 min)
        t0 = datetime(2026, 12, 4, 15, 0, 0, tzinfo=timezone.utc)
        self.c.timer.start_focus(
            mode="stopwatch",
            local_date=today,
            block_id=blk_ids[0],
            block_occurrence_date=today,
            activity_id=a_ic,
            subject="Desenvolvimento",
            now_utc=t0,
        )
        res = self.c.timer.finish_focus(now_utc=t0 + timedelta(minutes=25), enter_break=False)
        self.assertEqual(res["recorded_minutes"], 25)

        # Concluir restante (25 min) manualmente
        self.c.today.record_block_part(blk_ids[0], today, 25, None, a_ic, "Desenvolvimento")
        ov1 = self.c.today.get_day_overview(today)
        ds1 = ov1["daily_study_summary"]
        self.assertEqual(ds1["completed_blocks"], 1)
        self.assertEqual(ds1["total_blocks"], 7)
        self.assertEqual(ds1["effective_minutes"], 50)
        self.assertEqual(ds1["planned_focus_minutes"], 350)
        self.assertEqual(ds1["by_activity"][0]["activity_name"], "Aula 2")
        self.assertEqual(ds1["by_activity"][0]["minutes"], 50)

        # Alterar classificação APÓS conclusão para Aula 1 -> Exercícios sem duplicar tempo!
        updated_cnt = self.c.today.set_block_day_classification(
            blk_ids[0], today, activity_id=a_fso, custom_description="Exercícios"
        )
        self.assertEqual(updated_cnt, 2)

        ov2 = self.c.today.get_day_overview(today)
        ds2 = ov2["daily_study_summary"]
        self.assertEqual(ds2["effective_minutes"], 50)  # Sem duplicação!
        self.assertEqual(len(ds2["by_activity"]), 1)
        self.assertEqual(ds2["by_activity"][0]["activity_name"], "Aula 1")
        self.assertEqual(ds2["by_activity"][0]["minutes"], 50)

        # Estatísticas de Evolução refletem a reclassificação sem duplicação
        lvl, _ = self.c.game.compute_xp_and_level(today=today)
        self.assertGreater(lvl.total_xp, 0)
        self.assertEqual(self.c.study.summarize_totals(today, today, activity_id=a_ic)["total_minutes"], 0)
        self.assertEqual(self.c.study.summarize_totals(today, today, activity_id=a_fso)["total_minutes"], 50)

    def test_v1_to_v4_migration_preserves_existing_data(self) -> None:
        v1_dir = Path(tempfile.mkdtemp(prefix="progress-v1-"))
        try:
            db_path = v1_dir / "data" / "progress.db"
            db = DatabaseManager(db_path)
            run_migrations(db, migrations_override=[MIGRATIONS[0]])
            self.assertEqual(db.get_schema_version(), 1)
            with db.transaction() as conn:
                conn.execute(
                    "INSERT INTO projects (kind, name, description, counts_as_study, archived, created_at_utc) "
                    "VALUES ('project', 'Legado v1', 'Dados antigos', 1, 0, '2026-01-01T00:00:00Z')"
                )
            db.close()

            # Abrir pelo AppContainer executa migração v1 -> v4 preservando no acervo e atividades
            c_upg = AppContainer(profile_dir=v1_dir, acquire_lock=True)
            self.assertEqual(c_upg.db.get_schema_version(), SUPPORTED_SCHEMA_VERSION)
            with c_upg.db.read() as conn:
                arch = conn.execute("SELECT payload_json FROM legacy_projects_archive").fetchone()
                self.assertIsNotNone(arch)
                self.assertIn("Legado v1", arch["payload_json"])
            c_upg.close()
        finally:
            shutil.rmtree(v1_dir, ignore_errors=True)


class TimerAlertSoundTests(unittest.TestCase):
    def test_bundled_focus_and_rest_wav_assets_are_valid(self) -> None:
        from progress.ui.widgets.focus_timer import resolve_timer_sound_path

        for cue, expected_name in (("focus", "time_to_focus.wav"), ("rest", "time_to_rest.wav")):
            path = resolve_timer_sound_path(cue)
            self.assertIsNotNone(path)
            assert path is not None
            self.assertEqual(path.name, expected_name)
            with wave.open(str(path), "rb") as wf:
                duration = wf.getnframes() / float(wf.getframerate())
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertGreater(duration, 0.5)

    def test_custom_config_override_and_playback_dispatch(self) -> None:
        from progress.ui.widgets.focus_timer import play_timer_alert_sound, resolve_timer_sound_path

        tmp = Path(tempfile.mkdtemp(prefix="progress-sound-ovr-"))
        try:
            custom_dir = tmp / "sounds"
            custom_dir.mkdir(parents=True, exist_ok=True)
            custom_wav = custom_dir / "time_to_focus.wav"
            custom_wav.write_bytes(b"RIFFfake")
            self.assertEqual(resolve_timer_sound_path("focus", config_dir=tmp), custom_wav)

            with patch("progress.ui.widgets.focus_timer.shutil.which", side_effect=lambda cmd: "/usr/bin/paplay" if cmd == "paplay" else None):
                with patch("progress.ui.widgets.focus_timer.subprocess.Popen") as popen_mock:
                    play_timer_alert_sound("focus")
                    play_timer_alert_sound("rest")

            self.assertEqual(popen_mock.call_count, 2)
            self.assertTrue(popen_mock.call_args_list[0].args[0][1].endswith("time_to_focus.wav"))
            self.assertTrue(popen_mock.call_args_list[1].args[0][1].endswith("time_to_rest.wav"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_main_window_transition_plays_rest_on_focus_end_and_focus_on_break_end(self) -> None:
        from progress.ui.main_window import ProgressMainWindow

        played: list[str] = []
        for event_name, _expected_cue in (("focus_completed", "rest"), ("break_completed", "focus")):
            stub = SimpleNamespace(
                container=SimpleNamespace(
                    timer=SimpleNamespace(
                        check_phase_transition=lambda ev=event_name: {
                            "event": ev,
                            "recorded_minutes": 50,
                            "entered_break": ev == "focus_completed",
                            "break_ready": False,
                        },
                        get_snapshot=lambda: {"state": SimpleNamespace(status="idle")},
                    ),
                    routine=SimpleNamespace(get_preferences=lambda: {"timer_sound_enabled": True}),
                ),
                feedback=SimpleNamespace(show_message=lambda *args, **kwargs: None),
                refresh_active_view=lambda: None,
                current_page="today",
                today_view=SimpleNamespace(refresh=lambda: None, timer_widget=SimpleNamespace(render=lambda: None)),
                _render_mini_timer=lambda: None,
            )
            with patch("progress.ui.main_window.play_timer_alert_sound", side_effect=played.append):
                ProgressMainWindow._process_timer_tick(stub)
        self.assertEqual(played, ["rest", "focus"])


if __name__ == "__main__":
    unittest.main()
