"""Configuração de logging rotativo sem vazamento de dados pessoais."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from progress.paths import ensure_private_file_mode


def configure_logging(log_path: Path, level: int = logging.INFO) -> logging.Logger:
    """Configura logger rotativo em XDG state. Nunca logar conteúdo de notas, diário ou refeições."""
    logger = logging.getLogger("progress")
    logger.setLevel(level)
    logger.propagate = False

    # Evitar handlers duplicados ao reiniciar container em testes
    for h in list(logger.handlers):
        h.close()
        logger.removeHandler(h)

    handler = RotatingFileHandler(
        log_path,
        maxBytes=512 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    ensure_private_file_mode(log_path)
    return logger
