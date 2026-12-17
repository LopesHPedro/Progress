"""Migrações numeradas e seguras com backup pré-migração via API SQLite."""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
from pathlib import Path
from typing import Callable

from progress.constants import DEFAULT_WEEKLY_CALISTHENICS_GOAL, DEFAULT_WEEKLY_CARDIO_GOAL
from progress.domain.dates import local_today, normalize_search_text, utc_now_iso
from progress.storage.db import DatabaseManager

logger = logging.getLogger("progress.migrations")

MigrationFn = Callable[[sqlite3.Connection], None]


def _migrate_v1(conn: sqlite3.Connection) -> None:
    schema_sql = """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS preferences (
            key TEXT PRIMARY KEY,
            value_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK (kind IN ('project', 'course')),
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            counts_as_study INTEGER NOT NULL DEFAULT 1 CHECK (counts_as_study IN (0, 1)),
            archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
            created_at_utc TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_name_unique ON projects(lower(name));

        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'todo' CHECK (status IN ('todo', 'doing', 'done')),
            previous_status TEXT NOT NULL DEFAULT 'todo' CHECK (previous_status IN ('todo', 'doing')),
            position INTEGER NOT NULL DEFAULT 0,
            due_date TEXT,
            completed_at_utc TEXT,
            created_at_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_project_status ON tasks(project_id, status, position);
        CREATE INDEX IF NOT EXISTS idx_tasks_due_date ON tasks(due_date);

        CREATE TABLE IF NOT EXISTS task_checklist_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
            text TEXT NOT NULL,
            done INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
            position INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_checklist_task ON task_checklist_items(task_id, position);

        CREATE TABLE IF NOT EXISTS activities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            is_default INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
            archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1))
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_activities_name_unique ON activities(lower(name));

        CREATE TABLE IF NOT EXISTS routine_blocks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            series_group_id TEXT NOT NULL,
            title TEXT NOT NULL,
            area TEXT NOT NULL CHECK (area IN ('study', 'workout', 'rest', 'other')),
            weekdays_mask INTEGER NOT NULL CHECK (weekdays_mask >= 0 AND weekdays_mask <= 127),
            start_minute INTEGER CHECK (start_minute IS NULL OR (start_minute >= 0 AND start_minute < 1440)),
            duration_minutes INTEGER NOT NULL CHECK (duration_minutes >= 0),
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            activity_id INTEGER REFERENCES activities(id) ON DELETE SET NULL,
            counts_as_study INTEGER NOT NULL DEFAULT 1 CHECK (counts_as_study IN (0, 1)),
            effective_from TEXT NOT NULL,
            effective_until TEXT,
            paused INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
            position INTEGER NOT NULL DEFAULT 0,
            created_at_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_routine_blocks_eff ON routine_blocks(effective_from, effective_until);

        CREATE TABLE IF NOT EXISTS routine_block_exceptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            block_id INTEGER NOT NULL REFERENCES routine_blocks(id) ON DELETE CASCADE,
            original_date TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('skipped', 'cancelled', 'rescheduled', 'modified')),
            moved_to_date TEXT,
            override_start_minute INTEGER CHECK (override_start_minute IS NULL OR (override_start_minute >= 0 AND override_start_minute < 1440)),
            override_duration_minutes INTEGER CHECK (override_duration_minutes IS NULL OR override_duration_minutes >= 0),
            UNIQUE(block_id, original_date)
        );
        CREATE INDEX IF NOT EXISTS idx_block_exc_moved ON routine_block_exceptions(moved_to_date);

        CREATE TABLE IF NOT EXISTS area_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            area TEXT NOT NULL CHECK (area IN ('study', 'workout', 'hydration', 'nutrition', 'recovery')),
            effective_from TEXT NOT NULL,
            weekdays_mask INTEGER NOT NULL DEFAULT 127 CHECK (weekdays_mask >= 0 AND weekdays_mask <= 127),
            target_value INTEGER NOT NULL CHECK (target_value >= 0),
            unit TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
            criterion TEXT NOT NULL DEFAULT '',
            created_at_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_area_goals_lookup ON area_goals(area, effective_from);

        CREATE TABLE IF NOT EXISTS study_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            local_date TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
            project_id INTEGER REFERENCES projects(id) ON DELETE RESTRICT,
            activity_id INTEGER REFERENCES activities(id) ON DELETE RESTRICT,
            subject TEXT NOT NULL DEFAULT '',
            block_id INTEGER REFERENCES routine_blocks(id) ON DELETE SET NULL,
            block_occurrence_date TEXT,
            task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
            started_at_utc TEXT,
            ended_at_utc TEXT,
            tz_name TEXT NOT NULL,
            idempotency_key TEXT UNIQUE,
            created_at_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_study_date ON study_sessions(local_date);
        CREATE INDEX IF NOT EXISTS idx_study_proj_act ON study_sessions(project_id, activity_id);
        CREATE INDEX IF NOT EXISTS idx_study_block_occ ON study_sessions(block_id, block_occurrence_date);

        CREATE TABLE IF NOT EXISTS hydration_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            local_date TEXT NOT NULL,
            amount_ml INTEGER NOT NULL CHECK (amount_ml > 0),
            logged_at_utc TEXT NOT NULL,
            tz_name TEXT NOT NULL,
            idempotency_key TEXT UNIQUE
        );
        CREATE INDEX IF NOT EXISTS idx_hydration_date ON hydration_logs(local_date);

        CREATE TABLE IF NOT EXISTS meal_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            local_date TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            logged_at_utc TEXT NOT NULL,
            tz_name TEXT NOT NULL,
            idempotency_key TEXT UNIQUE
        );
        CREATE INDEX IF NOT EXISTS idx_meal_date ON meal_logs(local_date);

        CREATE TABLE IF NOT EXISTS sleep_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assigned_date TEXT NOT NULL,
            start_utc TEXT NOT NULL,
            end_utc TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
            tz_name TEXT NOT NULL,
            readiness_rating INTEGER CHECK (readiness_rating IS NULL OR (readiness_rating >= 1 AND readiness_rating <= 5)),
            notes TEXT NOT NULL DEFAULT '',
            created_at_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sleep_date ON sleep_logs(assigned_date);

        CREATE TABLE IF NOT EXISTS rest_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            local_date TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('planned_rest', 'break')),
            duration_minutes INTEGER NOT NULL DEFAULT 0 CHECK (duration_minutes >= 0),
            confirmed INTEGER NOT NULL DEFAULT 1 CHECK (confirmed IN (0, 1)),
            notes TEXT NOT NULL DEFAULT '',
            logged_at_utc TEXT NOT NULL,
            tz_name TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_rest_date ON rest_logs(local_date, kind);

        CREATE TABLE IF NOT EXISTS custom_habits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            unit TEXT NOT NULL CHECK (unit IN ('check', 'minutes', 'count')),
            linked_area TEXT CHECK (linked_area IS NULL OR linked_area IN ('study', 'workout', 'hydration', 'nutrition', 'recovery')),
            archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
            created_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS custom_habit_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            habit_id INTEGER NOT NULL REFERENCES custom_habits(id) ON DELETE CASCADE,
            effective_from TEXT NOT NULL,
            weekdays_mask INTEGER NOT NULL DEFAULT 127 CHECK (weekdays_mask >= 0 AND weekdays_mask <= 127),
            target_value INTEGER NOT NULL CHECK (target_value >= 0)
        );
        CREATE INDEX IF NOT EXISTS idx_habit_goals_lookup ON custom_habit_goals(habit_id, effective_from);

        CREATE TABLE IF NOT EXISTS custom_habit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            habit_id INTEGER NOT NULL REFERENCES custom_habits(id) ON DELETE CASCADE,
            local_date TEXT NOT NULL,
            value INTEGER NOT NULL CHECK (value > 0),
            logged_at_utc TEXT NOT NULL,
            tz_name TEXT NOT NULL,
            idempotency_key TEXT UNIQUE
        );
        CREATE INDEX IF NOT EXISTS idx_habit_logs_date ON custom_habit_logs(habit_id, local_date);

        CREATE TABLE IF NOT EXISTS workout_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            modality TEXT NOT NULL CHECK (modality IN ('calisthenics', 'jump_rope', 'cycling', 'mixed')),
            notes TEXT NOT NULL DEFAULT '',
            archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
            created_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS workout_template_exercises (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            template_id INTEGER NOT NULL REFERENCES workout_templates(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            variation TEXT NOT NULL DEFAULT '',
            position INTEGER NOT NULL DEFAULT 0,
            unit TEXT NOT NULL CHECK (unit IN ('reps', 'seconds', 'meters')),
            target_sets INTEGER NOT NULL DEFAULT 3 CHECK (target_sets > 0),
            target_value INTEGER NOT NULL DEFAULT 10 CHECK (target_value >= 0),
            rest_seconds INTEGER NOT NULL DEFAULT 60 CHECK (rest_seconds >= 0),
            instructions TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_wte_template ON workout_template_exercises(template_id, position);

        CREATE TABLE IF NOT EXISTS workout_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            template_id INTEGER REFERENCES workout_templates(id) ON DELETE SET NULL,
            template_name_snapshot TEXT NOT NULL,
            modality TEXT NOT NULL CHECK (modality IN ('calisthenics', 'jump_rope', 'cycling', 'mixed')),
            local_date TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('in_progress', 'completed', 'partial')),
            started_at_utc TEXT NOT NULL,
            ended_at_utc TEXT,
            tz_name TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 0 CHECK (duration_minutes >= 0),
            distance_meters INTEGER NOT NULL DEFAULT 0 CHECK (distance_meters >= 0),
            notes TEXT NOT NULL DEFAULT '',
            idempotency_key TEXT UNIQUE
        );
        CREATE INDEX IF NOT EXISTS idx_workout_sessions_date ON workout_sessions(local_date, status);

        CREATE TABLE IF NOT EXISTS workout_session_exercises (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL REFERENCES workout_sessions(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            variation TEXT NOT NULL DEFAULT '',
            position INTEGER NOT NULL DEFAULT 0,
            unit TEXT NOT NULL CHECK (unit IN ('reps', 'seconds', 'meters')),
            prescribed_sets INTEGER NOT NULL DEFAULT 3,
            prescribed_value INTEGER NOT NULL DEFAULT 0,
            prescribed_rest_seconds INTEGER NOT NULL DEFAULT 60,
            instructions TEXT NOT NULL DEFAULT '',
            skipped INTEGER NOT NULL DEFAULT 0 CHECK (skipped IN (0, 1))
        );
        CREATE INDEX IF NOT EXISTS idx_wse_session ON workout_session_exercises(session_id, position);

        CREATE TABLE IF NOT EXISTS workout_session_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_exercise_id INTEGER NOT NULL REFERENCES workout_session_exercises(id) ON DELETE CASCADE,
            set_number INTEGER NOT NULL CHECK (set_number > 0),
            actual_value INTEGER NOT NULL CHECK (actual_value >= 0),
            rest_seconds INTEGER NOT NULL DEFAULT 0 CHECK (rest_seconds >= 0),
            effort_seconds INTEGER NOT NULL DEFAULT 0 CHECK (effort_seconds >= 0),
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_wss_ex ON workout_session_sets(session_exercise_id, set_number);

        CREATE TABLE IF NOT EXISTS calendar_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            series_group_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            all_day INTEGER NOT NULL DEFAULT 0 CHECK (all_day IN (0, 1)),
            start_date TEXT NOT NULL,
            end_date_exclusive TEXT NOT NULL,
            start_minute INTEGER CHECK (start_minute IS NULL OR (start_minute >= 0 AND start_minute < 1440)),
            end_minute INTEGER CHECK (end_minute IS NULL OR (end_minute >= 0 AND end_minute <= 1440)),
            recurrence_rule TEXT NOT NULL DEFAULT 'none' CHECK (recurrence_rule IN ('none', 'daily', 'weekly', 'monthly')),
            weekdays_mask INTEGER NOT NULL DEFAULT 0,
            month_day INTEGER,
            recurrence_until TEXT,
            created_at_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cal_events_dates ON calendar_events(start_date, end_date_exclusive);

        CREATE TABLE IF NOT EXISTS calendar_event_exceptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL REFERENCES calendar_events(id) ON DELETE CASCADE,
            original_date TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('cancelled', 'rescheduled', 'modified')),
            moved_to_date TEXT,
            override_title TEXT,
            override_start_minute INTEGER,
            override_end_minute INTEGER,
            UNIQUE(event_id, original_date)
        );
        CREATE INDEX IF NOT EXISTS idx_cal_exc_moved ON calendar_event_exceptions(moved_to_date);

        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            body_markdown TEXT NOT NULL DEFAULT '',
            pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
            archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_notes_updated ON notes(pinned DESC, updated_at_utc DESC);

        CREATE TABLE IF NOT EXISTS note_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
            entity_type TEXT NOT NULL CHECK (entity_type IN ('project', 'task', 'workout_session', 'study_session', 'journal_date')),
            entity_id TEXT NOT NULL,
            UNIQUE(note_id, entity_type, entity_id)
        );
        CREATE INDEX IF NOT EXISTS idx_note_links_entity ON note_links(entity_type, entity_id);

        CREATE TABLE IF NOT EXISTS journal_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            local_date TEXT NOT NULL,
            body TEXT NOT NULL DEFAULT '',
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            activity_id INTEGER REFERENCES activities(id) ON DELETE SET NULL,
            is_draft INTEGER NOT NULL DEFAULT 0 CHECK (is_draft IN (0, 1)),
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_journal_date ON journal_entries(local_date);

        CREATE TABLE IF NOT EXISTS missions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            period_type TEXT NOT NULL CHECK (period_type IN ('daily', 'weekly')),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            metric_type TEXT NOT NULL CHECK (metric_type IN ('study_minutes', 'study_days', 'workout_sessions', 'plan_adherence', 'manual')),
            target_value INTEGER NOT NULL CHECK (target_value > 0),
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            activity_id INTEGER REFERENCES activities(id) ON DELETE SET NULL,
            archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
            created_at_utc TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_missions_period ON missions(period_start, period_end, archived);

        CREATE TABLE IF NOT EXISTS mission_manual_evidences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mission_id INTEGER NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
            local_date TEXT NOT NULL,
            description TEXT NOT NULL,
            note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
            created_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS badges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            badge_key TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK (kind IN ('mission', 'achievement')),
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            earned_date TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0, 1))
        );

        CREATE TABLE IF NOT EXISTS skills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            unit TEXT NOT NULL,
            linked_activity_id INTEGER REFERENCES activities(id) ON DELETE SET NULL,
            linked_modality TEXT,
            created_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS skill_milestones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            skill_id INTEGER NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
            local_date TEXT NOT NULL,
            value INTEGER NOT NULL CHECK (value >= 0),
            description TEXT NOT NULL,
            note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
            created_at_utc TEXT NOT NULL
        );
        """
    for stmt in schema_sql.split(";"):
        s = stmt.strip()
        if s:
            conn.execute(s)


