"""Container de dependências, inicialização do banco, migrações e trava de instância única por perfil."""

from __future__ import annotations

import fcntl
import logging
from pathlib import Path
from typing import IO

from progress.logging_config import configure_logging
from progress.paths import AppPaths, resolve_app_paths
from progress.services.backup_service import BackupService
from progress.services.body_service import BodyService
from progress.services.calendar_service import CalendarService
from progress.services.game_service import GameService
from progress.services.routine_service import RoutineService
from progress.services.study_service import StudyService
from progress.services.timer_service import TimerService
from progress.services.today_service import TodayService
from progress.storage.db import DatabaseManager
from progress.storage.migrations import export_v5_archive_file, run_migrations


class ProfileLockError(RuntimeError):
    """Lançada se outra instância já está aberta para o mesmo perfil."""


class AppContainer:
    def __init__(self, profile_dir: Path | None = None, acquire_lock: bool = True) -> None:
        self.paths: AppPaths = resolve_app_paths(profile_dir)
        self.logger: logging.Logger = configure_logging(self.paths.log_path)
        self._lock_fh: IO[str] | None = None
        if acquire_lock:
            self._acquire_profile_lock()

        self.db = DatabaseManager(self.paths.db_path)
        run_migrations(self.db)
        export_v5_archive_file(self.db, self.paths.data_dir / "archive")

        self.routine = RoutineService(self.db, self.paths)
        self.study = StudyService(self.db, self.routine)
        self.timer = TimerService(self.db, self.routine)
        self.body = BodyService(self.db, self.routine)
        self.today = TodayService(self.db, self.routine, self.study, self.body)
        self.calendar = CalendarService(self.db)
        self.game = GameService(self.db, self.routine, self.body)
        self.backup = BackupService(self.db, self.paths, self.routine)

    def _acquire_profile_lock(self) -> None:
        fh = self.paths.lock_path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            fh.close()
            raise ProfileLockError(
                "Já existe uma instância do Progress aberta para este perfil."
            ) from exc
        self._lock_fh = fh

    def close(self) -> None:
        self.db.close()
        if self._lock_fh is not None:
            try:
                fcntl.flock(self._lock_fh.fileno(), fcntl.LOCK_UN)
                self._lock_fh.close()
            except OSError:
                pass
            self._lock_fh = None
