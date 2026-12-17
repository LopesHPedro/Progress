"""Gerenciador de conexões SQLite, transações e backup online consistente."""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from progress import SUPPORTED_SCHEMA_VERSION
from progress.paths import ensure_private_file_mode

logger = logging.getLogger("progress.storage")


class UnsupportedSchemaError(RuntimeError):
    """Lançada quando o banco possui versão de esquema mais nova que a suportada."""


class DatabaseManager:
    """Fornece conexões configuradas com foreign_keys=ON e controle transacional."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._closed = False
        self._read_only_due_to_newer_schema = False

    def connect(self) -> sqlite3.Connection:
        if self._closed:
            raise RuntimeError("Banco já encerrado.")
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=15.0,
            isolation_level=None,  # controle explícito BEGIN / COMMIT / ROLLBACK
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        ensure_private_file_mode(self.db_path)
        return conn

    def get_schema_version(self) -> int:
        conn = self.connect()
        try:
            row = conn.execute("PRAGMA user_version").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()

    def check_supported_schema(self) -> int:
        ver = self.get_schema_version()
        if ver > SUPPORTED_SCHEMA_VERSION:
            self._read_only_due_to_newer_schema = True
            raise UnsupportedSchemaError(
                f"O banco usa a versão de esquema {ver}, mais nova que a suportada ({SUPPORTED_SCHEMA_VERSION})."
            )
        self._read_only_due_to_newer_schema = False
        return ver

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        if self._read_only_due_to_newer_schema:
            raise UnsupportedSchemaError(
                "Gravação recusada: esquema do banco é mais novo que esta versão do Progress."
            )
        with self._write_lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                if conn.in_transaction:
                    conn.execute("COMMIT")
            except Exception:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

    def backup_to(self, target_path: Path) -> None:
        """Cria cópia consistente via API oficial de backup do SQLite."""
        target_path = Path(target_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with self._write_lock:
            src = self.connect()
            dst = sqlite3.connect(str(target_path))
            try:
                src.backup(dst)
                dst.commit()
            finally:
                dst.close()
                src.close()
        ensure_private_file_mode(target_path)

    def close(self) -> None:
        with self._write_lock:
            self._closed = True

    def reopen(self) -> None:
        with self._write_lock:
            self._closed = False
            self.check_supported_schema()
