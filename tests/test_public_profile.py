"""Ensure public defaults and the demo never require a real profile."""
import tempfile
import unittest
from pathlib import Path
from datetime import date

from progress.constants import DEFAULT_ACTIVITIES, EXAMPLE_STUDY_SCHEDULE
from progress.services.container import AppContainer
from progress.services.demo_service import populate_demo_profile

class PublicProfileTests(unittest.TestCase):
    def test_new_profile_is_generic_and_demo_is_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            clean = AppContainer(profile_dir=base / "clean")
            demo = AppContainer(profile_dir=base / "demo")
            try:
                today = date(2026, 12, 7)
                expected = {f"Aula {n}" for n in range(1, 6)}
                self.assertEqual(set(DEFAULT_ACTIVITIES), expected)
                self.assertEqual(clean.routine.list_activities(), [])
                self.assertEqual(clean.routine.list_workout_weekly_goals(), [])
                self.assertEqual(clean.routine.list_sleep_goals(), [])
                self.assertEqual(clean.routine.list_area_goals(), [])
                self.assertEqual(len(EXAMPLE_STUDY_SCHEDULE), 10)
                self.assertEqual(sum(row[3] for row in EXAMPLE_STUDY_SCHEDULE), 540)
                self.assertEqual(clean.study.list_sessions(today, today), [])
                populate_demo_profile(demo, reference_today=today)
                self.assertTrue(demo.study.list_sessions(today, today))
                self.assertEqual(clean.study.list_sessions(today, today), [])
                self.assertEqual(clean.routine.list_blocks(), [])
                self.assertEqual(clean.routine.list_activities(), [])
                self.assertNotEqual(clean.paths.db_path, demo.paths.db_path)
                self.assertEqual({a["name"] for a in demo.routine.list_activities()}, expected)
            finally:
                demo.close()
                clean.close()

    def test_empty_onboarding_stays_empty_after_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)
            c = AppContainer(profile_dir=profile)
            c.routine.mark_onboarding_empty()
            c.close()
            c = AppContainer(profile_dir=profile)
            try:
                self.assertTrue(c.routine.get_preferences()["onboarding_completed"])
                self.assertEqual(c.routine.list_activities(), [])
                self.assertEqual(c.routine.list_blocks(), [])
                self.assertEqual(c.routine.list_area_goals(), [])
                self.assertEqual(c.routine.list_workout_weekly_goals(), [])
                self.assertEqual(c.game.compute_xp_and_level()[0].total_xp, 0)
                c.routine.apply_suggested_routine_template()
                self.assertEqual(len(c.routine.list_activities()), 5)
                self.assertEqual(len(c.routine.list_blocks()), 10)
            finally:
                c.close()
