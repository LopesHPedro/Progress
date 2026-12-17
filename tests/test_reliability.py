"""Testes de confiabilidade: backup/restauração, falha em transação/migração, lock e virada do dia."""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from progress import SUPPORTED_SCHEMA_VERSION
from progress.services.container import AppContainer, ProfileLockError
from progress.storage.db import DatabaseManager, UnsupportedSchemaError
from progress.storage.migrations import MIGRATIONS, run_migrations


class ReliabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp1 = Path(tempfile.mkdtemp(prefix="progress-rel1-"))
        self.tmp2 = Path(tempfile.mkdtemp(prefix="progress-rel2-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp1, ignore_errors=True)
        shutil.rmtree(self.tmp2, ignore_errors=True)

    def test_t17_backup_restore_and_corrupted_file_preservation(self) -> None:
        c1 = AppContainer(profile_dir=self.tmp1, acquire_lock=True)
        aid = c1.routine.create_activity("Atividade Real")
        sid = c1.study.record_session(date(2026, 5, 10), 45, activity_id=aid, subject="Revisão")
        c1.body.toggle_workout_modality(date(2026, 5, 10), "calisthenics", True)
        c1.routine.set_workout_weekly_goal(4, 2, effective_from=date(2026, 5, 4), enabled=True)
        bkp_path = c1.backup.create_backup(target_dir=self.tmp1 / "exports")
        c1.close()

        # Restaurar em perfil limpo
        c2 = AppContainer(profile_dir=self.tmp2, acquire_lock=True)
        c2.routine.create_activity("Perfil Anterior")
        c2.backup.restore_backup(bkp_path)
        acts = [a["name"] for a in c2.routine.list_activities()]
        self.assertIn("Atividade Real", acts)
        self.assertNotIn("Perfil Anterior", acts)
        self.assertEqual([s["id"] for s in c2.study.list_sessions(date(2026, 5, 10), date(2026, 5, 10))], [sid])
        self.assertEqual(c2.body.get_workout_marks_for_date(date(2026, 5, 10)), {"calisthenics"})
        self.assertEqual(c2.routine.get_workout_weekly_goal_for_week(date(2026, 5, 4)), (4, 2, True))

        # Tentar restaurar arquivo corrompido -> deve falhar e preservar o perfil atual
        bad_zip = self.tmp2 / "corrupt.zip"
        bad_zip.write_bytes(b"not-a-valid-zip")
        with self.assertRaises(ValueError):
            c2.backup.restore_backup(bad_zip)
        self.assertIn("Atividade Real", [a["name"] for a in c2.routine.list_activities()])
        c2.close()

    def test_t18_migration_failure_rollback_and_newer_schema_protection(self) -> None:
        c1 = AppContainer(profile_dir=self.tmp1, acquire_lock=True)
        c1.routine.create_activity("Base Íntegra")
        c1.close()

        db = DatabaseManager(self.tmp1 / "data" / "progress.db")

        def broken_next(conn: sqlite3.Connection) -> None:
            conn.execute("ALTER TABLE activities ADD COLUMN extra_col TEXT")
            raise RuntimeError("Falha simulada durante migração seguinte")

        next_ver = SUPPORTED_SCHEMA_VERSION + 1
        with self.assertRaises(RuntimeError):
            run_migrations(db, migrations_override=[*MIGRATIONS, (next_ver, broken_next)])

        self.assertEqual(db.get_schema_version(), SUPPORTED_SCHEMA_VERSION)
        with db.read() as conn:
            names = [r["name"] for r in conn.execute("SELECT name FROM activities").fetchall()]
            self.assertIn("Base Íntegra", names)

        # Esquema mais novo recusa gravação
        with db.transaction() as conn:
            conn.execute("PRAGMA user_version = 99")
        with self.assertRaises(UnsupportedSchemaError):
            db.check_supported_schema()
        with self.assertRaises(UnsupportedSchemaError):
            with db.transaction() as conn:
                conn.execute("SELECT 1")
        db.close()

    def test_profile_lock_prevents_concurrent_instances(self) -> None:
        c1 = AppContainer(profile_dir=self.tmp1, acquire_lock=True)
        try:
            with self.assertRaises(ProfileLockError):
                AppContainer(profile_dir=self.tmp1, acquire_lock=True)
        finally:
            c1.close()

    def test_t19_workout_marks_and_legacy_journal_rows_persist_on_reopen(self) -> None:
        c = AppContainer(profile_dir=self.tmp1, acquire_lock=True)
        c.body.toggle_workout_modality(date(2026, 5, 10), "calisthenics", True)
        c.body.toggle_workout_modality(date(2026, 5, 10), "running", True)
        with c.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO journal_entries(local_date, body, is_draft, created_at_utc, updated_at_utc)
                VALUES ('2026-05-10', 'Registro histórico do diário', 1, '2026-05-10T23:55:00Z', '2026-05-10T23:55:00Z')
                """
            )
            conn.execute(
                """
                INSERT INTO journal_daily_checkins(local_date, mood, energy, good_items_json, reflection, updated_at_utc)
                VALUES ('2026-05-10', 4, 5, '["Aula 5"]', 'Reflexão preservada', '2026-05-10T23:55:00Z')
                """
            )
        c.close()

        c_reopen = AppContainer(profile_dir=self.tmp1, acquire_lock=True)
        self.assertEqual(c_reopen.body.get_workout_marks_for_date(date(2026, 5, 10)), {"calisthenics", "running"})
        with c_reopen.db.read() as conn:
            ent = conn.execute("SELECT body, is_draft FROM journal_entries WHERE local_date='2026-05-10'").fetchone()
            chk = conn.execute("SELECT mood, energy, reflection FROM journal_daily_checkins WHERE local_date='2026-05-10'").fetchone()
        self.assertEqual(ent["body"], "Registro histórico do diário")
        self.assertEqual(ent["is_draft"], 1)
        self.assertEqual(chk["mood"], 4)
        self.assertEqual(chk["reflection"], "Reflexão preservada")
        c_reopen.close()


if __name__ == "__main__":
    unittest.main()
