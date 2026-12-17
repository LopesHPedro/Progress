"""Repositórios SQL parametrizados (única camada que conhece SQL)."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from typing import Any


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class PreferencesRepository:
    @staticmethod
    def get_all(conn: sqlite3.Connection) -> dict[str, Any]:
        rows = conn.execute("SELECT key, value_json FROM preferences").fetchall()
        return {r["key"]: json.loads(r["value_json"]) for r in rows}

    @staticmethod
    def set_many(conn: sqlite3.Connection, values: dict[str, Any]) -> None:
        for k, v in values.items():
            conn.execute(
                "INSERT OR REPLACE INTO preferences (key, value_json) VALUES (?, ?)",
                (k, json.dumps(v, ensure_ascii=False)),
            )


class ProjectRepository:
    @staticmethod
    def list_projects(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
        sql = "SELECT * FROM projects WHERE deleted = 0"
        if not include_archived:
            sql += " AND archived = 0"
        sql += " ORDER BY archived ASC, lower(name) ASC"
        return rows_to_dicts(conn.execute(sql).fetchall())

    @staticmethod
    def get(conn: sqlite3.Connection, project_id: int) -> dict | None:
        return row_to_dict(conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone())

    @staticmethod
    def get_by_name(conn: sqlite3.Connection, name: str) -> dict | None:
        return row_to_dict(
            conn.execute(
                "SELECT * FROM projects WHERE deleted = 0 AND lower(name) = lower(?)",
                (name.strip(),),
            ).fetchone()
        )

    @staticmethod
    def create(
        conn: sqlite3.Connection,
        kind: str,
        name: str,
        description: str,
        counts_as_study: bool,
        created_at_utc: str,
    ) -> int:
        # Se houver projeto excluído com mesmo nome, renomear histórico para liberar o nome
        old = conn.execute(
            "SELECT id, name FROM projects WHERE deleted = 1 AND lower(name) = lower(?)",
            (name.strip(),),
        ).fetchone()
        if old:
            conn.execute(
                "UPDATE projects SET name = ? WHERE id = ?",
                (f"{old['name']} (excluído #{old['id']})", old["id"]),
            )
        cur = conn.execute(
            """
            INSERT INTO projects (kind, name, description, counts_as_study, archived, deleted, created_at_utc)
            VALUES (?, ?, ?, ?, 0, 0, ?)
            """,
            (kind, name, description, 1 if counts_as_study else 0, created_at_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def soft_delete_project(conn: sqlite3.Connection, project_id: int) -> None:
        """Remove projeto das seleções ativas preservando sessões, nomes históricos, XP e páginas."""
        conn.execute("UPDATE projects SET deleted = 1, archived = 1 WHERE id = ?", (project_id,))
        conn.execute("UPDATE routine_blocks SET project_id = NULL WHERE project_id = ?", (project_id,))
        conn.execute("UPDATE routine_block_day_overrides SET project_id = NULL, task_id = NULL WHERE project_id = ?", (project_id,))
        conn.execute("UPDATE active_timer_state SET project_id = NULL, task_id = NULL WHERE project_id = ?", (project_id,))

    @staticmethod
    def update(
        conn: sqlite3.Connection,
        project_id: int,
        kind: str,
        name: str,
        description: str,
        counts_as_study: bool,
        archived: bool,
    ) -> None:
        conn.execute(
            """
            UPDATE projects
            SET kind = ?, name = ?, description = ?, counts_as_study = ?, archived = ?
            WHERE id = ?
            """,
            (kind, name, description, 1 if counts_as_study else 0, 1 if archived else 0, project_id),
        )

    @staticmethod
    def list_tasks(
        conn: sqlite3.Connection,
        project_id: int | None = None,
        status: str | None = None,
        due_lte: str | None = None,
        include_deleted_projects: bool = False,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_deleted_projects:
            clauses.append("p.deleted = 0")
        if project_id is not None:
            clauses.append("t.project_id = ?")
            params.append(project_id)
        if status is not None:
            clauses.append("t.status = ?")
            params.append(status)
        if due_lte is not None:
            clauses.append("t.due_date IS NOT NULL AND t.due_date <= ?")
            params.append(due_lte)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT t.*, p.name AS project_name
            FROM tasks t
            JOIN projects p ON p.id = t.project_id
            {where}
            ORDER BY t.status ASC, t.position ASC, COALESCE(t.planned_date, t.due_date, '9999-12-31') ASC, t.id ASC
        """
        return rows_to_dicts(conn.execute(sql, params).fetchall())

    @staticmethod
    def list_tasks_in_range(conn: sqlite3.Connection, start_iso: str, end_iso: str) -> list[dict]:
        sql = """
            SELECT t.*, p.name AS project_name
            FROM tasks t
            JOIN projects p ON p.id = t.project_id
            WHERE p.deleted = 0 AND t.due_date IS NOT NULL AND t.due_date >= ? AND t.due_date <= ?
            ORDER BY t.due_date ASC, t.position ASC
        """
        return rows_to_dicts(conn.execute(sql, (start_iso, end_iso)).fetchall())

    @staticmethod
    def get_task(conn: sqlite3.Connection, task_id: int) -> dict | None:
        return row_to_dict(
            conn.execute(
                "SELECT t.*, p.name AS project_name FROM tasks t JOIN projects p ON p.id = t.project_id WHERE t.id = ?",
                (task_id,),
            ).fetchone()
        )

    @staticmethod
    def create_task(
        conn: sqlite3.Connection,
        project_id: int,
        title: str,
        description: str,
        status: str,
        due_date: str | None,
        created_at_utc: str,
        sprint: str = "",
        planned_date: str | None = None,
    ) -> int:
        pos_row = conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM tasks WHERE project_id = ? AND status = ?",
            (project_id, status),
        ).fetchone()
        pos = int(pos_row[0])
        prev = status if status != "done" else "todo"
        comp = created_at_utc if status == "done" else None
        cur = conn.execute(
            """
            INSERT INTO tasks (project_id, title, description, status, previous_status, position, due_date, sprint, planned_date, completed_at_utc, created_at_utc)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (project_id, title, description, status, prev, pos, due_date, sprint, planned_date, comp, created_at_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def update_task(
        conn: sqlite3.Connection,
        task_id: int,
        title: str,
        description: str,
        due_date: str | None,
        sprint: str | None = None,
        planned_date: str | None = None,
    ) -> None:
        if sprint is not None:
            conn.execute(
                "UPDATE tasks SET title = ?, description = ?, due_date = ?, sprint = ?, planned_date = ? WHERE id = ?",
                (title, description, due_date, sprint, planned_date, task_id),
            )
        else:
            conn.execute(
                "UPDATE tasks SET title = ?, description = ?, due_date = ? WHERE id = ?",
                (title, description, due_date, task_id),
            )

    @staticmethod
    def set_task_status(
        conn: sqlite3.Connection,
        task_id: int,
        new_status: str,
        previous_status: str,
        completed_at_utc: str | None,
        position: int | None = None,
    ) -> None:
        if position is None:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?, previous_status = ?, completed_at_utc = ?
                WHERE id = ?
                """,
                (new_status, previous_status, completed_at_utc, task_id),
            )
        else:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?, previous_status = ?, completed_at_utc = ?, position = ?
                WHERE id = ?
                """,
                (new_status, previous_status, completed_at_utc, position, task_id),
            )

    @staticmethod
    def delete_task(conn: sqlite3.Connection, task_id: int) -> None:
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

    @staticmethod
    def list_checklist(conn: sqlite3.Connection, task_id: int) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                "SELECT * FROM task_checklist_items WHERE task_id = ? ORDER BY position ASC, id ASC",
                (task_id,),
            ).fetchall()
        )

    @staticmethod
    def add_checklist_item(conn: sqlite3.Connection, task_id: int, text: str) -> int:
        pos_row = conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM task_checklist_items WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        cur = conn.execute(
            "INSERT INTO task_checklist_items (task_id, text, done, position) VALUES (?, ?, 0, ?)",
            (task_id, text, int(pos_row[0])),
        )
        return int(cur.lastrowid)

    @staticmethod
    def toggle_checklist_item(conn: sqlite3.Connection, item_id: int, done: bool) -> None:
        conn.execute("UPDATE task_checklist_items SET done = ? WHERE id = ?", (1 if done else 0, item_id))

    @staticmethod
    def delete_checklist_item(conn: sqlite3.Connection, item_id: int) -> None:
        conn.execute("DELETE FROM task_checklist_items WHERE id = ?", (item_id,))


class ActivityRepository:
    @staticmethod
    def list_all(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
        sql = "SELECT * FROM activities"
        if not include_archived:
            sql += " WHERE archived = 0"
        sql += " ORDER BY COALESCE(last_used_at_utc, '') DESC, is_default DESC, lower(name) ASC"
        return rows_to_dicts(conn.execute(sql).fetchall())

    @staticmethod
    def get(conn: sqlite3.Connection, activity_id: int) -> dict | None:
        return row_to_dict(conn.execute("SELECT * FROM activities WHERE id = ?", (activity_id,)).fetchone())

    @staticmethod
    def get_by_name(conn: sqlite3.Connection, name: str) -> dict | None:
        return row_to_dict(
            conn.execute("SELECT * FROM activities WHERE lower(name) = lower(?)", (name.strip(),)).fetchone()
        )

    @staticmethod
    def create(conn: sqlite3.Connection, name: str, now_utc: str | None = None) -> int:
        cur = conn.execute(
            "INSERT INTO activities (name, is_default, archived, last_used_at_utc) VALUES (?, 0, 0, ?)",
            (name.strip(), now_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def rename(conn: sqlite3.Connection, activity_id: int, new_name: str) -> None:
        conn.execute("UPDATE activities SET name = ? WHERE id = ?", (new_name.strip(), activity_id))

    @staticmethod
    def set_archived(conn: sqlite3.Connection, activity_id: int, archived: bool) -> None:
        conn.execute("UPDATE activities SET archived = ? WHERE id = ?", (1 if archived else 0, activity_id))

    @staticmethod
    def touch_usage(conn: sqlite3.Connection, activity_id: int | None, now_utc: str) -> None:
        if activity_id is not None:
            conn.execute(
                "UPDATE activities SET last_used_at_utc = ? WHERE id = ?",
                (now_utc, int(activity_id)),
            )

    @staticmethod
    def count_sessions(conn: sqlite3.Connection, activity_id: int) -> int:
        row = conn.execute(
            "SELECT COUNT(*) FROM study_sessions WHERE activity_id = ?",
            (int(activity_id),),
        ).fetchone()
        return int(row[0]) if row else 0

    @staticmethod
    def list_blocks_referencing(conn: sqlite3.Connection, activity_id: int) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                "SELECT * FROM routine_blocks WHERE deleted = 0 AND activity_id = ? ORDER BY COALESCE(start_minute, 9999) ASC, id ASC",
                (int(activity_id),),
            ).fetchall()
        )

    @staticmethod
    def delete_or_archive(conn: sqlite3.Connection, activity_id: int, replacement_activity_id: int | None = None) -> bool:
        """
        Substitui referências nos blocos/rascunhos/temporizador e remove ou arquiva a atividade
        conforme existam sessões históricas vinculadas. Retorna True se foi removida definitivamente.
        """
        aid = int(activity_id)
        rep = int(replacement_activity_id) if replacement_activity_id is not None else None
        rep_row = conn.execute("SELECT name FROM activities WHERE id = ?", (rep,)).fetchone() if rep is not None else None
        new_title = str(rep_row["name"]) if rep_row else "Estudo"

        conn.execute(
            "UPDATE routine_blocks SET activity_id = ?, title = ? WHERE activity_id = ? AND area = 'study'",
            (rep, new_title, aid),
        )
        conn.execute(
            "UPDATE routine_block_day_overrides SET activity_id = ? WHERE activity_id = ?",
            (rep, aid),
        )
        conn.execute(
            "UPDATE active_timer_state SET activity_id = ? WHERE activity_id = ?",
            (rep, aid),
        )
        cnt = ActivityRepository.count_sessions(conn, aid)
        if cnt == 0:
            conn.execute("UPDATE skills SET linked_activity_id = NULL WHERE linked_activity_id = ?", (aid,))
            conn.execute("UPDATE missions SET activity_id = NULL WHERE activity_id = ?", (aid,))
            conn.execute("UPDATE journal_entries SET activity_id = NULL WHERE activity_id = ?", (aid,))
            conn.execute("DELETE FROM activities WHERE id = ?", (aid,))
            return True
        conn.execute("UPDATE activities SET archived = 1 WHERE id = ?", (aid,))
        return False


class RoutineRepository:
    @staticmethod
    def list_blocks(conn: sqlite3.Connection, include_paused: bool = True, include_deleted: bool = False) -> list[dict]:
        clauses: list[str] = []
        if not include_deleted:
            clauses.append("b.deleted = 0")
        if not include_paused:
            clauses.append("b.paused = 0")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT b.*, a.name AS activity_name,
                   wt.name AS workout_template_name
            FROM routine_blocks b
            LEFT JOIN activities a ON a.id = b.activity_id
            LEFT JOIN workout_templates wt ON wt.id = b.workout_template_id
            {where}
            ORDER BY COALESCE(b.start_minute, 9999) ASC, b.position ASC, b.id ASC
        """
        return rows_to_dicts(conn.execute(sql).fetchall())

    @staticmethod
    def get_block(conn: sqlite3.Connection, block_id: int) -> dict | None:
        return row_to_dict(
            conn.execute(
                """
                SELECT b.*, a.name AS activity_name, wt.name AS workout_template_name
                FROM routine_blocks b
                LEFT JOIN activities a ON a.id = b.activity_id
                LEFT JOIN workout_templates wt ON wt.id = b.workout_template_id
                WHERE b.id = ?
                """,
                (block_id,),
            ).fetchone()
        )

    @staticmethod
    def create_block(conn: sqlite3.Connection, data: dict) -> int:
        pos_row = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM routine_blocks").fetchone()
        cur = conn.execute(
            """
            INSERT INTO routine_blocks (
                series_group_id, title, area, weekdays_mask, start_minute, duration_minutes,
                focus_minutes, break_minutes, project_id, activity_id, default_detail,
                workout_template_id, workout_modality, single_date, counts_as_study,
                effective_from, effective_until, paused, deleted, position, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                data["series_group_id"],
                data["title"],
                data["area"],
                int(data["weekdays_mask"]),
                data.get("start_minute"),
                int(data["duration_minutes"]),
                data.get("focus_minutes"),
                data.get("break_minutes"),
                None,
                data.get("activity_id"),
                data.get("default_detail", ""),
                data.get("workout_template_id"),
                data.get("workout_modality"),
                data.get("single_date"),
                1 if data.get("counts_as_study", True) else 0,
                data["effective_from"],
                data.get("effective_until"),
                1 if data.get("paused", False) else 0,
                int(data.get("position", pos_row[0])),
                data["created_at_utc"],
            ),
        )
        return int(cur.lastrowid)

    @staticmethod
    def update_block(conn: sqlite3.Connection, block_id: int, fields: dict) -> None:
        allowed = (
            "title", "area", "weekdays_mask", "start_minute", "duration_minutes",
            "focus_minutes", "break_minutes", "project_id", "activity_id", "default_detail",
            "workout_template_id", "workout_modality", "single_date",
            "counts_as_study", "effective_from", "effective_until", "paused", "deleted", "position",
        )
        sets = []
        vals = []
        for k in allowed:
            if k in fields:
                sets.append(f"{k} = ?")
                vals.append(fields[k])
        if not sets:
            return
        vals.append(block_id)
        conn.execute(f"UPDATE routine_blocks SET {', '.join(sets)} WHERE id = ?", vals)

    @staticmethod
    def soft_delete_block(conn: sqlite3.Connection, block_id: int, yesterday_iso: str, from_date_iso: str) -> None:
        """Remove o bloco recorrente da lista e cancela ocorrências futuras pendentes mantendo histórico."""
        conn.execute(
            "UPDATE routine_blocks SET deleted = 1, effective_until = COALESCE(effective_until, ?) WHERE id = ?",
            (yesterday_iso, block_id),
        )
        conn.execute(
            "DELETE FROM routine_block_exceptions WHERE block_id = ? AND original_date >= ? AND action != 'completed'",
            (block_id, from_date_iso),
        )

    @staticmethod
    def list_block_exceptions_for_range(
        conn: sqlite3.Connection,
        range_start_iso: str,
        range_end_iso: str,
    ) -> dict[int, dict[date, dict]]:
        rows = conn.execute(
            """
            SELECT * FROM routine_block_exceptions
            WHERE (original_date >= ? AND original_date <= ?)
               OR (moved_to_date IS NOT NULL AND moved_to_date >= ? AND moved_to_date <= ?)
            """,
            (range_start_iso, range_end_iso, range_start_iso, range_end_iso),
        ).fetchall()
        grouped: dict[int, dict[date, dict]] = {}
        for r in rows:
            d = dict(r)
            grouped.setdefault(int(d["block_id"]), {})[date.fromisoformat(d["original_date"])] = d
        return grouped

    @staticmethod
    def upsert_block_exception(
        conn: sqlite3.Connection,
        block_id: int,
        original_date_iso: str,
        action: str,
        moved_to_date_iso: str | None = None,
        override_start_minute: int | None = None,
        override_duration_minutes: int | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO routine_block_exceptions (
                block_id, original_date, action, moved_to_date, override_start_minute, override_duration_minutes
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(block_id, original_date) DO UPDATE SET
                action = excluded.action,
                moved_to_date = excluded.moved_to_date,
                override_start_minute = excluded.override_start_minute,
                override_duration_minutes = excluded.override_duration_minutes
            """,
            (
                block_id,
                original_date_iso,
                action,
                moved_to_date_iso,
                override_start_minute,
                override_duration_minutes,
            ),
        )

    @staticmethod
    def delete_block_exception(conn: sqlite3.Connection, block_id: int, original_date_iso: str) -> None:
        conn.execute(
            "DELETE FROM routine_block_exceptions WHERE block_id = ? AND original_date = ?",
            (block_id, original_date_iso),
        )

    @staticmethod
    def list_area_goals(conn: sqlite3.Connection, area: str | None = None) -> list[dict]:
        sql = "SELECT * FROM area_goals"
        params: tuple = ()
        if area:
            sql += " WHERE area = ?"
            params = (area,)
        sql += " ORDER BY area ASC, effective_from ASC, id ASC"
        return rows_to_dicts(conn.execute(sql, params).fetchall())

    @staticmethod
    def upsert_area_goal(
        conn: sqlite3.Connection,
        area: str,
        effective_from_iso: str,
        weekdays_mask: int,
        target_value: int,
        unit: str,
        enabled: bool,
        criterion: str,
        created_at_utc: str,
    ) -> int:
        existing = conn.execute(
            "SELECT id FROM area_goals WHERE area = ? AND effective_from = ?",
            (area, effective_from_iso),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE area_goals
                SET weekdays_mask = ?, target_value = ?, unit = ?, enabled = ?, criterion = ?
                WHERE id = ?
                """,
                (weekdays_mask, target_value, unit, 1 if enabled else 0, criterion, existing["id"]),
            )
            return int(existing["id"])
        cur = conn.execute(
            """
            INSERT INTO area_goals (area, effective_from, weekdays_mask, target_value, unit, enabled, criterion, created_at_utc)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (area, effective_from_iso, weekdays_mask, target_value, unit, 1 if enabled else 0, criterion, created_at_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_block_day_overrides_for_date(conn: sqlite3.Connection, occurrence_date_iso: str) -> dict[int, dict]:
        rows = conn.execute(
            """
            SELECT o.*, a.name AS activity_name
            FROM routine_block_day_overrides o
            LEFT JOIN activities a ON a.id = o.activity_id
            WHERE o.occurrence_date = ?
            """,
            (occurrence_date_iso,),
        ).fetchall()
        return {int(r["block_id"]): dict(r) for r in rows}

    @staticmethod
    def upsert_block_day_override(
        conn: sqlite3.Connection,
        block_id: int,
        occurrence_date_iso: str,
        project_id: int | None,
        task_id: int | None,
        activity_id: int | None,
        custom_description: str,
        updated_at_utc: str,
        included_in_goal: int | None = None,
        override_focus_minutes: int | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO routine_block_day_overrides (
                block_id, occurrence_date, project_id, task_id, activity_id, custom_description,
                included_in_goal, override_focus_minutes, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(block_id, occurrence_date) DO UPDATE SET
                project_id = excluded.project_id,
                task_id = excluded.task_id,
                activity_id = excluded.activity_id,
                custom_description = excluded.custom_description,
                included_in_goal = COALESCE(excluded.included_in_goal, routine_block_day_overrides.included_in_goal),
                override_focus_minutes = COALESCE(excluded.override_focus_minutes, routine_block_day_overrides.override_focus_minutes),
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                block_id, occurrence_date_iso, project_id, task_id, activity_id, custom_description,
                included_in_goal, override_focus_minutes, updated_at_utc,
            ),
        )

    @staticmethod
    def list_block_day_overrides_in_range(
        conn: sqlite3.Connection,
        start_iso: str,
        end_iso: str,
    ) -> dict[tuple[str, int], dict]:
        rows = conn.execute(
            "SELECT * FROM routine_block_day_overrides WHERE occurrence_date >= ? AND occurrence_date <= ?",
            (start_iso, end_iso),
        ).fetchall()
        return {(str(r["occurrence_date"]), int(r["block_id"])): dict(r) for r in rows}

    @staticmethod
    def get_day_plan_state(conn: sqlite3.Connection, local_date_iso: str) -> dict | None:
        return row_to_dict(
            conn.execute("SELECT * FROM day_plan_state WHERE local_date = ?", (local_date_iso,)).fetchone()
        )

    @staticmethod
    def list_day_plan_states_in_range(conn: sqlite3.Connection, start_iso: str, end_iso: str) -> dict[str, dict]:
        rows = conn.execute(
            "SELECT * FROM day_plan_state WHERE local_date >= ? AND local_date <= ?",
            (start_iso, end_iso),
        ).fetchall()
        return {str(r["local_date"]): dict(r) for r in rows}

    @staticmethod
    def upsert_day_plan_state(conn: sqlite3.Connection, local_date_iso: str, fields: dict) -> None:
        existing = RoutineRepository.get_day_plan_state(conn, local_date_iso) or {
            "local_date": local_date_iso,
            "study_plan_customized": 0,
            "hydration_goal_ml": None,
            "nutrition_goal": None,
            "workout_goal": None,
            "sleep_goal_minutes": None,
        }
        existing.update(fields)
        conn.execute(
            """
            INSERT INTO day_plan_state (
                local_date, study_plan_customized, hydration_goal_ml, nutrition_goal, workout_goal, sleep_goal_minutes
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(local_date) DO UPDATE SET
                study_plan_customized = excluded.study_plan_customized,
                hydration_goal_ml = excluded.hydration_goal_ml,
                nutrition_goal = excluded.nutrition_goal,
                workout_goal = excluded.workout_goal,
                sleep_goal_minutes = excluded.sleep_goal_minutes
            """,
            (
                local_date_iso,
                int(existing["study_plan_customized"]),
                existing["hydration_goal_ml"],
                existing["nutrition_goal"],
                existing["workout_goal"],
                existing["sleep_goal_minutes"],
            ),
        )

    @staticmethod
    def list_sleep_goals(conn: sqlite3.Connection) -> list[dict]:
        return rows_to_dicts(
            conn.execute("SELECT * FROM sleep_goal_versions ORDER BY effective_from ASC, id ASC").fetchall()
        )

    @staticmethod
    def upsert_sleep_goal(
        conn: sqlite3.Connection,
        effective_from_iso: str,
        weekdays_mask: int,
        target_minutes: int,
        enabled: bool,
        created_at_utc: str,
    ) -> int:
        ex = conn.execute(
            "SELECT id FROM sleep_goal_versions WHERE effective_from = ?",
            (effective_from_iso,),
        ).fetchone()
        if ex:
            conn.execute(
                "UPDATE sleep_goal_versions SET weekdays_mask = ?, target_minutes = ?, enabled = ? WHERE id = ?",
                (weekdays_mask, target_minutes, 1 if enabled else 0, ex["id"]),
            )
            return int(ex["id"])
        cur = conn.execute(
            """
            INSERT INTO sleep_goal_versions (effective_from, weekdays_mask, target_minutes, enabled, created_at_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (effective_from_iso, weekdays_mask, target_minutes, 1 if enabled else 0, created_at_utc),
        )
        return int(cur.lastrowid)


class StudyRepository:
    @staticmethod
    def create_session(conn: sqlite3.Connection, data: dict) -> int:
        idem = data.get("idempotency_key")
        if idem:
            ex = conn.execute("SELECT id FROM study_sessions WHERE idempotency_key = ?", (idem,)).fetchone()
            if ex:
                return int(ex["id"])
        cur = conn.execute(
            """
            INSERT INTO study_sessions (
                local_date, duration_minutes, project_id, activity_id, subject,
                block_id, block_occurrence_date, task_id, started_at_utc, ended_at_utc,
                tz_name, idempotency_key, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["local_date"],
                int(data["duration_minutes"]),
                data.get("project_id"),
                data.get("activity_id"),
                data.get("subject", ""),
                data.get("block_id"),
                data.get("block_occurrence_date"),
                data.get("task_id"),
                data.get("started_at_utc"),
                data.get("ended_at_utc"),
                data["tz_name"],
                idem,
                data["created_at_utc"],
            ),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_sessions(
        conn: sqlite3.Connection,
        start_iso: str | None = None,
        end_iso: str | None = None,
        project_id: int | None = None,
        activity_id: int | None = None,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_iso:
            clauses.append("s.local_date >= ?")
            params.append(start_iso)
        if end_iso:
            clauses.append("s.local_date <= ?")
            params.append(end_iso)
        if project_id is not None:
            clauses.append("s.project_id = ?")
            params.append(project_id)
        if activity_id is not None:
            clauses.append("s.activity_id = ?")
            params.append(activity_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT s.*, a.name AS activity_name
            FROM study_sessions s
            LEFT JOIN activities a ON a.id = s.activity_id
            {where}
            ORDER BY s.local_date DESC, s.id DESC
        """
        return rows_to_dicts(conn.execute(sql, params).fetchall())

    @staticmethod
    def get_session(conn: sqlite3.Connection, session_id: int) -> dict | None:
        return row_to_dict(
            conn.execute(
                """
                SELECT s.*, a.name AS activity_name
                FROM study_sessions s
                LEFT JOIN activities a ON a.id = s.activity_id
                WHERE s.id = ?
                """,
                (session_id,),
            ).fetchone()
        )

    @staticmethod
    def update_session(
        conn: sqlite3.Connection,
        session_id: int,
        duration_minutes: int,
        project_id: int | None,
        activity_id: int | None,
        subject: str,
        local_date: str,
    ) -> None:
        conn.execute(
            """
            UPDATE study_sessions
            SET duration_minutes = ?, project_id = ?, activity_id = ?, subject = ?, local_date = ?
            WHERE id = ?
            """,
            (duration_minutes, project_id, activity_id, subject, local_date, session_id),
        )

    @staticmethod
    def update_session_classification(
        conn: sqlite3.Connection,
        session_id: int,
        project_id: int | None,
        task_id: int | None,
        activity_id: int | None,
        subject: str,
        duration_minutes: int | None = None,
    ) -> None:
        if duration_minutes is not None:
            conn.execute(
                """
                UPDATE study_sessions
                SET project_id = ?, task_id = ?, activity_id = ?, subject = ?, duration_minutes = ?
                WHERE id = ?
                """,
                (project_id, task_id, activity_id, subject, int(duration_minutes), session_id),
            )
        else:
            conn.execute(
                """
                UPDATE study_sessions
                SET project_id = ?, task_id = ?, activity_id = ?, subject = ?
                WHERE id = ?
                """,
                (project_id, task_id, activity_id, subject, session_id),
            )

    @staticmethod
    def update_block_occurrence_sessions_classification(
        conn: sqlite3.Connection,
        block_id: int,
        occurrence_date_iso: str,
        project_id: int | None,
        task_id: int | None,
        activity_id: int | None,
        subject: str,
    ) -> int:
        cur = conn.execute(
            """
            UPDATE study_sessions
            SET project_id = ?, task_id = ?, activity_id = ?, subject = ?
            WHERE block_id = ? AND COALESCE(block_occurrence_date, local_date) = ?
            """,
            (project_id, task_id, activity_id, subject, block_id, occurrence_date_iso),
        )
        return int(cur.rowcount)

    @staticmethod
    def delete_session(conn: sqlite3.Connection, session_id: int) -> None:
        conn.execute("DELETE FROM study_sessions WHERE id = ?", (session_id,))


class BodyRepository:
    @staticmethod
    def add_hydration(
        conn: sqlite3.Connection,
        local_date_iso: str,
        amount_ml: int,
        logged_at_utc: str,
        tz_name: str,
        idempotency_key: str | None = None,
    ) -> int:
        if idempotency_key:
            ex = conn.execute("SELECT id FROM hydration_logs WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if ex:
                return int(ex["id"])
        cur = conn.execute(
            "INSERT INTO hydration_logs (local_date, amount_ml, logged_at_utc, tz_name, idempotency_key) VALUES (?, ?, ?, ?, ?)",
            (local_date_iso, amount_ml, logged_at_utc, tz_name, idempotency_key),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_hydration(conn: sqlite3.Connection, start_iso: str, end_iso: str) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                "SELECT * FROM hydration_logs WHERE local_date >= ? AND local_date <= ? ORDER BY local_date DESC, id DESC",
                (start_iso, end_iso),
            ).fetchall()
        )

    @staticmethod
    def delete_hydration(conn: sqlite3.Connection, log_id: int) -> None:
        conn.execute("DELETE FROM hydration_logs WHERE id = ?", (log_id,))

    @staticmethod
    def add_meal(
        conn: sqlite3.Connection,
        local_date_iso: str,
        name: str,
        description: str,
        logged_at_utc: str,
        tz_name: str,
        idempotency_key: str | None = None,
        meal_slot_key: str | None = None,
    ) -> int:
        if idempotency_key:
            ex = conn.execute("SELECT id FROM meal_logs WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if ex:
                return int(ex["id"])
        cur = conn.execute(
            "INSERT INTO meal_logs (local_date, name, description, meal_slot_key, logged_at_utc, tz_name, idempotency_key) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (local_date_iso, name, description, meal_slot_key, logged_at_utc, tz_name, idempotency_key),
        )
        return int(cur.lastrowid)

    @staticmethod
    def update_sleep(
        conn: sqlite3.Connection,
        sleep_id: int,
        duration_minutes: int,
        start_utc: str,
        end_utc: str,
        assigned_date_iso: str,
        readiness_rating: int | None,
        notes: str,
    ) -> None:
        conn.execute(
            """
            UPDATE sleep_logs
            SET duration_minutes = ?, start_utc = ?, end_utc = ?, assigned_date = ?, readiness_rating = ?, notes = ?
            WHERE id = ?
            """,
            (duration_minutes, start_utc, end_utc, assigned_date_iso, readiness_rating, notes, sleep_id),
        )

    @staticmethod
    def list_meals(conn: sqlite3.Connection, start_iso: str, end_iso: str) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                "SELECT * FROM meal_logs WHERE local_date >= ? AND local_date <= ? ORDER BY local_date DESC, id DESC",
                (start_iso, end_iso),
            ).fetchall()
        )

    @staticmethod
    def delete_meal(conn: sqlite3.Connection, log_id: int) -> None:
        conn.execute("DELETE FROM meal_logs WHERE id = ?", (log_id,))

    @staticmethod
    def add_sleep(
        conn: sqlite3.Connection,
        assigned_date_iso: str,
        start_utc: str,
        end_utc: str,
        duration_minutes: int,
        tz_name: str,
        readiness_rating: int | None,
        notes: str,
        created_at_utc: str,
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO sleep_logs (assigned_date, start_utc, end_utc, duration_minutes, tz_name, readiness_rating, notes, created_at_utc)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (assigned_date_iso, start_utc, end_utc, duration_minutes, tz_name, readiness_rating, notes, created_at_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_sleep(conn: sqlite3.Connection, start_iso: str | None = None, end_iso: str | None = None) -> list[dict]:
        if start_iso and end_iso:
            return rows_to_dicts(
                conn.execute(
                    "SELECT * FROM sleep_logs WHERE assigned_date >= ? AND assigned_date <= ? ORDER BY assigned_date DESC, id DESC",
                    (start_iso, end_iso),
                ).fetchall()
            )
        return rows_to_dicts(conn.execute("SELECT * FROM sleep_logs ORDER BY assigned_date DESC, id DESC").fetchall())

    @staticmethod
    def delete_sleep(conn: sqlite3.Connection, log_id: int) -> None:
        conn.execute("DELETE FROM sleep_logs WHERE id = ?", (log_id,))

    @staticmethod
    def add_rest(
        conn: sqlite3.Connection,
        local_date_iso: str,
        kind: str,
        duration_minutes: int,
        confirmed: bool,
        notes: str,
        logged_at_utc: str,
        tz_name: str,
    ) -> int:
        if kind == "planned_rest":
            ex = conn.execute(
                "SELECT id FROM rest_logs WHERE local_date = ? AND kind = 'planned_rest'",
                (local_date_iso,),
            ).fetchone()
            if ex:
                conn.execute(
                    "UPDATE rest_logs SET confirmed = ?, notes = ?, logged_at_utc = ? WHERE id = ?",
                    (1 if confirmed else 0, notes, logged_at_utc, ex["id"]),
                )
                return int(ex["id"])
        cur = conn.execute(
            "INSERT INTO rest_logs (local_date, kind, duration_minutes, confirmed, notes, logged_at_utc, tz_name) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (local_date_iso, kind, duration_minutes, 1 if confirmed else 0, notes, logged_at_utc, tz_name),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_rest(conn: sqlite3.Connection, start_iso: str, end_iso: str) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                "SELECT * FROM rest_logs WHERE local_date >= ? AND local_date <= ? ORDER BY local_date DESC, id DESC",
                (start_iso, end_iso),
            ).fetchall()
        )

    @staticmethod
    def delete_rest(conn: sqlite3.Connection, log_id: int) -> None:
        conn.execute("DELETE FROM rest_logs WHERE id = ?", (log_id,))


class DailyWorkoutRepository:
    @staticmethod
    def list_marks(conn: sqlite3.Connection, start_iso: str, end_iso: str) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                """
                SELECT * FROM daily_workout_marks
                WHERE local_date >= ? AND local_date <= ?
                ORDER BY local_date ASC, modality ASC
                """,
                (start_iso, end_iso),
            ).fetchall()
        )

    @staticmethod
    def list_marks_for_date(conn: sqlite3.Connection, local_date_iso: str) -> list[str]:
        rows = conn.execute(
            "SELECT modality FROM daily_workout_marks WHERE local_date = ? ORDER BY modality ASC",
            (local_date_iso,),
        ).fetchall()
        return [str(r["modality"]) for r in rows]

    @staticmethod
    def set_mark(conn: sqlite3.Connection, local_date_iso: str, modality: str, now_utc: str) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO daily_workout_marks (local_date, modality, created_at_utc) VALUES (?, ?, ?)",
            (local_date_iso, modality, now_utc),
        )

    @staticmethod
    def remove_mark(conn: sqlite3.Connection, local_date_iso: str, modality: str) -> None:
        conn.execute(
            "DELETE FROM daily_workout_marks WHERE local_date = ? AND modality = ?",
            (local_date_iso, modality),
        )

    @staticmethod
    def clear_date(conn: sqlite3.Connection, local_date_iso: str) -> None:
        conn.execute("DELETE FROM daily_workout_marks WHERE local_date = ?", (local_date_iso,))

    @staticmethod
    def list_weekly_goals(conn: sqlite3.Connection) -> list[dict]:
        return rows_to_dicts(
            conn.execute("SELECT * FROM workout_weekly_goals ORDER BY effective_from ASC, id ASC").fetchall()
        )

    @staticmethod
    def upsert_weekly_goal(
        conn: sqlite3.Connection,
        effective_from_iso: str,
        cal_target: int,
        cardio_target: int,
        enabled: bool,
        now_utc: str,
    ) -> int:
        ex = conn.execute(
            "SELECT id FROM workout_weekly_goals WHERE effective_from = ?",
            (effective_from_iso,),
        ).fetchone()
        if ex:
            conn.execute(
                """
                UPDATE workout_weekly_goals
                SET calisthenics_target = ?, cardio_target = ?, enabled = ?
                WHERE id = ?
                """,
                (cal_target, cardio_target, 1 if enabled else 0, int(ex["id"])),
            )
            return int(ex["id"])
        cur = conn.execute(
            """
            INSERT INTO workout_weekly_goals (effective_from, calisthenics_target, cardio_target, enabled, created_at_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (effective_from_iso, cal_target, cardio_target, 1 if enabled else 0, now_utc),
        )
        return int(cur.lastrowid)


class HabitRepository:
    @staticmethod
    def list_habits(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
        sql = "SELECT * FROM custom_habits"
        if not include_archived:
            sql += " WHERE archived = 0"
        sql += " ORDER BY id ASC"
        return rows_to_dicts(conn.execute(sql).fetchall())

    @staticmethod
    def create_habit(conn: sqlite3.Connection, name: str, unit: str, linked_area: str | None, created_at_utc: str) -> int:
        cur = conn.execute(
            "INSERT INTO custom_habits (name, unit, linked_area, archived, created_at_utc) VALUES (?, ?, ?, 0, ?)",
            (name, unit, linked_area, created_at_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def set_habit_goal(
        conn: sqlite3.Connection,
        habit_id: int,
        effective_from_iso: str,
        weekdays_mask: int,
        target_value: int,
    ) -> int:
        ex = conn.execute(
            "SELECT id FROM custom_habit_goals WHERE habit_id = ? AND effective_from = ?",
            (habit_id, effective_from_iso),
        ).fetchone()
        if ex:
            conn.execute(
                "UPDATE custom_habit_goals SET weekdays_mask = ?, target_value = ? WHERE id = ?",
                (weekdays_mask, target_value, ex["id"]),
            )
            return int(ex["id"])
        cur = conn.execute(
            "INSERT INTO custom_habit_goals (habit_id, effective_from, weekdays_mask, target_value) VALUES (?, ?, ?, ?)",
            (habit_id, effective_from_iso, weekdays_mask, target_value),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_habit_goals(conn: sqlite3.Connection) -> list[dict]:
        return rows_to_dicts(
            conn.execute("SELECT * FROM custom_habit_goals ORDER BY habit_id ASC, effective_from ASC, id ASC").fetchall()
        )

    @staticmethod
    def add_habit_log(
        conn: sqlite3.Connection,
        habit_id: int,
        local_date_iso: str,
        value: int,
        logged_at_utc: str,
        tz_name: str,
        idempotency_key: str | None = None,
    ) -> int:
        if idempotency_key:
            ex = conn.execute("SELECT id FROM custom_habit_logs WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if ex:
                return int(ex["id"])
        cur = conn.execute(
            "INSERT INTO custom_habit_logs (habit_id, local_date, value, logged_at_utc, tz_name, idempotency_key) VALUES (?, ?, ?, ?, ?, ?)",
            (habit_id, local_date_iso, value, logged_at_utc, tz_name, idempotency_key),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_habit_logs(conn: sqlite3.Connection, start_iso: str, end_iso: str) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                "SELECT * FROM custom_habit_logs WHERE local_date >= ? AND local_date <= ? ORDER BY local_date DESC, id DESC",
                (start_iso, end_iso),
            ).fetchall()
        )

    @staticmethod
    def delete_habit_log(conn: sqlite3.Connection, log_id: int) -> None:
        conn.execute("DELETE FROM custom_habit_logs WHERE id = ?", (log_id,))


class WorkoutRepository:
    @staticmethod
    def list_catalog(conn: sqlite3.Connection) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                "SELECT * FROM exercise_catalog ORDER BY is_custom ASC, equipment ASC, id ASC"
            ).fetchall()
        )

    @staticmethod
    def create_custom_catalog_exercise(
        conn: sqlite3.Connection,
        canonical_key: str,
        equipment: str,
        name_en: str,
        name_pt: str,
        level: str,
        muscles: str,
        notes: str = "—",
        default_unit: str = "reps",
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO exercise_catalog (
                canonical_key, equipment, name_en, name_pt, aliases, level, muscles, notes,
                is_fundamental, fundamental_group, default_unit, is_custom
            ) VALUES (?, ?, ?, ?, '', ?, ?, ?, 0, '', ?, 1)
            """,
            (canonical_key, equipment, name_en, name_pt, level, muscles, notes, default_unit),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_templates(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
        sql = "SELECT * FROM workout_templates"
        if not include_archived:
            sql += " WHERE archived = 0"
        sql += " ORDER BY archived ASC, lower(name) ASC"
        tpls = rows_to_dicts(conn.execute(sql).fetchall())
        for t in tpls:
            t["exercises"] = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM workout_template_exercises WHERE template_id = ? ORDER BY position ASC, id ASC",
                    (int(t["id"]),),
                ).fetchall()
            )
        return tpls

    @staticmethod
    def get_template(conn: sqlite3.Connection, template_id: int) -> dict | None:
        tpl = row_to_dict(conn.execute("SELECT * FROM workout_templates WHERE id = ?", (template_id,)).fetchone())
        if not tpl:
            return None
        tpl["exercises"] = rows_to_dicts(
            conn.execute(
                "SELECT * FROM workout_template_exercises WHERE template_id = ? ORDER BY position ASC, id ASC",
                (template_id,),
            ).fetchall()
        )
        return tpl

    @staticmethod
    def create_template(
        conn: sqlite3.Connection,
        name: str,
        modality: str,
        notes: str,
        exercises: list[dict],
        created_at_utc: str,
    ) -> int:
        cur = conn.execute(
            "INSERT INTO workout_templates (name, modality, notes, archived, created_at_utc) VALUES (?, ?, ?, 0, ?)",
            (name, modality, notes, created_at_utc),
        )
        tpl_id = int(cur.lastrowid)
        for idx, ex in enumerate(exercises):
            conn.execute(
                """
                INSERT INTO workout_template_exercises (
                    template_id, name, variation, position, unit, target_sets, target_value, rest_seconds, instructions,
                    group_id, group_name, group_rest_seconds, canonical_key, is_rope_interval
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tpl_id,
                    ex["name"],
                    ex.get("variation", ""),
                    idx,
                    ex.get("unit", "reps"),
                    int(ex.get("target_sets", 3)),
                    int(ex.get("target_value", 10)),
                    int(ex.get("rest_seconds", 60)),
                    ex.get("instructions", ""),
                    int(ex.get("group_id", 0)),
                    ex.get("group_name", ""),
                    int(ex.get("group_rest_seconds", 90)),
                    ex.get("canonical_key", ""),
                    1 if ex.get("is_rope_interval", False) else 0,
                ),
            )
        return tpl_id

    @staticmethod
    def update_template(
        conn: sqlite3.Connection,
        template_id: int,
        name: str,
        modality: str,
        notes: str,
        archived: bool,
        exercises: list[dict],
    ) -> None:
        conn.execute(
            "UPDATE workout_templates SET name = ?, modality = ?, notes = ?, archived = ? WHERE id = ?",
            (name, modality, notes, 1 if archived else 0, template_id),
        )
        conn.execute("DELETE FROM workout_template_exercises WHERE template_id = ?", (template_id,))
        for idx, ex in enumerate(exercises):
            conn.execute(
                """
                INSERT INTO workout_template_exercises (
                    template_id, name, variation, position, unit, target_sets, target_value, rest_seconds, instructions,
                    group_id, group_name, group_rest_seconds, canonical_key, is_rope_interval
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    template_id,
                    ex["name"],
                    ex.get("variation", ""),
                    idx,
                    ex.get("unit", "reps"),
                    int(ex.get("target_sets", 3)),
                    int(ex.get("target_value", 10)),
                    int(ex.get("rest_seconds", 60)),
                    ex.get("instructions", ""),
                    int(ex.get("group_id", 0)),
                    ex.get("group_name", ""),
                    int(ex.get("group_rest_seconds", 90)),
                    ex.get("canonical_key", ""),
                    1 if ex.get("is_rope_interval", False) else 0,
                ),
            )

    @staticmethod
    def create_session(
        conn: sqlite3.Connection,
        template_id: int | None,
        template_name_snapshot: str,
        modality: str,
        local_date_iso: str,
        status: str,
        started_at_utc: str,
        ended_at_utc: str | None,
        tz_name: str,
        duration_minutes: int,
        distance_meters: int,
        notes: str,
        exercises_snapshot: list[dict],
        idempotency_key: str | None = None,
        rpe: int | None = None,
        jumps_count: int = 0,
        custom_modality: str = "",
        duration_minutes_exact: float | None = None,
        active_minutes: float | None = None,
        rest_minutes: float | None = None,
    ) -> int:
        if idempotency_key:
            ex = conn.execute("SELECT id FROM workout_sessions WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if ex:
                return int(ex["id"])
        cur = conn.execute(
            """
            INSERT INTO workout_sessions (
                template_id, template_name_snapshot, modality, local_date, status,
                started_at_utc, ended_at_utc, tz_name, duration_minutes, distance_meters,
                notes, idempotency_key, rpe, jumps_count, custom_modality,
                duration_minutes_exact, active_minutes, rest_minutes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                template_id,
                template_name_snapshot,
                modality,
                local_date_iso,
                status,
                started_at_utc,
                ended_at_utc,
                tz_name,
                duration_minutes,
                distance_meters,
                notes,
                idempotency_key,
                rpe,
                int(jumps_count),
                custom_modality,
                duration_minutes_exact,
                active_minutes,
                rest_minutes,
            ),
        )
        session_id = int(cur.lastrowid)
        for idx, ex in enumerate(exercises_snapshot):
            cur_ex = conn.execute(
                """
                INSERT INTO workout_session_exercises (
                    session_id, name, variation, position, unit, prescribed_sets, prescribed_value,
                    prescribed_rest_seconds, instructions, skipped,
                    group_id, group_name, group_rest_seconds, canonical_key, is_rope_interval
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    ex["name"],
                    ex.get("variation", ""),
                    idx,
                    ex.get("unit", "reps"),
                    int(ex.get("prescribed_sets", ex.get("target_sets", 3))),
                    int(ex.get("prescribed_value", ex.get("target_value", 10))),
                    int(ex.get("prescribed_rest_seconds", ex.get("rest_seconds", 60))),
                    ex.get("instructions", ""),
                    1 if ex.get("skipped", False) else 0,
                    int(ex.get("group_id", 0)),
                    ex.get("group_name", ""),
                    int(ex.get("group_rest_seconds", 90)),
                    ex.get("canonical_key", ""),
                    1 if ex.get("is_rope_interval", False) else 0,
                ),
            )
            ex_id = int(cur_ex.lastrowid)
            for s in ex.get("sets", []):
                conn.execute(
                    """
                    INSERT INTO workout_session_sets (
                        session_exercise_id, set_number, actual_value, rest_seconds, effort_seconds, notes
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ex_id,
                        int(s["set_number"]),
                        int(s["actual_value"]),
                        int(s.get("rest_seconds", 0)),
                        int(s.get("effort_seconds", 0)),
                        s.get("notes", ""),
                    ),
                )
        return session_id

    @staticmethod
    def get_session(conn: sqlite3.Connection, session_id: int) -> dict | None:
        sess = row_to_dict(conn.execute("SELECT * FROM workout_sessions WHERE id = ?", (session_id,)).fetchone())
        if not sess:
            return None
        exercises = rows_to_dicts(
            conn.execute(
                "SELECT * FROM workout_session_exercises WHERE session_id = ? ORDER BY position ASC, id ASC",
                (session_id,),
            ).fetchall()
        )
        for ex in exercises:
            ex["sets"] = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM workout_session_sets WHERE session_exercise_id = ? ORDER BY set_number ASC, id ASC",
                    (ex["id"],),
                ).fetchall()
            )
        sess["exercises"] = exercises
        return sess

    @staticmethod
    def list_sessions(
        conn: sqlite3.Connection,
        start_iso: str | None = None,
        end_iso: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_iso:
            clauses.append("local_date >= ?")
            params.append(start_iso)
        if end_iso:
            clauses.append("local_date <= ?")
            params.append(end_iso)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return rows_to_dicts(
            conn.execute(
                f"SELECT * FROM workout_sessions {where} ORDER BY local_date DESC, id DESC",
                params,
            ).fetchall()
        )

    @staticmethod
    def list_all_set_rows_for_records(conn: sqlite3.Connection) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                """
                SELECT ws.id AS session_id, ws.local_date, ws.status, ws.template_name_snapshot AS template_name,
                       wse.name AS exercise_name, wse.variation, wse.unit, wse.canonical_key,
                       wss.actual_value, wss.effort_seconds
                FROM workout_session_sets wss
                JOIN workout_session_exercises wse ON wse.id = wss.session_exercise_id
                JOIN workout_sessions ws ON ws.id = wse.session_id
                WHERE ws.status IN ('completed', 'partial')
                ORDER BY ws.local_date DESC, ws.id DESC
                """
            ).fetchall()
        )

    @staticmethod
    def delete_set_draft(conn: sqlite3.Connection, session_exercise_id: int, set_number: int) -> None:
        conn.execute(
            "DELETE FROM workout_session_sets WHERE session_exercise_id = ? AND set_number = ?",
            (session_exercise_id, set_number),
        )

    @staticmethod
    def save_set_draft(
        conn: sqlite3.Connection,
        session_exercise_id: int,
        set_number: int,
        actual_value: int,
        rest_seconds: int = 0,
        effort_seconds: int = 0,
        notes: str = "",
    ) -> None:
        ex = conn.execute(
            "SELECT id FROM workout_session_sets WHERE session_exercise_id = ? AND set_number = ?",
            (session_exercise_id, set_number),
        ).fetchone()
        if ex:
            conn.execute(
                """
                UPDATE workout_session_sets
                SET actual_value = ?, rest_seconds = ?, effort_seconds = ?, notes = ?
                WHERE id = ?
                """,
                (actual_value, rest_seconds, effort_seconds, notes, ex["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO workout_session_sets (
                    session_exercise_id, set_number, actual_value, rest_seconds, effort_seconds, notes
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (session_exercise_id, set_number, actual_value, rest_seconds, effort_seconds, notes),
            )

    @staticmethod
    def update_session_status(
        conn: sqlite3.Connection,
        session_id: int,
        status: str,
        ended_at_utc: str | None,
        duration_minutes: int,
        distance_meters: int,
        notes: str,
        rpe: int | None = None,
        jumps_count: int | None = None,
        duration_minutes_exact: float | None = None,
        active_minutes: float | None = None,
        rest_minutes: float | None = None,
    ) -> None:
        conn.execute(
            """
            UPDATE workout_sessions
            SET status = ?, ended_at_utc = ?, duration_minutes = ?, distance_meters = ?, notes = ?,
                rpe = COALESCE(?, rpe),
                jumps_count = COALESCE(?, jumps_count),
                duration_minutes_exact = COALESCE(?, duration_minutes_exact),
                active_minutes = COALESCE(?, active_minutes),
                rest_minutes = COALESCE(?, rest_minutes)
            WHERE id = ?
            """,
            (
                status,
                ended_at_utc,
                duration_minutes,
                distance_meters,
                notes,
                rpe,
                jumps_count,
                duration_minutes_exact,
                active_minutes,
                rest_minutes,
                session_id,
            ),
        )

    @staticmethod
    def delete_session(conn: sqlite3.Connection, session_id: int) -> None:
        conn.execute("DELETE FROM workout_sessions WHERE id = ?", (session_id,))

    @staticmethod
    def update_set_value(conn: sqlite3.Connection, set_id: int, actual_value: int) -> None:
        conn.execute("UPDATE workout_session_sets SET actual_value = ? WHERE id = ?", (actual_value, set_id))


class CalendarRepository:
    @staticmethod
    def list_events(conn: sqlite3.Connection) -> list[dict]:
        return rows_to_dicts(conn.execute("SELECT * FROM calendar_events ORDER BY start_date ASC, id ASC").fetchall())

    @staticmethod
    def get_event(conn: sqlite3.Connection, event_id: int) -> dict | None:
        return row_to_dict(conn.execute("SELECT * FROM calendar_events WHERE id = ?", (event_id,)).fetchone())

    @staticmethod
    def create_event(conn: sqlite3.Connection, data: dict) -> int:
        cur = conn.execute(
            """
            INSERT INTO calendar_events (
                series_group_id, title, description, location, all_day, start_date, end_date_exclusive,
                start_minute, end_minute, recurrence_rule, weekdays_mask, month_day, recurrence_until,
                priority, completed, origin_type, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["series_group_id"],
                data["title"],
                data.get("description", ""),
                data.get("location", ""),
                1 if data.get("all_day") else 0,
                data["start_date"],
                data["end_date_exclusive"],
                data.get("start_minute"),
                data.get("end_minute"),
                data.get("recurrence_rule", "none"),
                int(data.get("weekdays_mask", 0)),
                data.get("month_day"),
                data.get("recurrence_until"),
                1 if data.get("priority") else 0,
                1 if data.get("completed") else 0,
                data.get("origin_type", "calendar"),
                data["created_at_utc"],
            ),
        )
        return int(cur.lastrowid)

    @staticmethod
    def update_event(conn: sqlite3.Connection, event_id: int, fields: dict) -> None:
        allowed = (
            "title", "description", "location", "all_day", "start_date", "end_date_exclusive",
            "start_minute", "end_minute", "recurrence_rule", "weekdays_mask", "month_day",
            "recurrence_until", "priority", "completed",
        )
        sets = []
        vals = []
        for k in allowed:
            if k in fields:
                sets.append(f"{k} = ?")
                vals.append(fields[k])
        if not sets:
            return
        vals.append(event_id)
        conn.execute(f"UPDATE calendar_events SET {', '.join(sets)} WHERE id = ?", vals)

    @staticmethod
    def delete_event(conn: sqlite3.Connection, event_id: int) -> None:
        conn.execute("DELETE FROM calendar_events WHERE id = ?", (event_id,))

    @staticmethod
    def list_pending_legacy_deadlines(conn: sqlite3.Connection, from_date_iso: str) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                """
                SELECT t.id, t.title, t.description, t.due_date, p.name AS project_name
                FROM tasks t
                LEFT JOIN projects p ON p.id = t.project_id
                WHERE t.due_date IS NOT NULL
                  AND t.due_date >= ?
                  AND t.status != 'done'
                  AND t.migrated_event_id IS NULL
                  AND COALESCE(t.migration_dismissed, 0) = 0
                ORDER BY t.due_date ASC, t.id ASC
                """,
                (from_date_iso,),
            ).fetchall()
        )

    @staticmethod
    def mark_task_migrated_to_event(conn: sqlite3.Connection, task_id: int, event_id: int) -> None:
        conn.execute("UPDATE tasks SET migrated_event_id = ? WHERE id = ?", (event_id, task_id))

    @staticmethod
    def dismiss_legacy_deadlines(conn: sqlite3.Connection, task_ids: list[int]) -> None:
        for tid in task_ids:
            conn.execute("UPDATE tasks SET migration_dismissed = 1 WHERE id = ?", (int(tid),))

    @staticmethod
    def list_event_exceptions_for_range(
        conn: sqlite3.Connection,
        range_start_iso: str,
        range_end_iso: str,
    ) -> dict[int, dict[date, dict]]:
        rows = conn.execute(
            """
            SELECT * FROM calendar_event_exceptions
            WHERE (original_date >= ? AND original_date <= ?)
               OR (moved_to_date IS NOT NULL AND moved_to_date >= ? AND moved_to_date <= ?)
            """,
            (range_start_iso, range_end_iso, range_start_iso, range_end_iso),
        ).fetchall()
        grouped: dict[int, dict[date, dict]] = {}
        for r in rows:
            d = dict(r)
            grouped.setdefault(int(d["event_id"]), {})[date.fromisoformat(d["original_date"])] = d
        return grouped

    @staticmethod
    def upsert_event_exception(
        conn: sqlite3.Connection,
        event_id: int,
        original_date_iso: str,
        action: str,
        moved_to_date_iso: str | None = None,
        override_title: str | None = None,
        override_start_minute: int | None = None,
        override_end_minute: int | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO calendar_event_exceptions (
                event_id, original_date, action, moved_to_date, override_title, override_start_minute, override_end_minute
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id, original_date) DO UPDATE SET
                action = excluded.action,
                moved_to_date = excluded.moved_to_date,
                override_title = excluded.override_title,
                override_start_minute = excluded.override_start_minute,
                override_end_minute = excluded.override_end_minute
            """,
            (
                event_id,
                original_date_iso,
                action,
                moved_to_date_iso,
                override_title,
                override_start_minute,
                override_end_minute,
            ),
        )


class KnowledgeRepository:
    @staticmethod
    def list_notebooks(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
        sql = "SELECT * FROM notebooks"
        if not include_archived:
            sql += " WHERE archived = 0"
        sql += " ORDER BY position ASC, lower(name) ASC, id ASC"
        return rows_to_dicts(conn.execute(sql).fetchall())

    @staticmethod
    def create_notebook(conn: sqlite3.Connection, name: str, now_utc: str) -> int:
        pos_row = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM notebooks").fetchone()
        cur = conn.execute(
            "INSERT INTO notebooks (name, archived, position, created_at_utc) VALUES (?, 0, ?, ?)",
            (name.strip(), int(pos_row[0]), now_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def update_notebook(conn: sqlite3.Connection, notebook_id: int, name: str, archived: bool) -> None:
        conn.execute(
            "UPDATE notebooks SET name = ?, archived = ? WHERE id = ?",
            (name.strip(), 1 if archived else 0, notebook_id),
        )

    @staticmethod
    def create_note(
        conn: sqlite3.Connection,
        title: str,
        body_markdown: str,
        pinned: bool,
        now_utc: str,
        notebook_id: int | None = None,
        paper_type: str = "plain",
        canvas_json: str = "",
    ) -> int:
        pos_row = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM notes").fetchone()
        cur = conn.execute(
            """
            INSERT INTO notes (title, body_markdown, pinned, archived, notebook_id, position, paper_type, canvas_json, created_at_utc, updated_at_utc)
            VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?)
            """,
            (title, body_markdown, 1 if pinned else 0, notebook_id, int(pos_row[0]), paper_type, canvas_json, now_utc, now_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def update_note(
        conn: sqlite3.Connection,
        note_id: int,
        title: str,
        body_markdown: str,
        pinned: bool,
        archived: bool,
        updated_at_utc: str,
        notebook_id: int | None = None,
        paper_type: str | None = None,
        canvas_json: str | None = None,
        position: int | None = None,
    ) -> None:
        sets = ["title = ?", "body_markdown = ?", "pinned = ?", "archived = ?", "updated_at_utc = ?"]
        vals: list[Any] = [title, body_markdown, 1 if pinned else 0, 1 if archived else 0, updated_at_utc]
        if notebook_id is not None or paper_type is not None or canvas_json is not None or position is not None:
            # Permitir mover explicitamente para "Sem caderno" apenas quando caller passar via update_page_metadata
            if paper_type is not None:
                sets.append("paper_type = ?")
                vals.append(paper_type)
            if canvas_json is not None:
                sets.append("canvas_json = ?")
                vals.append(canvas_json)
            if position is not None:
                sets.append("position = ?")
                vals.append(int(position))
        vals.append(note_id)
        conn.execute(f"UPDATE notes SET {', '.join(sets)} WHERE id = ?", vals)

    @staticmethod
    def move_note_to_notebook(conn: sqlite3.Connection, note_id: int, notebook_id: int | None, updated_at_utc: str) -> None:
        conn.execute(
            "UPDATE notes SET notebook_id = ?, updated_at_utc = ? WHERE id = ?",
            (notebook_id, updated_at_utc, note_id),
        )

    @staticmethod
    def list_pages(
        conn: sqlite3.Connection,
        notebook_id: int | None = None,
        unassigned_only: bool = False,
        query: str = "",
        include_archived: bool = False,
        limit: int = 300,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_archived:
            clauses.append("n.archived = 0")
        if unassigned_only:
            clauses.append("n.notebook_id IS NULL")
        elif notebook_id is not None:
            clauses.append("n.notebook_id = ?")
            params.append(notebook_id)
        q = query.strip()
        if q:
            like = f"%{q}%"
            clauses.append("(n.title LIKE ? OR n.body_markdown LIKE ? OR n.canvas_json LIKE ?)")
            params.extend([like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT n.*, nb.name AS notebook_name
            FROM notes n
            LEFT JOIN notebooks nb ON nb.id = n.notebook_id
            {where}
            ORDER BY n.pinned DESC, n.position ASC, n.updated_at_utc DESC, n.id DESC
            LIMIT ?
        """
        params.append(int(limit))
        return rows_to_dicts(conn.execute(sql, params).fetchall())

    @staticmethod
    def get_note(conn: sqlite3.Connection, note_id: int) -> dict | None:
        return row_to_dict(
            conn.execute(
                """
                SELECT n.*, nb.name AS notebook_name
                FROM notes n
                LEFT JOIN notebooks nb ON nb.id = n.notebook_id
                WHERE n.id = ?
                """,
                (note_id,),
            ).fetchone()
        )

    @staticmethod
    def search_notes(
        conn: sqlite3.Connection,
        query: str = "",
        include_archived: bool = False,
        limit: int = 200,
    ) -> list[dict]:
        return KnowledgeRepository.list_pages(
            conn, query=query, include_archived=include_archived, limit=limit
        )

    @staticmethod
    def link_note(conn: sqlite3.Connection, note_id: int, entity_type: str, entity_id: str) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO note_links (note_id, entity_type, entity_id) VALUES (?, ?, ?)",
            (note_id, entity_type, str(entity_id)),
        )

    @staticmethod
    def unlink_note(conn: sqlite3.Connection, note_id: int, entity_type: str, entity_id: str) -> None:
        conn.execute(
            "DELETE FROM note_links WHERE note_id = ? AND entity_type = ? AND entity_id = ?",
            (note_id, entity_type, str(entity_id)),
        )

    @staticmethod
    def list_notes_for_entity(conn: sqlite3.Connection, entity_type: str, entity_id: str) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                """
                SELECT n.*
                FROM notes n
                JOIN note_links nl ON nl.note_id = n.id
                WHERE nl.entity_type = ? AND nl.entity_id = ?
                ORDER BY n.pinned DESC, n.updated_at_utc DESC
                """,
                (entity_type, str(entity_id)),
            ).fetchall()
        )

    @staticmethod
    def list_links_for_note(conn: sqlite3.Connection, note_id: int) -> list[dict]:
        return rows_to_dicts(
            conn.execute("SELECT * FROM note_links WHERE note_id = ? ORDER BY entity_type, entity_id", (note_id,)).fetchall()
        )


class GameRepository:
    @staticmethod
    def list_missions(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
        sql = """
            SELECT m.*, a.name AS activity_name
            FROM missions m
            LEFT JOIN activities a ON a.id = m.activity_id
        """
        if not include_archived:
            sql += " WHERE m.archived = 0"
        sql += " ORDER BY m.archived ASC, m.period_end DESC, m.id DESC"
        return rows_to_dicts(conn.execute(sql).fetchall())

    @staticmethod
    def create_mission(conn: sqlite3.Connection, data: dict) -> int:
        cur = conn.execute(
            """
            INSERT INTO missions (
                title, period_type, period_start, period_end, metric_type, target_value,
                project_id, activity_id, archived, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                data["title"],
                data["period_type"],
                data["period_start"],
                data["period_end"],
                data["metric_type"],
                int(data["target_value"]),
                data.get("project_id"),
                data.get("activity_id"),
                data["created_at_utc"],
            ),
        )
        return int(cur.lastrowid)

    @staticmethod
    def set_mission_archived(conn: sqlite3.Connection, mission_id: int, archived: bool) -> None:
        conn.execute("UPDATE missions SET archived = ? WHERE id = ?", (1 if archived else 0, mission_id))

    @staticmethod
    def add_mission_evidence(
        conn: sqlite3.Connection,
        mission_id: int,
        local_date_iso: str,
        description: str,
        note_id: int | None,
        created_at_utc: str,
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO mission_manual_evidences (mission_id, local_date, description, note_id, created_at_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (mission_id, local_date_iso, description, note_id, created_at_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_mission_evidences(conn: sqlite3.Connection, mission_id: int | None = None) -> list[dict]:
        if mission_id is not None:
            return rows_to_dicts(
                conn.execute(
                    "SELECT * FROM mission_manual_evidences WHERE mission_id = ? ORDER BY local_date DESC, id DESC",
                    (mission_id,),
                ).fetchall()
            )
        return rows_to_dicts(conn.execute("SELECT * FROM mission_manual_evidences").fetchall())

    @staticmethod
    def upsert_badge(
        conn: sqlite3.Connection,
        badge_key: str,
        kind: str,
        title: str,
        description: str,
        earned_date_iso: str,
        evidence_obj: dict,
        revoked: bool = False,
    ) -> None:
        conn.execute(
            """
            INSERT INTO badges (badge_key, kind, title, description, earned_date, evidence_json, revoked)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(badge_key) DO UPDATE SET
                title = excluded.title,
                description = excluded.description,
                earned_date = excluded.earned_date,
                evidence_json = excluded.evidence_json,
                revoked = excluded.revoked
            """,
            (
                badge_key,
                kind,
                title,
                description,
                earned_date_iso,
                json.dumps(evidence_obj, ensure_ascii=False),
                1 if revoked else 0,
            ),
        )

    @staticmethod
    def list_badges(conn: sqlite3.Connection, include_revoked: bool = False) -> list[dict]:
        sql = "SELECT * FROM badges"
        if not include_revoked:
            sql += " WHERE revoked = 0"
        sql += " ORDER BY earned_date DESC, id DESC"
        rows = rows_to_dicts(conn.execute(sql).fetchall())
        for r in rows:
            r["evidence"] = json.loads(r["evidence_json"])
        return rows

    @staticmethod
    def list_skills(conn: sqlite3.Connection) -> list[dict]:
        return rows_to_dicts(conn.execute("SELECT * FROM skills ORDER BY id ASC").fetchall())

    @staticmethod
    def create_skill(
        conn: sqlite3.Connection,
        name: str,
        unit: str,
        linked_activity_id: int | None,
        linked_modality: str | None,
        created_at_utc: str,
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO skills (name, unit, linked_activity_id, linked_modality, created_at_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (name, unit, linked_activity_id, linked_modality, created_at_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def add_skill_milestone(
        conn: sqlite3.Connection,
        skill_id: int,
        local_date_iso: str,
        value: int,
        description: str,
        note_id: int | None,
        created_at_utc: str,
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO skill_milestones (skill_id, local_date, value, description, note_id, created_at_utc)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (skill_id, local_date_iso, value, description, note_id, created_at_utc),
        )
        return int(cur.lastrowid)

    @staticmethod
    def list_skill_milestones(conn: sqlite3.Connection) -> list[dict]:
        return rows_to_dicts(
            conn.execute(
                """
                SELECT sm.*, n.title AS note_title
                FROM skill_milestones sm
                LEFT JOIN notes n ON n.id = sm.note_id
                ORDER BY sm.local_date DESC, sm.id DESC
                """
            ).fetchall()
        )

    @staticmethod
    def batch_daily_aggregates(conn: sqlite3.Connection, start_iso: str, end_iso: str) -> dict[str, dict[str, int]]:
        """
        Agregação em lote por intervalo para os mapas e XP (sem consulta por quadrado).
        Retorna dicionários por área mapeando local_date_iso -> valor agregado.
        """
        study_rows = conn.execute(
            """
            SELECT s.local_date,
                   SUM(s.duration_minutes) AS total_mins,
                   SUM(CASE WHEN lower(COALESCE(a.name, '')) IN ('conversação', 'inglês')
                       THEN s.duration_minutes ELSE 0 END) AS english_mins,
                   SUM(CASE WHEN lower(COALESCE(a.name, '')) = 'leitura'
                       THEN s.duration_minutes ELSE 0 END) AS reading_mins
            FROM study_sessions s
            LEFT JOIN activities a ON a.id = s.activity_id
            WHERE s.local_date >= ? AND s.local_date <= ?
            GROUP BY s.local_date
            """,
            (start_iso, end_iso),
        ).fetchall()

        workout_rows = conn.execute(
            """
            SELECT local_date, COUNT(*) AS cnt
            FROM workout_sessions
            WHERE status IN ('completed', 'partial') AND local_date >= ? AND local_date <= ?
            GROUP BY local_date
            """,
            (start_iso, end_iso),
        ).fetchall()

        mark_rows = conn.execute(
            """
            SELECT local_date, COUNT(DISTINCT modality) AS cnt
            FROM daily_workout_marks
            WHERE local_date >= ? AND local_date <= ?
            GROUP BY local_date
            """,
            (start_iso, end_iso),
        ).fetchall()

        hydration_rows = conn.execute(
            """
            SELECT local_date, SUM(amount_ml) AS total_ml
            FROM hydration_logs
            WHERE local_date >= ? AND local_date <= ?
            GROUP BY local_date
            """,
            (start_iso, end_iso),
        ).fetchall()

        meal_rows = conn.execute(
            """
            SELECT local_date, COUNT(*) AS cnt
            FROM meal_logs
            WHERE local_date >= ? AND local_date <= ?
            GROUP BY local_date
            """,
            (start_iso, end_iso),
        ).fetchall()

        rest_rows = conn.execute(
            """
            SELECT local_date, MAX(confirmed) AS confirmed
            FROM rest_logs
            WHERE kind = 'planned_rest' AND local_date >= ? AND local_date <= ?
            GROUP BY local_date
            """,
            (start_iso, end_iso),
        ).fetchall()

        sleep_rows = conn.execute(
            """
            SELECT assigned_date, SUM(duration_minutes) AS total_mins
            FROM sleep_logs
            WHERE assigned_date >= ? AND assigned_date <= ?
            GROUP BY assigned_date
            """,
            (start_iso, end_iso),
        ).fetchall()

        return {
            "study_total": {r["local_date"]: int(r["total_mins"] or 0) for r in study_rows},
            "study_english": {r["local_date"]: int(r["english_mins"] or 0) for r in study_rows},
            "study_reading": {r["local_date"]: int(r["reading_mins"] or 0) for r in study_rows},
            "workout": {r["local_date"]: int(r["cnt"] or 0) for r in workout_rows},
            "workout_marks": {r["local_date"]: 1 for r in mark_rows if int(r["cnt"] or 0) > 0},
            "hydration": {r["local_date"]: int(r["total_ml"] or 0) for r in hydration_rows},
            "nutrition": {r["local_date"]: int(r["cnt"] or 0) for r in meal_rows},
            "rest_confirmed": {r["local_date"]: int(r["confirmed"] or 0) for r in rest_rows},
            "sleep_minutes": {r["assigned_date"]: int(r["total_mins"] or 0) for r in sleep_rows},
        }

    @staticmethod
    def find_earliest_activity_date(conn: sqlite3.Connection) -> date | None:
        candidates: list[str] = []
        queries = [
            "SELECT MIN(local_date) FROM study_sessions",
            "SELECT MIN(local_date) FROM workout_sessions",
            "SELECT MIN(local_date) FROM daily_workout_marks",
            "SELECT MIN(local_date) FROM hydration_logs",
            "SELECT MIN(local_date) FROM meal_logs",
            "SELECT MIN(local_date) FROM rest_logs",
            "SELECT MIN(assigned_date) FROM sleep_logs",
            "SELECT MIN(local_date) FROM custom_habit_logs",
            "SELECT MIN(effective_from) FROM area_goals",
            "SELECT MIN(effective_from) FROM routine_blocks",
        ]
        for q in queries:
            row = conn.execute(q).fetchone()
            if row and row[0]:
                candidates.append(str(row[0]))
        if not candidates:
            return None
        return date.fromisoformat(min(candidates))


class TimerRepository:
    @staticmethod
    def get_active(conn: sqlite3.Connection) -> dict | None:
        return row_to_dict(
            conn.execute(
                """
                SELECT ts.*, a.name AS activity_name, rb.title AS block_title
                FROM active_timer_state ts
                LEFT JOIN activities a ON a.id = ts.activity_id
                LEFT JOIN routine_blocks rb ON rb.id = ts.block_id
                WHERE ts.id = 1
                """
            ).fetchone()
        )

    @staticmethod
    def upsert_active(conn: sqlite3.Connection, data: dict) -> None:
        conn.execute(
            """
            INSERT INTO active_timer_state (
                id, mode, phase, status, focus_duration_seconds, break_duration_seconds,
                accumulated_seconds, phase_started_at_utc, session_started_at_utc,
                local_date, block_id, block_occurrence_date, project_id, task_id,
                activity_id, subject, updated_at_utc
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                mode = excluded.mode,
                phase = excluded.phase,
                status = excluded.status,
                focus_duration_seconds = excluded.focus_duration_seconds,
                break_duration_seconds = excluded.break_duration_seconds,
                accumulated_seconds = excluded.accumulated_seconds,
                phase_started_at_utc = excluded.phase_started_at_utc,
                session_started_at_utc = excluded.session_started_at_utc,
                local_date = excluded.local_date,
                block_id = excluded.block_id,
                block_occurrence_date = excluded.block_occurrence_date,
                project_id = excluded.project_id,
                task_id = excluded.task_id,
                activity_id = excluded.activity_id,
                subject = excluded.subject,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                data["mode"],
                data["phase"],
                data["status"],
                int(data["focus_duration_seconds"]),
                int(data["break_duration_seconds"]),
                int(data["accumulated_seconds"]),
                data.get("phase_started_at_utc"),
                data.get("session_started_at_utc"),
                data["local_date"],
                data.get("block_id"),
                data.get("block_occurrence_date"),
                data.get("project_id"),
                data.get("task_id"),
                data.get("activity_id"),
                data.get("subject", ""),
                data["updated_at_utc"],
            ),
        )

    @staticmethod
    def clear_active(conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM active_timer_state WHERE id = 1")