def _migrate_v2(conn: sqlite3.Connection) -> None:
    v2_sql = """
        CREATE TABLE IF NOT EXISTS active_timer_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            mode TEXT NOT NULL CHECK (mode IN ('countdown', 'stopwatch')),
            phase TEXT NOT NULL CHECK (phase IN ('idle', 'focus', 'break')),
            status TEXT NOT NULL CHECK (status IN ('idle', 'running', 'paused')),
            focus_duration_seconds INTEGER NOT NULL CHECK (focus_duration_seconds > 0),
            break_duration_seconds INTEGER NOT NULL CHECK (break_duration_seconds >= 0),
            accumulated_seconds INTEGER NOT NULL DEFAULT 0 CHECK (accumulated_seconds >= 0),
            phase_started_at_utc TEXT,
            session_started_at_utc TEXT,
            local_date TEXT NOT NULL,
            block_id INTEGER REFERENCES routine_blocks(id) ON DELETE SET NULL,
            block_occurrence_date TEXT,
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
            activity_id INTEGER REFERENCES activities(id) ON DELETE SET NULL,
            subject TEXT NOT NULL DEFAULT '',
            updated_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS routine_block_day_overrides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            block_id INTEGER NOT NULL REFERENCES routine_blocks(id) ON DELETE CASCADE,
            occurrence_date TEXT NOT NULL,
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
            activity_id INTEGER REFERENCES activities(id) ON DELETE SET NULL,
            custom_description TEXT NOT NULL DEFAULT '',
            updated_at_utc TEXT NOT NULL,
            UNIQUE(block_id, occurrence_date)
        );
        CREATE INDEX IF NOT EXISTS idx_block_day_override_date
            ON routine_block_day_overrides(occurrence_date);
    """
    for stmt in v2_sql.split(";"):
        s = stmt.strip()
        if s:
            conn.execute(s)


