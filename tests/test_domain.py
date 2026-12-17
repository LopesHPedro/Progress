"""Testes unitários puros da camada de domínio (sem janela, sem SQL)."""

from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress.domain.dates import (
    compute_sleep_span,
    parse_decimal_br,
    split_study_span_by_local_date,
)
from progress.domain.markdown_parser import extract_external_links, parse_markdown_blocks
from progress.domain.progress_calc import (
    compute_area_xp,
    compute_consistency_and_streak,
    compute_heatmap_level,
    compute_level_summary,
    compute_other_habits_xp,
    is_perfect_week,
)
from progress.domain.records import compute_exercise_records
from progress.domain.recurrence import expand_calendar_event, preview_monthly_recurrence_notes
from progress.domain.validation import find_overlapping_intervals


class DomainTests(unittest.TestCase):
    def test_t02_heatmap_levels_and_xp_boundaries(self) -> None:
        # Escala por quartos completos (<25%, 25%, 50%, 75%, 100%+) e XP proporcional
        expected = [
            (0, 0, 0),
            (1, 0, 0),
            (24, 0, 4),
            (25, 1, 5),
            (49, 1, 9),
            (50, 2, 10),
            (74, 2, 14),
            (75, 3, 15),
            (99, 3, 19),
            (100, 4, 20),
            (120, 4, 20),
        ]
        for actual, exp_lvl, exp_xp in expected:
            with self.subTest(actual=actual):
                self.assertEqual(compute_heatmap_level(actual, 100), exp_lvl)
                self.assertEqual(compute_area_xp(actual, 100), exp_xp)

    def test_t10_two_of_three_meals(self) -> None:
        # 2 de 3 -> 66.66% -> 50%..75% -> segundo tom verde (nível 2) e 13 XP
        self.assertEqual(compute_heatmap_level(2, 3), 2)
        self.assertEqual(compute_area_xp(2, 3), 13)

    def test_other_habits_xp_fraction_exact(self) -> None:
        # Média de 1/2 e 1/1 = 0.75 * 20 = 15 XP
        self.assertEqual(compute_other_habits_xp([(1, 2), (5, 3)]), 15)
        self.assertEqual(compute_other_habits_xp([]), 0)

    def test_level_summary_and_correction(self) -> None:
        s499 = compute_level_summary(499)
        self.assertEqual(s499.level, 1)
        self.assertEqual(s499.xp_in_level, 499)
        self.assertEqual(s499.xp_remaining, 1)

        s520 = compute_level_summary(520)
        self.assertEqual(s520.level, 2)
        self.assertEqual(s520.xp_in_level, 20)
        self.assertEqual(s520.xp_remaining, 480)

    def test_t15_streak_and_consistency_with_day_off(self) -> None:
        # T15: dois dias previstos cumpridos separados por folga (meta 0)
        today = date(2026, 5, 14)
        records = [
            (date(2026, 5, 11), 100, 100),
            (date(2026, 5, 12), 0, 0),    # folga
            (date(2026, 5, 13), 100, 100),
            (today, 0, 100),              # hoje em andamento não entra no denominador encerrado
        ]
        m = compute_consistency_and_streak(records, today)
        self.assertEqual(m.completed_days, 2)
        self.assertEqual(m.planned_closed_days, 2)
        self.assertEqual(m.rate_percent, 100.0)
        self.assertEqual(m.current_streak, 2)

    def test_t24_empty_week_not_perfect(self) -> None:
        today = date(2026, 5, 18)
        mon = date(2026, 5, 11)
        self.assertFalse(is_perfect_week(mon, today, {}))
        self.assertFalse(is_perfect_week(mon, today, {mon: [(10, 0)]}))

    def test_consistency_no_planned_days(self) -> None:
        today = date(2026, 5, 18)
        m = compute_consistency_and_streak([], today)
        self.assertIsNone(m.rate_percent)
        self.assertEqual(m.label, "Sem dias previstos")

    def test_t11_sleep_across_midnight(self) -> None:
        tz = ZoneInfo("America/Sao_Paulo")
        s = datetime.combine(date(2026, 5, 10), time(23, 0), tzinfo=tz)
        e = datetime.combine(date(2026, 5, 11), time(7, 0), tzinfo=tz)
        _, _, mins, assigned = compute_sleep_span(s, e, "America/Sao_Paulo")
        self.assertEqual(mins, 480)
        self.assertEqual(assigned, date(2026, 5, 11))

    def test_study_split_across_midnight(self) -> None:
        tz = ZoneInfo("America/Sao_Paulo")
        s = datetime.combine(date(2026, 5, 10), time(23, 30), tzinfo=tz)
        e = datetime.combine(date(2026, 5, 11), time(0, 45), tzinfo=tz)
        slices = split_study_span_by_local_date(s, e, "America/Sao_Paulo")
        self.assertEqual([(d, m) for d, m, _, _ in slices], [(date(2026, 5, 10), 30), (date(2026, 5, 11), 45)])

    def test_t23_monthly_day_31_skips_february(self) -> None:
        ev = {
            "id": 1,
            "title": "Fechamento mensal",
            "all_day": 1,
            "start_date": "2026-01-31",
            "end_date_exclusive": "2026-02-01",
            "recurrence_rule": "monthly",
            "weekdays_mask": 0,
            "month_day": 31,
            "recurrence_until": None,
        }
        occs, warnings = expand_calendar_event(ev, date(2026, 1, 1), date(2026, 3, 31), {})
        self.assertEqual([o.effective_date for o in occs], [date(2026, 1, 31), date(2026, 3, 31)])
        self.assertTrue(any("02/2026" in w for w in warnings))
        notes = preview_monthly_recurrence_notes(date(2026, 1, 31), 31, 3)
        self.assertTrue(any("pulado" in n for n in notes))

    def test_records_reveal_next_valid_after_correction(self) -> None:
        rows = [
            {"session_id": 1, "local_date": "2026-05-01", "status": "completed", "template_name": "A", "exercise_name": "Barra", "variation": "pronada", "unit": "reps", "actual_value": 10},
            {"session_id": 2, "local_date": "2026-05-05", "status": "completed", "template_name": "A", "exercise_name": "Barra", "variation": "pronada", "unit": "reps", "actual_value": 12},
        ]
        recs = compute_exercise_records(rows)
        self.assertEqual(recs[0].best_value, 12)
        rows[1]["actual_value"] = 9
        recs2 = compute_exercise_records(rows)
        self.assertEqual(recs2[0].best_value, 10)
        self.assertEqual(recs2[0].session_id, 1)

    def test_overlap_and_decimal_and_markdown(self) -> None:
        self.assertAlmostEqual(parse_decimal_br("1.250,5"), 1250.5)
        tz = ZoneInfo("UTC")
        ov = find_overlapping_intervals(
            datetime(2026, 5, 1, 22, 0, tzinfo=tz),
            datetime(2026, 5, 2, 6, 0, tzinfo=tz),
            [(1, datetime(2026, 5, 2, 5, 0, tzinfo=tz), datetime(2026, 5, 2, 8, 0, tzinfo=tz))],
        )
        self.assertEqual(ov, [1])
        blocks = parse_markdown_blocks("# Título\n- [x] Feito\n[Doc](https://example.com)")
        self.assertEqual([b.kind for b in blocks], ["h1", "checklist", "paragraph"])
        self.assertEqual(extract_external_links("[Doc](https://example.com)"), [("Doc", "https://example.com")])


if __name__ == "__main__":
    unittest.main()
