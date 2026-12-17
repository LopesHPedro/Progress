"""Serviço de backup atômico e restauração validada com rollback em erro."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from progress import SUPPORTED_SCHEMA_VERSION, __version__
from progress.domain.dates import utc_now_iso
from progress.paths import AppPaths, ensure_private_file_mode
from progress.services.routine_service import RoutineService
from progress.storage.db import DatabaseManager
from progress.storage.migrations import export_v5_archive_file, run_migrations

logger = logging.getLogger("progress.backup")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class BackupService:
    def __init__(self, db: DatabaseManager, paths: AppPaths, routine: RoutineService) -> None:
        self.db = db
        self.paths = paths
        self.routine = routine

    def create_backup(self, target_dir: Path | None = None, filename: str | None = None) -> Path:
        """
        Cria backup datado (.progress-backup.zip) em arquivo temporário,
        valida e publica por substituição atômica (os.replace).
        """
        dest_dir = Path(target_dir or (self.paths.data_dir / "backups"))
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = utc_now_iso().replace(":", "-").replace("+", "_")
        final_name = filename or f"progress-backup-{stamp}.zip"
        final_path = dest_dir / final_name

        prefs = self.routine.get_preferences()

        with tempfile.TemporaryDirectory(prefix="progress-bkp-", dir=str(dest_dir)) as tmp_str:
            tmp_dir = Path(tmp_str)
            db_copy = tmp_dir / "progress.db"
            self.db.backup_to(db_copy)

            prefs_copy = tmp_dir / "preferences.json"
            prefs_copy.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf-8")

            manifest = {
                "format": "progress-backup-v1",
                "app_version": __version__,
                "schema_version": self.db.get_schema_version(),
                "created_at_utc": utc_now_iso(),
                "db_sha256": _sha256_file(db_copy),
                "prefs_sha256": _sha256_file(prefs_copy),
            }
            manifest_path = tmp_dir / "manifest.json"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

            zip_tmp = dest_dir / f".{final_name}.{os.getpid()}.tmp"
            with zipfile.ZipFile(zip_tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(db_copy, arcname="progress.db")
                zf.write(prefs_copy, arcname="preferences.json")
                zf.write(manifest_path, arcname="manifest.json")

            # Validar arquivo recém-gerado antes de publicar
            self.inspect_backup(zip_tmp)
            os.replace(zip_tmp, final_path)
            ensure_private_file_mode(final_path)

        self.routine.update_preferences(
            {
                "last_backup_utc": manifest["created_at_utc"],
                "last_backup_path": str(final_path),
            }
        )
        logger.info("Backup criado em %s", final_path)
        return final_path

    def inspect_backup(self, backup_zip_path: Path) -> dict[str, Any]:
        """Valida formato, manifesto, sha256, schema_version, integrity_check e foreign_key_check em área temporária."""
        bpath = Path(backup_zip_path)
        if not bpath.exists() or not bpath.is_file():
            raise ValueError("Arquivo de backup não encontrado.")
        if not zipfile.is_zipfile(bpath):
            raise ValueError("Arquivo selecionado não é um backup ZIP válido.")

        with tempfile.TemporaryDirectory(prefix="progress-verify-") as tmp_str:
            tmp_dir = Path(tmp_str)
            with zipfile.ZipFile(bpath, "r") as zf:
                names = set(zf.namelist())
                required = {"manifest.json", "progress.db", "preferences.json"}
                if not required.issubset(names):
                    raise ValueError("Backup incompleto: faltam arquivos obrigatórios.")
                for member in required:
                    zf.extract(member, path=tmp_dir)

            manifest = json.loads((tmp_dir / "manifest.json").read_text(encoding="utf-8"))
            if manifest.get("format") != "progress-backup-v1":
                raise ValueError("Formato de backup incompatível.")
            schema_ver = int(manifest.get("schema_version", 0))
            if schema_ver <= 0 or schema_ver > SUPPORTED_SCHEMA_VERSION:
                raise ValueError(
                    f"Versão de esquema do backup ({schema_ver}) não suportada por esta versão ({SUPPORTED_SCHEMA_VERSION})."
                )

            db_tmp = tmp_dir / "progress.db"
            prefs_tmp = tmp_dir / "preferences.json"
            if _sha256_file(db_tmp) != manifest.get("db_sha256"):
                raise ValueError("Falha de integridade: banco corrompido no arquivo de backup.")
            if _sha256_file(prefs_tmp) != manifest.get("prefs_sha256"):
                raise ValueError("Falha de integridade: preferências corrompidas no arquivo de backup.")

            conn = sqlite3.connect(str(db_tmp))
            try:
                ic = conn.execute("PRAGMA integrity_check").fetchone()
                if not ic or ic[0] != "ok":
                    raise ValueError("O banco contido no backup falhou na verificação de integridade SQLite.")
                conn.execute("PRAGMA foreign_keys = ON")
                fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
                if fk_errors:
                    raise ValueError("O banco do backup contém referências inválidas.")
            finally:
                conn.close()

            return manifest

    def restore_backup(self, backup_zip_path: Path) -> dict[str, Any]:
        """
        Valida em área temporária, cria backup de segurança do perfil atual,
        fecha conexões, restaura, reabre e valida. Em erro, retorna ao estado anterior (T17).
        """
        manifest = self.inspect_backup(backup_zip_path)

        with tempfile.TemporaryDirectory(prefix="progress-restore-") as tmp_str:
            tmp_dir = Path(tmp_str)
            with zipfile.ZipFile(backup_zip_path, "r") as zf:
                zf.extract("progress.db", path=tmp_dir)
                zf.extract("preferences.json", path=tmp_dir)

            safety_db = tmp_dir / "safety_prev.db"
            safety_prefs = tmp_dir / "safety_prev_prefs.json"
            has_prev_db = self.paths.db_path.exists()
            has_prev_prefs = self.paths.prefs_path.exists()
            if has_prev_db:
                self.db.backup_to(safety_db)
            if has_prev_prefs:
                shutil.copy2(self.paths.prefs_path, safety_prefs)

            self.db.close()
            try:
                # Remover arquivos WAL/SHM antigos antes da substituição
                for suffix in ("-wal", "-shm"):
                    aux = Path(str(self.paths.db_path) + suffix)
                    if aux.exists():
                        aux.unlink()

                shutil.copy2(tmp_dir / "progress.db", self.paths.db_path)
                ensure_private_file_mode(self.paths.db_path)
                shutil.copy2(tmp_dir / "preferences.json", self.paths.prefs_path)
                ensure_private_file_mode(self.paths.prefs_path)

                self.db.reopen()
                with self.db.read() as conn:
                    ic = conn.execute("PRAGMA integrity_check").fetchone()
                    if not ic or ic[0] != "ok":
                        raise RuntimeError("Banco restaurado inválido após reabertura.")
                run_migrations(self.db)
                export_v5_archive_file(self.db, self.paths.data_dir / "archive")
            except Exception as exc:
                logger.error("Erro na restauração, revertendo ao estado anterior: %s", exc)
                try:
                    self.db.close()
                except Exception:
                    pass
                if has_prev_db and safety_db.exists():
                    shutil.copy2(safety_db, self.paths.db_path)
                if has_prev_prefs and safety_prefs.exists():
                    shutil.copy2(safety_prefs, self.paths.prefs_path)
                self.db.reopen()
                raise

        logger.info("Backup restaurado com sucesso (criado em %s).", manifest.get("created_at_utc"))
        return manifest
