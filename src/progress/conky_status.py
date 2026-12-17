"""Leitor somente-leitura do estado atual do Progress para widget Conky no desktop."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from progress.constants import (
    DEFAULT_PREFERENCES,
    DEFAULT_TIMER_BREAK_MINUTES,
    DEFAULT_TIMER_FOCUS_MINUTES,
)
from progress.domain.dates import format_clock_minute, format_minutes_hm, utc_now
from progress.domain.recurrence import expand_routine_blocks
from progress.domain.timer import (
    TimerState,
    compute_display_seconds,
    compute_elapsed_seconds,
    is_phase_expired,
    phase_target_seconds,
)
from progress.storage.repositories import (
    PreferencesRepository,
    RoutineRepository,
    StudyRepository,
    TimerRepository,
)


def resolve_db_path_readonly(profile_dir: Path | None = None) -> Path:
    """Resolve o caminho de progress.db sem criar diretórios nem arquivos."""
    if profile_dir is not None:
        return Path(profile_dir) / "data" / "progress.db"
    env_profile = os.environ.get("PROGRESS_PROFILE_DIR")
    if env_profile:
        return Path(env_profile) / "data" / "progress.db"
    xdg_data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return xdg_data / "progress" / "progress.db"


def resolve_prefs_path_readonly(profile_dir: Path | None = None) -> Path:
    """Resolve o caminho de preferences.json sem criar diretórios nem arquivos."""
    if profile_dir is not None:
        return Path(profile_dir) / "config" / "preferences.json"
    env_profile = os.environ.get("PROGRESS_PROFILE_DIR")
    if env_profile:
        return Path(env_profile) / "config" / "preferences.json"
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return xdg_config / "progress" / "preferences.json"


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{quote(str(db_path), safe='/')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=0.5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA busy_timeout = 500")
    return conn


def format_big_time(total_seconds: int) -> tuple[str, str, str]:
    """Formata segundos nos dois blocos grandes do Conky: (topo, base, unidade)."""
    secs = max(0, int(total_seconds))
    if secs >= 3600:
        hours = min(99, secs // 3600)
        mins = (secs % 3600) // 60
        return f"{hours:02d}", f"{mins:02d}", "h"
    mins, rem_s = divmod(secs, 60)
    return f"{mins:02d}", f"{rem_s:02d}", "m"


def truncate_label(text: str, max_len: int = 22) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        return ""
    if len(clean) <= max_len:
        return clean
    return clean[: max(1, max_len - 1)].rstrip() + "…"


def _fallback_payload() -> dict[str, Any]:
    return {
        "top": "--",
        "badge": "",
        "task": "Progress",
        "bottom": "--",
        "status": "aguardando",
        "meta": "",
        "bar_label": "dia",
        "pct": 0,
    }


def _resolve_tz(tz_name: str) -> ZoneInfo | timezone:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        try:
            return ZoneInfo(str(DEFAULT_PREFERENCES["timezone"]))
        except ZoneInfoNotFoundError:
            return timezone.utc


def _row_to_timer_state(row: dict | None, prefs_focus_min: int, prefs_break_min: int, local_date_iso: str) -> TimerState:
    if not row:
        return TimerState(
            mode="countdown",
            phase="idle",
            status="idle",
            focus_duration_seconds=prefs_focus_min * 60,
            break_duration_seconds=prefs_break_min * 60,
            local_date=local_date_iso,
        )
    return TimerState(
        mode=str(row["mode"]),
        phase=str(row["phase"]),
        status=str(row["status"]),
        focus_duration_seconds=int(row["focus_duration_seconds"]),
        break_duration_seconds=int(row["break_duration_seconds"]),
        accumulated_seconds=int(row["accumulated_seconds"]),
        phase_started_at_utc=row.get("phase_started_at_utc"),
        session_started_at_utc=row.get("session_started_at_utc"),
        local_date=str(row["local_date"]),
        block_id=row.get("block_id"),
        block_occurrence_date=row.get("block_occurrence_date"),
        project_id=row.get("project_id"),
        task_id=row.get("task_id"),
        activity_id=row.get("activity_id"),
        subject=str(row.get("subject") or ""),
        updated_at_utc=str(row.get("updated_at_utc") or ""),
    )


def _format_timer_task_label(row: dict | None, day_overrides: dict[int, dict]) -> str:
    if not row:
        return "Foco livre"
    act_name = (row.get("activity_name") or "").strip()
    subj = (row.get("subject") or "").strip()
    block_title = (row.get("block_title") or "").strip()
    block_id = row.get("block_id")
    if block_id is not None and not act_name and not subj:
        ovr = day_overrides.get(int(block_id))
        if ovr:
            act_name = (ovr.get("activity_name") or "").strip()
            subj = (ovr.get("custom_description") or "").strip()
    if act_name and subj and subj.lower() != act_name.lower():
        raw = f"{act_name} · {subj}"
    else:
        raw = act_name or subj or block_title or "Foco livre"
    return truncate_label(raw) or "Foco livre"


def _format_block_task_label(block: dict) -> str:
    act_name = (block.get("activity_name") or "").strip()
    desc = (block.get("custom_description") or "").strip()
    title = (block.get("title") or "").strip()
    if act_name and desc and desc.lower() != act_name.lower():
        raw = f"{act_name} · {desc}"
    else:
        raw = act_name or desc or title or "Bloco de estudo"
    return truncate_label(raw) or "Bloco de estudo"


def _pick_next_study_block(study_blocks: list[dict], now_minute: int) -> dict | None:
    pending = [
        b
        for b in study_blocks
        if b["included_in_goal"]
        and b["status"] in ("pending", "in_progress", "rescheduled")
        and b["remaining_minutes"] > 0
    ]
    if not pending:
        return None
    for b in pending:
        if b["status"] == "in_progress":
            return b
    for b in pending:
        s_min = b.get("start_minute")
        if s_min is not None and s_min <= now_minute < s_min + int(b["planned_minutes"]):
            return b
    for b in pending:
        s_min = b.get("start_minute")
        if s_min is not None and s_min >= now_minute:
            return b
    return pending[0]


def get_conky_status(
    profile_dir: Path | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Lê progress.db em modo estritamente somente-leitura e devolve dados prontos para o Conky."""
    db_path = resolve_db_path_readonly(profile_dir)
    if not db_path.is_file():
        return _fallback_payload()

    now = now_utc or utc_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    conn: sqlite3.Connection | None = None
    try:
        conn = _connect_readonly(db_path)
        stored_prefs = PreferencesRepository.get_all(conn)
        prefs = dict(DEFAULT_PREFERENCES)
        prefs.update(stored_prefs)
        if not stored_prefs:
            prefs_path = resolve_prefs_path_readonly(profile_dir)
            if prefs_path.is_file():
                try:
                    prefs.update(json.loads(prefs_path.read_text(encoding="utf-8")))
                except (OSError, json.JSONDecodeError):
                    pass

        tz = _resolve_tz(str(prefs.get("timezone") or DEFAULT_PREFERENCES["timezone"]))
        local_dt = now.astimezone(tz)
        today = local_dt.date()
        d_iso = today.isoformat()
        now_minute = local_dt.hour * 60 + local_dt.minute

        timer_row = TimerRepository.get_active(conn)
        blocks = RoutineRepository.list_blocks(conn, include_paused=False)
        b_exc = RoutineRepository.list_block_exceptions_for_range(conn, d_iso, d_iso)
        day_overrides = RoutineRepository.list_block_day_overrides_for_date(conn, d_iso)
        day_plan_state = RoutineRepository.get_day_plan_state(conn, d_iso)
        sessions = StudyRepository.list_sessions(conn, start_iso=d_iso, end_iso=d_iso)
    except (sqlite3.Error, ValueError):
        return _fallback_payload()
    finally:
        if conn is not None:
            conn.close()

    def_focus = max(1, int(prefs.get("timer_focus_minutes", DEFAULT_TIMER_FOCUS_MINUTES)))
    def_break = max(0, int(prefs.get("timer_break_minutes", DEFAULT_TIMER_BREAK_MINUTES)))
    state = _row_to_timer_state(timer_row, def_focus, def_break, d_iso)

    customized = bool(day_plan_state and day_plan_state.get("study_plan_customized"))
    block_by_id = {int(b["id"]): b for b in blocks}
    logged_by_block: dict[tuple[int, str], int] = {}
    sessions_by_block: dict[tuple[int, str], list[dict]] = {}
    for s in sessions:
        if s.get("block_id") is not None:
            occ_d = s.get("block_occurrence_date") or s["local_date"]
            key = (int(s["block_id"]), occ_d)
            logged_by_block[key] = logged_by_block.get(key, 0) + int(s["duration_minutes"])
            sessions_by_block.setdefault(key, []).append(s)

    study_blocks: list[dict[str, Any]] = []
    for occ in expand_routine_blocks(blocks, today, today, b_exc):
        if occ.extra["area"] != "study" or occ.status == "cancelled":
            continue
        tpl_block = block_by_id.get(occ.source_id, {})
        ovr = day_overrides.get(occ.source_id)
        if ovr and ovr.get("override_focus_minutes") is not None:
            planned_min = int(ovr["override_focus_minutes"])
        else:
            planned_min = int(occ.extra["duration_minutes"])

        occ_key = (occ.source_id, occ.original_date.isoformat())
        done_min = logged_by_block.get(occ_key, 0)
        blk_sessions = sessions_by_block.get(occ_key, [])
        remaining_min = max(0, planned_min - done_min)
        if occ.status == "skipped":
            eff_status = "skipped"
        elif done_min >= planned_min and planned_min > 0:
            eff_status = "completed"
        elif done_min > 0:
            eff_status = "in_progress"
        else:
            eff_status = occ.status

        if ovr is not None:
            eff_act_name = ovr.get("activity_name")
            eff_desc = ovr.get("custom_description") or ""
        else:
            eff_act_name = tpl_block.get("activity_name")
            eff_desc = (
                (blk_sessions[0].get("subject") or "")
                if blk_sessions
                else (occ.extra.get("default_detail") or tpl_block.get("default_detail") or "")
            )

        if ovr and ovr.get("included_in_goal") is not None:
            included_in_goal = bool(ovr["included_in_goal"])
        elif customized:
            included_in_goal = False
        else:
            included_in_goal = bool(tpl_block.get("counts_as_study", 1))

        if included_in_goal or done_min > 0:
            study_blocks.append(
                {
                    "block_id": occ.source_id,
                    "title": occ.title,
                    "start_minute": occ.start_minute,
                    "planned_minutes": planned_min,
                    "logged_minutes": done_min,
                    "remaining_minutes": remaining_min,
                    "activity_name": eff_act_name,
                    "custom_description": eff_desc,
                    "status": eff_status,
                    "included_in_goal": included_in_goal,
                }
            )

    study_blocks.sort(
        key=lambda x: (x["start_minute"] if x["start_minute"] is not None else 9999, x["title"])
    )

    total_blocks = sum(1 for b in study_blocks if b["included_in_goal"])
    completed_blocks = sum(
        1 for b in study_blocks if b["included_in_goal"] and b["status"] == "completed"
    )
    planned_focus_minutes = sum(
        int(b["planned_minutes"]) for b in study_blocks if b["included_in_goal"]
    )
    effective_minutes = sum(int(s["duration_minutes"]) for s in sessions)
    daily_pct = (
        min(100, int(round((effective_minutes * 100.0) / planned_focus_minutes)))
        if planned_focus_minutes > 0
        else (100 if effective_minutes > 0 else 0)
    )

    if total_blocks > 0:
        meta = f"{completed_blocks}/{total_blocks}"
    elif effective_minutes > 0:
        meta = format_minutes_hm(effective_minutes)
    else:
        meta = ""

    if state.phase == "focus":
        display_sec = compute_display_seconds(state, now)
        top, bottom, badge = format_big_time(display_sec)
        task = _format_timer_task_label(timer_row, day_overrides)
        if state.mode == "stopwatch":
            status = "pausa" if state.status == "paused" else "cronôm"
            bar_label = "dia"
            pct = daily_pct
        else:
            elapsed = compute_elapsed_seconds(state, now)
            target = phase_target_seconds(state)
            expired = is_phase_expired(state, now)
            pct = 100 if expired else min(100, int(round((elapsed * 100.0) / max(1, target))))
            status = "concluído" if expired else ("pausa" if state.status == "paused" else "foco")
            bar_label = "blc"
    elif state.phase == "break":
        display_sec = compute_display_seconds(state, now)
        top, bottom, badge = format_big_time(display_sec)
        elapsed = compute_elapsed_seconds(state, now)
        target = phase_target_seconds(state)
        expired = is_phase_expired(state, now)
        break_ready = state.status == "paused" and state.accumulated_seconds == 0
        task = "Descanso"
        if break_ready:
            status = "pronto"
        elif expired:
            status = "fim pausa"
        elif state.status == "paused":
            status = "pausa"
        else:
            status = "descanso"
        bar_label = "pau"
        pct = 100 if (target <= 0 or expired) else min(100, int(round((elapsed * 100.0) / target)))
    else:
        candidate = _pick_next_study_block(study_blocks, now_minute)
        if candidate is not None:
            top, bottom, badge = format_big_time(int(candidate["remaining_minutes"]) * 60)
            task = _format_block_task_label(candidate)
            if candidate["status"] == "in_progress":
                status = "em curso"
            elif candidate["start_minute"] is not None:
                status = f"próx {format_clock_minute(candidate['start_minute'])}"
            else:
                status = "pronto"
            bar_label = "dia"
            pct = daily_pct
        elif total_blocks > 0 and completed_blocks >= total_blocks:
            top, bottom, badge = "00", "00", ""
            task = "Meta concluída"
            status = "feito"
            bar_label = "dia"
            pct = 100
        else:
            top, bottom, badge = format_big_time(state.focus_duration_seconds)
            task = "Sem blocos hoje"
            status = "pronto"
            bar_label = "dia"
            pct = daily_pct

    return {
        "top": top,
        "badge": badge,
        "task": task,
        "bottom": bottom,
        "status": status,
        "meta": meta,
        "bar_label": bar_label,
        "pct": max(0, min(100, int(pct))),
    }


def _clean_line_value(value: Any) -> str:
    return str(value).replace("\r", " ").replace("\n", " ")


def format_kv(payload: dict[str, Any]) -> str:
    keys = ("top", "badge", "task", "bottom", "status", "meta", "bar_label", "pct")
    return "\n".join(f"{k}={_clean_line_value(payload.get(k, ''))}" for k in keys)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Status somente-leitura do Progress para Conky.")
    parser.add_argument("--profile-dir", type=Path, default=None, help="Diretório de perfil alternativo.")
    parser.add_argument("--json", action="store_true", help="Emite saída em JSON.")
    args = parser.parse_args(argv)

    payload = get_conky_status(profile_dir=args.profile_dir)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(format_kv(payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
