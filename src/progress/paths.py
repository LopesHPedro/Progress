"""Resolução de diretórios XDG e permissões privadas do usuário."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppPaths:
    data_dir: Path
    config_dir: Path
    state_dir: Path
    db_path: Path
    prefs_path: Path
    log_path: Path
    lock_path: Path


def _secure_mkdir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def resolve_app_paths(profile_dir: Path | None = None) -> AppPaths:
    """Resolve diretórios respeitando XDG ou um diretório de perfil explícito (testes/demo)."""
    if profile_dir is not None:
        base = Path(profile_dir)
        data_dir = _secure_mkdir(base / "data")
        config_dir = _secure_mkdir(base / "config")
        state_dir = _secure_mkdir(base / "state")
    else:
        env_profile = os.environ.get("PROGRESS_PROFILE_DIR")
        if env_profile:
            return resolve_app_paths(Path(env_profile))

        xdg_data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
        xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        xdg_state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))

        data_dir = _secure_mkdir(xdg_data / "progress")
        config_dir = _secure_mkdir(xdg_config / "progress")
        state_dir = _secure_mkdir(xdg_state / "progress")

    return AppPaths(
        data_dir=data_dir,
        config_dir=config_dir,
        state_dir=state_dir,
        db_path=data_dir / "progress.db",
        prefs_path=config_dir / "preferences.json",
        log_path=state_dir / "progress.log",
        lock_path=state_dir / "progress.lock",
    )


def ensure_private_file_mode(path: Path) -> None:
    if path.exists():
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
