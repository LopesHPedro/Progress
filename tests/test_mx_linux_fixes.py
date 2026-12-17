"""Testes de regressão para os ajustes de compatibilidade no MX Linux 25.3 / GTK 4.18."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress.constants import DEFAULT_STUDY_10_BLOCKS, MASK_EVERY_DAY, MASK_MON_FRI
from progress.services.container import AppContainer
from progress.storage.repositories import RoutineRepository
from progress.ui.theme import build_css
from progress.ui.views.routine_view import RoutineView
from progress.ui.views.today_view import TodayView


class MxLinuxFixesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="progress-mx-fixes-"))
        self.c = AppContainer(profile_dir=self.tmp, acquire_lock=True)

    def tearDown(self) -> None:
        self.c.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_replace_study_blocks_eliminates_duplication_and_preserves_history(self) -> None:
        today = self.c.routine.today()
        ten_days_ago = today - timedelta(days=10)
        yesterday = today - timedelta(days=1)
        next_monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)

        # Blocos antigos: não-sobreposto (07:00), sobreposto (08:30), outro conjunto de dias (sáb/dom),
        # pausado (16:00) e criado hoje (17:00) para testar soft-delete vs encerramento por vigência.
        old_non_overlap = self.c.routine.create_block(
            title="Antigo 07h",
            area="study",
            weekdays_mask=MASK_MON_FRI,
            start_minute=7 * 60,
            duration_minutes=50,
            focus_minutes=50,
            break_minutes=10,
            effective_from=ten_days_ago,
        )
        old_overlap = self.c.routine.create_block(
            title="Antigo 08h30",
            area="study",
            weekdays_mask=MASK_MON_FRI,
            start_minute=8 * 60 + 30,
            duration_minutes=50,
            focus_minutes=50,
            break_minutes=10,
            effective_from=ten_days_ago,
        )
        old_weekend = self.c.routine.create_block(
            title="Antigo FDS",
            area="study",
            weekdays_mask=0b1100000,
            start_minute=22 * 60,
            duration_minutes=50,
            focus_minutes=50,
            break_minutes=10,
            effective_from=ten_days_ago,
        )
        old_paused = self.c.routine.create_block(
            title="Antigo Pausado",
            area="study",
            weekdays_mask=MASK_MON_FRI,
            start_minute=16 * 60,
            duration_minutes=50,
            focus_minutes=50,
            break_minutes=10,
            effective_from=ten_days_ago,
        )
        self.c.routine.set_block_paused(old_paused, True)
        old_today = self.c.routine.create_block(
            title="Antigo Hoje",
            area="study",
            weekdays_mask=MASK_MON_FRI,
            start_minute=17 * 60,
            duration_minutes=50,
            focus_minutes=50,
            break_minutes=10,
            effective_from=today,
        )

        # Sessão histórica e meta prevista ontem antes da troca da rotina
        self.c.study.record_session(
            local_date=yesterday,
            duration_minutes=50,
            block_id=old_non_overlap,
            block_occurrence_date=yesterday,
            subject="Revisão histórica",
        )
        yesterday_planned_before = self.c.today.get_day_overview(yesterday)["study_planned_minutes"]

        new_rows = [
            {
                "start_minute": s,
                "end_minute": s + 50,
                "break_minutes": 0,
                "activity_id": None,
                "default_detail": "",
                "existing_block_id": None,
            }
            for s in DEFAULT_STUDY_10_BLOCKS
        ]

        # Com replace_conflicts=False, conflito com old_overlap ainda lança ValueError e mantém blocos antigos
        with self.assertRaises(ValueError):
            self.c.routine.apply_study_blocks_grid(
                new_rows,
                weekdays_mask=MASK_EVERY_DAY,
                effective_from=today,
                break_minutes=10,
                replace_conflicts=False,
            )
        self.assertEqual(len(self.c.routine.list_blocks(include_paused=True, study_only=True)), 5)

        # Com replace_conflicts=True, todos os antigos não reaproveitados são encerrados/removidos sem duplicar
        res = self.c.routine.apply_study_blocks_grid(
            new_rows,
            weekdays_mask=MASK_EVERY_DAY,
            effective_from=today,
            break_minutes=10,
            replace_conflicts=True,
        )
        self.assertEqual(len(res["created_ids"]), 10)

        all_study = self.c.routine.list_blocks(include_paused=True, study_only=True)
        current_study = [b for b in all_study if RoutineView._is_block_current(b, today)]
        self.assertEqual(len(current_study), 10)
        self.assertEqual(sorted(int(b["start_minute"]) for b in current_study), list(DEFAULT_STUDY_10_BLOCKS))

        # Bloco criado em >= today deve sofrer soft-delete (deleted = 1)
        with self.c.db.read() as conn:
            today_row = RoutineRepository.get_block(conn, old_today)
            self.assertIsNotNone(today_row)
            self.assertEqual(int(today_row["deleted"]), 1)
            for past_id in (old_non_overlap, old_overlap, old_weekend, old_paused):
                past_row = RoutineRepository.get_block(conn, past_id)
                self.assertIsNotNone(past_row)
                self.assertEqual(int(past_row["deleted"]), 0)
                self.assertEqual(past_row["effective_until"], yesterday.isoformat())

        # Em data futura e na segunda-feira seguinte só existem os 10 novos blocos
        ov_next_mon = self.c.today.get_day_overview(next_monday)
        self.assertEqual(len(ov_next_mon["all_routine_study_blocks"]), 10)

        # Histórico de ontem (sessões e meta prevista) integralmente preservado
        self.assertEqual(len(self.c.study.list_sessions(yesterday, yesterday)), 1)
        self.assertEqual(
            self.c.today.get_day_overview(yesterday)["study_planned_minutes"],
            yesterday_planned_before,
        )

        # Reaplicar no mesmo dia atualiza no lugar sem criar novas linhas
        reapply_rows = [
            {
                "start_minute": s,
                "end_minute": s + 50,
                "break_minutes": 0,
                "activity_id": None,
                "default_detail": "Atualizado",
                "existing_block_id": bid,
            }
            for s, bid in zip(DEFAULT_STUDY_10_BLOCKS, res["all_ids"])
        ]
        res2 = self.c.routine.apply_study_blocks_grid(
            reapply_rows,
            weekdays_mask=MASK_EVERY_DAY,
            effective_from=today,
            break_minutes=10,
            replace_conflicts=True,
        )
        self.assertEqual(len(res2["created_ids"]), 0)
        self.assertEqual(len(res2["updated_ids"]), 10)
        current_after = [
            b for b in self.c.routine.list_blocks(include_paused=True, study_only=True)
            if RoutineView._is_block_current(b, today)
        ]
        self.assertEqual(len(current_after), 10)

    def test_css_fixes_progressbar_and_togglebutton_selectors(self) -> None:
        css = build_css()
        self.assertIn("progressbar.horizontal > trough > progress", css)
        self.assertIn("progressbar.vertical > trough > progress", css)
        self.assertIn("margin: 0;", css)
        self.assertIn("padding: 0;", css)
        self.assertIn("border: none;", css)
        self.assertIn("min-width: 0;", css)
        self.assertIn("button.toggle:checked", css)
        self.assertNotIn("togglebutton", css)

    def test_today_toggle_planning_mode_defers_refresh_and_apply_day_plan(self) -> None:
        today = self.c.routine.today()
        rows = [
            {
                "start_minute": s,
                "end_minute": s + 50,
                "break_minutes": 0,
                "activity_id": None,
                "default_detail": "",
                "existing_block_id": None,
            }
            for s in DEFAULT_STUDY_10_BLOCKS
        ]
        res = self.c.routine.apply_study_blocks_grid(
            rows,
            weekdays_mask=MASK_EVERY_DAY,
            effective_from=today,
            break_minutes=10,
            replace_conflicts=True,
        )

        # Verificar que _on_toggle_planning_mode agenda refresh via GLib.idle_add sem chamar refresh() sincronamente
        refresh_calls = 0
        scheduled_callbacks = []

        def fake_refresh() -> None:
            nonlocal refresh_calls
            refresh_calls += 1

        def fake_idle_add(cb):
            scheduled_callbacks.append(cb)
            return 42

        stub = SimpleNamespace(
            _planning_mode=False,
            _pending_refresh_source_id=None,
            refresh=fake_refresh,
        )
        stub._schedule_refresh = lambda: TodayView._schedule_refresh(stub)

        with patch("progress.ui.views.today_view.GLib.idle_add", side_effect=fake_idle_add):
            TodayView._on_toggle_planning_mode(stub, SimpleNamespace(get_active=lambda: True))
            self.assertTrue(stub._planning_mode)
            self.assertEqual(refresh_calls, 0)
            self.assertEqual(len(scheduled_callbacks), 1)
            self.assertEqual(stub._pending_refresh_source_id, 42)
            # Executar o callback agendado
            keep_going = scheduled_callbacks[0]()
            self.assertFalse(keep_going)
            self.assertIsNone(stub._pending_refresh_source_id)
            self.assertEqual(refresh_calls, 1)

        # Garantir que apply_day_study_plan funciona normalmente após substituição dos blocos
        selected = res["all_ids"][:4]
        self.c.today.apply_day_study_plan(
            today,
            selected_block_ids=selected,
            focus_minutes_by_block={bid: 40 for bid in res["all_ids"]},
        )
        ov = self.c.today.get_day_overview(today)
        self.assertEqual(ov["daily_study_summary"]["total_blocks"], 4)
        self.assertEqual(ov["daily_study_summary"]["planned_focus_minutes"], 160)

    def test_today_header_clock_formatting_and_timer_lifecycle(self) -> None:
        self.assertEqual(
            TodayView._format_current_clock(
                "America/Sao_Paulo",
                datetime(2026, 12, 6, 19, 49, tzinfo=timezone.utc),
            ),
            "16:49",
        )

        removed_ids: list[int] = []
        clock_lbl = SimpleNamespace(
            _text="",
            _margin_end=8,
            get_text=lambda: clock_lbl._text,
            set_text=lambda v: setattr(clock_lbl, "_text", v),
            set_margin_end=lambda v: setattr(clock_lbl, "_margin_end", v),
        )
        stub = SimpleNamespace(
            _tz_name="America/Sao_Paulo",
            _clock_source_id=None,
            _clock_sidebar_offset=0,
            clock_lbl=clock_lbl,
            get_mapped=lambda: True,
            _format_current_clock=TodayView._format_current_clock,
        )
        stub._update_clock = lambda: TodayView._update_clock(stub)
        stub._on_clock_tick = lambda: TodayView._on_clock_tick(stub)

        TodayView.set_header_clock_offset(stub, 240)
        self.assertEqual(clock_lbl._margin_end, 252)
        TodayView.set_header_clock_offset(stub, 58)
        self.assertEqual(clock_lbl._margin_end, 70)

        with (
            patch("progress.ui.views.today_view.GLib.timeout_add_seconds", return_value=99) as add_mock,
            patch("progress.ui.views.today_view.GLib.source_remove", side_effect=removed_ids.append),
        ):
            TodayView._on_clock_map(stub)
            self.assertEqual(stub._clock_source_id, 99)
            self.assertRegex(clock_lbl._text, r"^\d{2}:\d{2}$")
            add_mock.assert_called_once_with(1, stub._on_clock_tick)

            # Map repetido não cria segundo timer
            TodayView._on_clock_map(stub)
            self.assertEqual(add_mock.call_count, 1)

            # Unmap remove timer
            TodayView._on_clock_unmap(stub)
            self.assertIsNone(stub._clock_source_id)
            self.assertEqual(removed_ids, [99])


if __name__ == "__main__":
    unittest.main()