def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _migrate_v3(conn: sqlite3.Connection) -> None:
    # Novos campos em tabelas existentes (idempotente)
    _add_column_if_missing(conn, "routine_blocks", "focus_minutes", "INTEGER")
    _add_column_if_missing(conn, "routine_blocks", "break_minutes", "INTEGER")
    _add_column_if_missing(conn, "routine_blocks", "workout_template_id", "INTEGER")
    _add_column_if_missing(conn, "routine_blocks", "workout_modality", "TEXT")
    _add_column_if_missing(conn, "routine_blocks", "single_date", "TEXT")
    _add_column_if_missing(conn, "routine_blocks", "deleted", "INTEGER NOT NULL DEFAULT 0")

    _add_column_if_missing(conn, "routine_block_day_overrides", "included_in_goal", "INTEGER")
    _add_column_if_missing(conn, "routine_block_day_overrides", "override_focus_minutes", "INTEGER")

    _add_column_if_missing(conn, "meal_logs", "meal_slot_key", "TEXT")
    _add_column_if_missing(conn, "calendar_events", "priority", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "calendar_events", "completed", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "calendar_events", "origin_type", "TEXT NOT NULL DEFAULT 'calendar'")

    _add_column_if_missing(conn, "projects", "deleted", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "tasks", "sprint", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing(conn, "tasks", "planned_date", "TEXT")

    _add_column_if_missing(conn, "workout_sessions", "rpe", "INTEGER")
    _add_column_if_missing(conn, "workout_sessions", "jumps_count", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "workout_sessions", "custom_modality", "TEXT NOT NULL DEFAULT ''")

    _add_column_if_missing(conn, "notes", "notebook_id", "INTEGER")
    _add_column_if_missing(conn, "notes", "position", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "notes", "paper_type", "TEXT NOT NULL DEFAULT 'plain'")
    _add_column_if_missing(conn, "notes", "canvas_json", "TEXT NOT NULL DEFAULT ''")

    v3_sql = """
        CREATE TABLE IF NOT EXISTS day_plan_state (
            local_date TEXT PRIMARY KEY,
            study_plan_customized INTEGER NOT NULL DEFAULT 0 CHECK (study_plan_customized IN (0, 1)),
            hydration_goal_ml INTEGER,
            nutrition_goal INTEGER,
            workout_goal INTEGER,
            sleep_goal_minutes INTEGER
        );

        CREATE TABLE IF NOT EXISTS sleep_goal_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            effective_from TEXT NOT NULL UNIQUE,
            weekdays_mask INTEGER NOT NULL DEFAULT 127 CHECK (weekdays_mask >= 0 AND weekdays_mask <= 127),
            target_minutes INTEGER NOT NULL CHECK (target_minutes >= 0),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
            created_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS notebooks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
            position INTEGER NOT NULL DEFAULT 0,
            created_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS journal_daily_checkins (
            local_date TEXT PRIMARY KEY,
            mood INTEGER CHECK (mood IS NULL OR (mood >= 1 AND mood <= 5)),
            energy INTEGER CHECK (energy IS NULL OR (energy >= 1 AND energy <= 5)),
            good_items_json TEXT NOT NULL DEFAULT '[]',
            reflection TEXT NOT NULL DEFAULT '',
            updated_at_utc TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_tasks_planned_date ON tasks(planned_date);
        CREATE INDEX IF NOT EXISTS idx_notes_notebook ON notes(notebook_id, archived, position);
    """
    for stmt in v3_sql.split(";"):
        s = stmt.strip()
        if s:
            conn.execute(s)


def _resolve_legacy_project_activity(
    conn: sqlite3.Connection,
    project_id: int,
    project_name: str,
    cache: dict[int, tuple[int, bool]],
) -> tuple[int, bool]:
    """
    Resolve ou cria a atividade correspondente a um projeto legado.
    Nunca funde históricos distintos automaticamente se já existir uma atividade
    com o mesmo nome usada sem vínculo com esse projeto.
    Retorna (activity_id, conflict_renamed).
    """
    if project_id in cache:
        return cache[project_id]

    mapped = conn.execute(
        "SELECT id FROM activities WHERE source_legacy_project_id = ?",
        (project_id,),
    ).fetchone()
    if mapped:
        res = (int(mapped["id"]), False)
        cache[project_id] = res
        return res

    clean_name = project_name.strip() or f"Atividade #{project_id}"
    existing = conn.execute(
        "SELECT id, source_legacy_project_id FROM activities WHERE lower(name) = lower(?)",
        (clean_name,),
    ).fetchone()
    if existing:
        ex_id = int(existing["id"])
        has_distinct_history = conn.execute(
            """
            SELECT 1 FROM study_sessions
            WHERE activity_id = ? AND (project_id IS NULL OR project_id != ?)
            LIMIT 1
            """,
            (ex_id, project_id),
        ).fetchone() is not None
        if not has_distinct_history and existing["source_legacy_project_id"] is None:
            conn.execute(
                "UPDATE activities SET source_legacy_project_id = ? WHERE id = ?",
                (project_id, ex_id),
            )
            res = (ex_id, False)
            cache[project_id] = res
            return res

        # Conflito de nome com histórico independente: criar nome distinto revisável
        suffix_idx = 0
        while True:
            cand = f"{clean_name} (legado)" if suffix_idx == 0 else f"{clean_name} (legado {suffix_idx + 1})"
            taken = conn.execute(
                "SELECT id FROM activities WHERE lower(name) = lower(?)",
                (cand,),
            ).fetchone()
            if not taken:
                cur = conn.execute(
                    "INSERT INTO activities (name, is_default, archived, source_legacy_project_id) VALUES (?, 0, 0, ?)",
                    (cand, project_id),
                )
                res = (int(cur.lastrowid), True)
                cache[project_id] = res
                return res
            suffix_idx += 1

    cur = conn.execute(
        "INSERT INTO activities (name, is_default, archived, source_legacy_project_id) VALUES (?, 0, 0, ?)",
        (clean_name, project_id),
    )
    res = (int(cur.lastrowid), False)
    cache[project_id] = res
    return res


def _join_unique_parts(parts: list[str]) -> str:
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        clean = (p or "").strip()
        if not clean:
            continue
        low = clean.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(clean)
    return " · ".join(out)


def _migrate_v4(conn: sqlite3.Connection) -> None:
    """
    Migração v4:
    - Cria acervo recuperável de Projetos/Kanban (sem apagar tabelas antigas);
    - Converte classificações antigas de projeto em Atividade + Detalhe sem perder/duplicar históricos;
    - Adiciona colunas de catálogo de 66 exercícios, grupos de calistenia e corda manual.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS legacy_projects_archive (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            archived_at_utc TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )
        """
    )

    _add_column_if_missing(conn, "activities", "last_used_at_utc", "TEXT")
    _add_column_if_missing(conn, "activities", "source_legacy_project_id", "INTEGER")

    _add_column_if_missing(conn, "study_sessions", "legacy_migration_json", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing(conn, "study_sessions", "needs_review", "INTEGER NOT NULL DEFAULT 0")

    _add_column_if_missing(conn, "routine_blocks", "default_detail", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing(conn, "routine_blocks", "legacy_migration_json", "TEXT NOT NULL DEFAULT ''")

    _add_column_if_missing(conn, "routine_block_day_overrides", "legacy_migration_json", "TEXT NOT NULL DEFAULT ''")

    _add_column_if_missing(conn, "tasks", "migrated_event_id", "INTEGER")
    _add_column_if_missing(conn, "tasks", "migration_dismissed", "INTEGER NOT NULL DEFAULT 0")

    for tbl in ("workout_template_exercises", "workout_session_exercises"):
        _add_column_if_missing(conn, tbl, "group_id", "INTEGER NOT NULL DEFAULT 0")
        _add_column_if_missing(conn, tbl, "group_name", "TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, tbl, "group_rest_seconds", "INTEGER NOT NULL DEFAULT 90")
        _add_column_if_missing(conn, tbl, "canonical_key", "TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, tbl, "is_rope_interval", "INTEGER NOT NULL DEFAULT 0")

    _add_column_if_missing(conn, "workout_sessions", "duration_minutes_exact", "REAL")
    _add_column_if_missing(conn, "workout_sessions", "active_minutes", "REAL")
    _add_column_if_missing(conn, "workout_sessions", "rest_minutes", "REAL")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS exercise_catalog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical_key TEXT NOT NULL,
            equipment TEXT NOT NULL,
            name_en TEXT NOT NULL,
            name_pt TEXT NOT NULL,
            aliases TEXT NOT NULL DEFAULT '',
            level TEXT NOT NULL,
            muscles TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '—',
            is_fundamental INTEGER NOT NULL DEFAULT 0 CHECK (is_fundamental IN (0, 1)),
            fundamental_group TEXT NOT NULL DEFAULT '',
            default_unit TEXT NOT NULL DEFAULT 'reps' CHECK (default_unit IN ('reps', 'seconds')),
            is_custom INTEGER NOT NULL DEFAULT 0 CHECK (is_custom IN (0, 1)),
            UNIQUE(canonical_key, equipment)
        )
        """
    )

    now = utc_now_iso()

    # Preservar cópia recuperável integral de Projetos, Tarefas, Checklists e NoteLinks antes de migrar
    has_archive = conn.execute("SELECT COUNT(*) FROM legacy_projects_archive").fetchone()[0] > 0
    if not has_archive:
        proj_rows = [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id ASC").fetchall()]
        task_rows = [dict(r) for r in conn.execute("SELECT * FROM tasks ORDER BY id ASC").fetchall()]
        chk_rows = [dict(r) for r in conn.execute("SELECT * FROM task_checklist_items ORDER BY id ASC").fetchall()]
        nl_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM note_links WHERE entity_type IN ('project', 'task') ORDER BY id ASC"
            ).fetchall()
        ]
        if proj_rows or task_rows or chk_rows or nl_rows:
            payload = {
                "projects": proj_rows,
                "tasks": task_rows,
                "task_checklist_items": chk_rows,
                "legacy_note_links": nl_rows,
            }
            conn.execute(
                "INSERT INTO legacy_projects_archive (archived_at_utc, payload_json) VALUES (?, ?)",
                (now, json.dumps(payload, ensure_ascii=False)),
            )

    proj_act_cache: dict[int, tuple[int, bool]] = {}

    # 1. Sessões de estudo antigas vinculadas a projeto -> Atividade + Detalhe (sem alterar datas/minutos)
    sess_rows = conn.execute(
        """
        SELECT s.id, s.project_id, s.activity_id, s.task_id, s.subject,
               p.name AS project_name, a.name AS activity_name, t.title AS task_title
        FROM study_sessions s
        LEFT JOIN projects p ON p.id = s.project_id
        LEFT JOIN activities a ON a.id = s.activity_id
        LEFT JOIN tasks t ON t.id = s.task_id
        WHERE s.project_id IS NOT NULL AND s.legacy_migration_json = ''
        ORDER BY s.id ASC
        """
    ).fetchall()
    for sr in sess_rows:
        pid = int(sr["project_id"])
        pname = str(sr["project_name"] or f"Projeto #{pid}")
        orig_aid = sr["activity_id"]
        orig_act_name = str(sr["activity_name"] or "")
        task_title = str(sr["task_title"] or "")
        orig_subj = str(sr["subject"] or "")

        orig_snapshot = {
            "project_id": pid,
            "project_name": pname,
            "activity_id": orig_aid,
            "activity_name": orig_act_name,
            "task_id": sr["task_id"],
            "task_title": task_title,
            "subject": orig_subj,
        }
        new_aid, conflict_renamed = _resolve_legacy_project_activity(conn, pid, pname, proj_act_cache)
        extra_act = orig_act_name if orig_act_name and orig_act_name.lower() != pname.lower() else ""
        new_detail = _join_unique_parts([orig_subj, task_title, extra_act])
        ambiguous = 1 if (conflict_renamed or (orig_aid is not None and int(orig_aid) != new_aid and bool(extra_act))) else 0

        conn.execute(
            """
            UPDATE study_sessions
            SET activity_id = ?, subject = ?, project_id = NULL, task_id = NULL,
                legacy_migration_json = ?, needs_review = ?
            WHERE id = ?
            """,
            (new_aid, new_detail, json.dumps(orig_snapshot, ensure_ascii=False), ambiguous, int(sr["id"])),
        )

    # 2. Blocos da rotina com project_id -> activity_id + default_detail
    blk_rows = conn.execute(
        """
        SELECT b.id, b.project_id, b.activity_id, b.default_detail,
               p.name AS project_name, a.name AS activity_name
        FROM routine_blocks b
        LEFT JOIN projects p ON p.id = b.project_id
        LEFT JOIN activities a ON a.id = b.activity_id
        WHERE b.project_id IS NOT NULL AND b.legacy_migration_json = ''
        """
    ).fetchall()
    for br in blk_rows:
        pid = int(br["project_id"])
        pname = str(br["project_name"] or f"Projeto #{pid}")
        orig_aid = br["activity_id"]
        orig_act_name = str(br["activity_name"] or "")
        orig_det = str(br["default_detail"] or "")
        snap = {
            "project_id": pid,
            "project_name": pname,
            "activity_id": orig_aid,
            "activity_name": orig_act_name,
            "default_detail": orig_det,
        }
        new_aid, _ = _resolve_legacy_project_activity(conn, pid, pname, proj_act_cache)
        extra_act = orig_act_name if orig_act_name and orig_act_name.lower() != pname.lower() else ""
        new_det = _join_unique_parts([orig_det, extra_act])
        conn.execute(
            """
            UPDATE routine_blocks
            SET activity_id = ?, default_detail = ?, project_id = NULL, legacy_migration_json = ?
            WHERE id = ?
            """,
            (new_aid, new_det, json.dumps(snap, ensure_ascii=False), int(br["id"])),
        )

    # 3. Sobrescritas diárias de bloco
    ovr_rows = conn.execute(
        """
        SELECT o.id, o.project_id, o.activity_id, o.task_id, o.custom_description,
               p.name AS project_name, a.name AS activity_name, t.title AS task_title
        FROM routine_block_day_overrides o
        LEFT JOIN projects p ON p.id = o.project_id
        LEFT JOIN activities a ON a.id = o.activity_id
        LEFT JOIN tasks t ON t.id = o.task_id
        WHERE o.project_id IS NOT NULL AND o.legacy_migration_json = ''
        """
    ).fetchall()
    for ovr in ovr_rows:
        pid = int(ovr["project_id"])
        pname = str(ovr["project_name"] or f"Projeto #{pid}")
        orig_aid = ovr["activity_id"]
        orig_act_name = str(ovr["activity_name"] or "")
        task_title = str(ovr["task_title"] or "")
        orig_desc = str(ovr["custom_description"] or "")
        snap = {
            "project_id": pid,
            "project_name": pname,
            "activity_id": orig_aid,
            "activity_name": orig_act_name,
            "task_id": ovr["task_id"],
            "task_title": task_title,
            "custom_description": orig_desc,
        }
        new_aid, _ = _resolve_legacy_project_activity(conn, pid, pname, proj_act_cache)
        extra_act = orig_act_name if orig_act_name and orig_act_name.lower() != pname.lower() else ""
        new_desc = _join_unique_parts([orig_desc, task_title, extra_act])
        conn.execute(
            """
            UPDATE routine_block_day_overrides
            SET activity_id = ?, custom_description = ?, project_id = NULL, task_id = NULL,
                legacy_migration_json = ?
            WHERE id = ?
            """,
            (new_aid, new_desc, json.dumps(snap, ensure_ascii=False), int(ovr["id"])),
        )

    # 4. Estado ativo do temporizador
    ts_row = conn.execute(
        """
        SELECT ts.*, p.name AS project_name, t.title AS task_title, a.name AS activity_name
        FROM active_timer_state ts
        LEFT JOIN projects p ON p.id = ts.project_id
        LEFT JOIN tasks t ON t.id = ts.task_id
        LEFT JOIN activities a ON a.id = ts.activity_id
        WHERE ts.id = 1 AND ts.project_id IS NOT NULL
        """
    ).fetchone()
    if ts_row:
        pid = int(ts_row["project_id"])
        pname = str(ts_row["project_name"] or f"Projeto #{pid}")
        orig_act_name = str(ts_row["activity_name"] or "")
        task_title = str(ts_row["task_title"] or "")
        orig_subj = str(ts_row["subject"] or "")
        new_aid, _ = _resolve_legacy_project_activity(conn, pid, pname, proj_act_cache)
        extra_act = orig_act_name if orig_act_name and orig_act_name.lower() != pname.lower() else ""
        new_subj = _join_unique_parts([orig_subj, task_title, extra_act])
        conn.execute(
            "UPDATE active_timer_state SET activity_id = ?, subject = ?, project_id = NULL, task_id = NULL WHERE id = 1",
            (new_aid, new_subj),
        )

    # 5. Missões e entradas do Diário com project_id
    for tbl in ("missions", "journal_entries"):
        rows = conn.execute(
            f"SELECT tbl.id, tbl.project_id, tbl.activity_id, p.name AS project_name FROM {tbl} tbl LEFT JOIN projects p ON p.id = tbl.project_id WHERE tbl.project_id IS NOT NULL"
        ).fetchall()
        for r in rows:
            pid = int(r["project_id"])
            pname = str(r["project_name"] or f"Projeto #{pid}")
            new_aid, _ = _resolve_legacy_project_activity(conn, pid, pname, proj_act_cache)
            target_aid = int(r["activity_id"]) if r["activity_id"] is not None else new_aid
            conn.execute(
                f"UPDATE {tbl} SET activity_id = ?, project_id = NULL WHERE id = ?",
                (target_aid, int(r["id"])),
            )

    # 6. Preservar datas de selos já obtidos migrando chaves tier:hours:proj:{pid}:{tier} -> tier:hours:act:{aid}:{tier}
    for pid, (new_aid, _) in proj_act_cache.items():
        prefix = f"tier:hours:proj:{pid}:"
        b_rows = conn.execute(
            "SELECT * FROM badges WHERE badge_key LIKE ?",
            (f"{prefix}%",),
        ).fetchall()
        for br in b_rows:
            tier_part = str(br["badge_key"])[len(prefix):]
            new_key = f"tier:hours:act:{new_aid}:{tier_part}"
            exists = conn.execute("SELECT id FROM badges WHERE badge_key = ?", (new_key,)).fetchone()
            if not exists:
                conn.execute("UPDATE badges SET badge_key = ? WHERE id = ?", (new_key, int(br["id"])))
            else:
                conn.execute("DELETE FROM badges WHERE id = ?", (int(br["id"]),))

    # Migrar tier:hours:act:programacao:{tier} para o id real da atividade Programação se existir
    prog_act = conn.execute("SELECT id FROM activities WHERE lower(name) = lower('Programação')").fetchone()
    if prog_act:
        paid = int(prog_act["id"])
        p_rows = conn.execute(
            "SELECT * FROM badges WHERE badge_key LIKE 'tier:hours:act:programacao:%'"
        ).fetchall()
        for pr in p_rows:
            tier_part = str(pr["badge_key"]).split(":")[-1]
            new_key = f"tier:hours:act:{paid}:{tier_part}"
            exists = conn.execute("SELECT id FROM badges WHERE badge_key = ?", (new_key,)).fetchone()
            if not exists:
                conn.execute("UPDATE badges SET badge_key = ? WHERE id = ?", (new_key, int(pr["id"])))
            else:
                conn.execute("DELETE FROM badges WHERE id = ?", (int(pr["id"]),))

    # 7. Limpar vínculos órfãos de note_links (acervo original preservado em legacy_projects_archive)
    conn.execute("DELETE FROM note_links WHERE entity_type IN ('project', 'task')")

    # 8. Preencher last_used_at_utc em activities a partir das sessões existentes
    conn.execute(
        """
        UPDATE activities
        SET last_used_at_utc = (
            SELECT MAX(s.created_at_utc) FROM study_sessions s WHERE s.activity_id = activities.id
        )
        WHERE last_used_at_utc IS NULL
        """
    )


def _map_legacy_workout_to_v5_modality(row: sqlite3.Row) -> str:
    raw_custom = normalize_search_text(str(row["custom_modality"] or ""))
    raw_name = normalize_search_text(str(row["template_name_snapshot"] or ""))
    raw_mod = str(row["modality"] or "").strip().lower()
    combined = f"{raw_custom} {raw_name}".strip()

    if raw_mod == "cycling" or any(k in combined for k in ("bike", "bicicl", "cicl", "pedal")):
        return "bike"
    if raw_mod == "jump_rope" or "corda" in combined or "rope" in combined:
        return "rope"
    if any(k in combined for k in ("corrid", "running", "trote")):
        return "running"
    if raw_mod == "calisthenics":
        return "calisthenics"
    if int(row["distance_meters"] or 0) > 0:
        return "running"
    return "calisthenics"


def _migrate_v5(conn: sqlite3.Connection) -> None:
    """
    Migração v5:
    - Cria acervo recuperável (legacy_v5_archive) sem apagar tabelas antigas;
    - Introduz marcações simplificadas de treino (daily_workout_marks) e metas semanais (workout_weekly_goals);
    - Converte exclusivamente treinos concluídos/parciais em marcações diárias;
    - Encerra blocos recorrentes legados não-estudo para frente mantendo histórico passado.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS legacy_v5_archive (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            archived_at_utc TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS daily_workout_marks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            local_date TEXT NOT NULL,
            modality TEXT NOT NULL CHECK (modality IN ('calisthenics', 'running', 'rope', 'bike')),
            created_at_utc TEXT NOT NULL,
            UNIQUE(local_date, modality)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_daily_workout_marks_date ON daily_workout_marks(local_date)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS workout_weekly_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            effective_from TEXT NOT NULL UNIQUE,
            calisthenics_target INTEGER NOT NULL DEFAULT 3 CHECK (calisthenics_target >= 0 AND calisthenics_target <= 7),
            cardio_target INTEGER NOT NULL DEFAULT 3 CHECK (cardio_target >= 0 AND cardio_target <= 7),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
            created_at_utc TEXT NOT NULL
        )
        """
    )

    now = utc_now_iso()
    tz_pref = conn.execute("SELECT value_json FROM preferences WHERE key = 'timezone'").fetchone()
    tz_name = "America/Sao_Paulo"
    if tz_pref and tz_pref["value_json"]:
        try:
            tz_name = str(json.loads(tz_pref["value_json"]) or tz_name)
        except Exception:
            pass
    t_day = local_today(tz_name)
    today_iso = t_day.isoformat()
    yesterday_iso = date_from_ordinal_delta(t_day, -1).isoformat()

    # 1. Cópia recuperável integral dos módulos aposentados (Cadernos, Treinos detalhados, Missões, Habilidades e blocos não-estudo)
    has_archive = conn.execute("SELECT COUNT(*) FROM legacy_v5_archive").fetchone()[0] > 0
    if not has_archive:
        archive_payload = {
            "notebooks": [dict(r) for r in conn.execute("SELECT * FROM notebooks ORDER BY id ASC").fetchall()],
            "notes": [dict(r) for r in conn.execute("SELECT * FROM notes ORDER BY id ASC").fetchall()],
            "note_links": [dict(r) for r in conn.execute("SELECT * FROM note_links ORDER BY id ASC").fetchall()],
            "workout_templates": [dict(r) for r in conn.execute("SELECT * FROM workout_templates ORDER BY id ASC").fetchall()],
            "workout_template_exercises": [dict(r) for r in conn.execute("SELECT * FROM workout_template_exercises ORDER BY id ASC").fetchall()],
            "workout_sessions": [dict(r) for r in conn.execute("SELECT * FROM workout_sessions ORDER BY id ASC").fetchall()],
            "workout_session_exercises": [dict(r) for r in conn.execute("SELECT * FROM workout_session_exercises ORDER BY id ASC").fetchall()],
            "workout_session_sets": [dict(r) for r in conn.execute("SELECT * FROM workout_session_sets ORDER BY id ASC").fetchall()],
            "missions": [dict(r) for r in conn.execute("SELECT * FROM missions ORDER BY id ASC").fetchall()],
            "mission_manual_evidences": [dict(r) for r in conn.execute("SELECT * FROM mission_manual_evidences ORDER BY id ASC").fetchall()],
            "skills": [dict(r) for r in conn.execute("SELECT * FROM skills ORDER BY id ASC").fetchall()],
            "skill_milestones": [dict(r) for r in conn.execute("SELECT * FROM skill_milestones ORDER BY id ASC").fetchall()],
            "legacy_non_study_blocks": [
                dict(r) for r in conn.execute("SELECT * FROM routine_blocks WHERE area != 'study' ORDER BY id ASC").fetchall()
            ],
        }
        has_custom_cat = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='exercise_catalog'"
        ).fetchone()
        if has_custom_cat:
            archive_payload["custom_exercises"] = [
                dict(r) for r in conn.execute("SELECT * FROM exercise_catalog WHERE is_custom = 1 ORDER BY id ASC").fetchall()
            ]
        if any(archive_payload.values()):
            conn.execute(
                "INSERT INTO legacy_v5_archive (archived_at_utc, payload_json) VALUES (?, ?)",
                (now, json.dumps(archive_payload, ensure_ascii=False)),
            )

    # 2. Converter SOMENTE sessões de treino efetivamente realizadas (completed / partial) em marcações diárias
    had_legacy_workout_history = False
    wk_done = conn.execute(
        """
        SELECT local_date, modality, template_name_snapshot, custom_modality, distance_meters
        FROM workout_sessions
        WHERE status IN ('completed', 'partial')
        ORDER BY local_date ASC, id ASC
        """
    ).fetchall()
    if wk_done:
        had_legacy_workout_history = True
    elif (
        conn.execute("SELECT COUNT(*) FROM workout_sessions").fetchone()[0] > 0
        or conn.execute("SELECT COUNT(*) FROM area_goals WHERE area = 'workout'").fetchone()[0] > 0
        or conn.execute("SELECT COUNT(*) FROM routine_blocks WHERE area = 'workout'").fetchone()[0] > 0
    ):
        had_legacy_workout_history = True

    for row in wk_done:
        mod = _map_legacy_workout_to_v5_modality(row)
        conn.execute(
            "INSERT OR IGNORE INTO daily_workout_marks (local_date, modality, created_at_utc) VALUES (?, ?, ?)",
            (str(row["local_date"]), mod, now),
        )

    # 3. Encerrar blocos não-estudo legados a partir de hoje preservando ocorrências passadas no histórico
    conn.execute(
        """
        UPDATE routine_blocks
        SET effective_until = ?
        WHERE area != 'study' AND effective_from < ? AND (effective_until IS NULL OR effective_until >= ?)
        """,
        (yesterday_iso, today_iso, today_iso),
    )
    conn.execute(
        """
        UPDATE routine_blocks
        SET paused = 1, deleted = 1
        WHERE area != 'study' AND effective_from >= ?
        """,
        (today_iso,),
    )

    # 4. Definir vigência inicial das novas metas semanais de treino (3 e 3) sem reescrever história antiga
    since_val = today_iso if had_legacy_workout_history else "1970-01-01"
    has_weekly_goal = conn.execute("SELECT COUNT(*) FROM workout_weekly_goals").fetchone()[0] > 0
    if not has_weekly_goal and had_legacy_workout_history:
        conn.execute(
            """
            INSERT INTO workout_weekly_goals (effective_from, calisthenics_target, cardio_target, enabled, created_at_utc)
            VALUES (?, ?, ?, 1, ?)
            """,
            (since_val, DEFAULT_WEEKLY_CALISTHENICS_GOAL, DEFAULT_WEEKLY_CARDIO_GOAL, now),
        )
    existing_since = conn.execute("SELECT value_json FROM preferences WHERE key = 'v5_workout_model_since'").fetchone()
    if not existing_since:
        conn.execute(
            "INSERT OR REPLACE INTO preferences (key, value_json) VALUES ('v5_workout_model_since', ?)",
            (json.dumps(since_val),),
        )

    # Atividades são criadas apenas por uma ação explícita do usuário.


def date_from_ordinal_delta(d, delta_days: int):
    from datetime import timedelta
    return d + timedelta(days=delta_days)


# Legacy aliases are for reusing existing user-created activities, not seeding defaults.
_V5_ACTIVITY_EQUIVALENTS: dict[str, tuple[str, ...]] = {
    "Aula 1": ("aula 1", "a1", "full stack open", "fullstack open", "fso"),
    "Aula 2": ("aula 2", "a2", "iniciacao cientifica", "i.c", "ic"),
    "Aula 3": ("aula 3", "a3", "leitura e escrita cientifica"),
    "Aula 4": ("aula 4", "a4", "ingles", "english"),
    "Aula 5": ("aula 5", "a5", "leitura", "reading"),
}


MIGRATIONS: list[tuple[int, MigrationFn]] = [
    (1, _migrate_v1),
    (2, _migrate_v2),
    (3, _migrate_v3),
    (4, _migrate_v4),
    (5, _migrate_v5),
]


def run_migrations(
    db: DatabaseManager,
    migrations_override: list[tuple[int, MigrationFn]] | None = None,
) -> Path | None:
    """
    Executa migrações pendentes dentro de transação.
    Cria cópia consistente antes de migrar quando o banco já existe e tem versão anterior.
    """
    current = db.check_supported_schema()
    steps = migrations_override if migrations_override is not None else MIGRATIONS
    pending = [(ver, fn) for ver, fn in steps if ver > current]
    if not pending:
        return None

    pre_backup_path: Path | None = None
    if db.db_path.exists() and current > 0:
        pre_backup_path = db.db_path.with_suffix(f".pre_v{current}_backup.db")
        db.backup_to(pre_backup_path)
        logger.info("Cópia pré-migração criada em %s", pre_backup_path)

    for version, fn in pending:
        try:
            with db.transaction() as conn:
                fn(conn)
                now = utc_now_iso()
                conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations (version, applied_at_utc) VALUES (?, ?)",
                    (version, now),
                )
                conn.execute(f"PRAGMA user_version = {int(version)}")
            logger.info("Migração v%s aplicada com sucesso.", version)
        except Exception as exc:
            logger.error("Falha na migração v%s: %s", version, exc)
            if pre_backup_path and pre_backup_path.exists():
                db.close()
                shutil.copy2(pre_backup_path, db.db_path)
                db.reopen()
            raise RuntimeError(
                f"Falha ao atualizar o banco para a versão {version}. "
                f"A base anterior foi preservada"
                + (f" (cópia de segurança em {pre_backup_path})." if pre_backup_path else ".")
            ) from exc

    return pre_backup_path


def export_v5_archive_file(db: DatabaseManager, archive_dir: Path) -> Path | None:
    """Exporta cópia legível do acervo v5 em JSON caso exista registro em legacy_v5_archive."""
    with db.read() as conn:
        row = conn.execute(
            "SELECT archived_at_utc, payload_json FROM legacy_v5_archive ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        return None
    archive_dir.mkdir(parents=True, exist_ok=True)
    out_path = archive_dir / "legacy_v5_archive.json"
    out_path.write_text(row["payload_json"], encoding="utf-8")
    return out_path
