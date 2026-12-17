"""Serviço de calendário: grade mensal (segunda), eventos pontuais/recorrentes, conflitos e agenda."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from progress.domain.dates import month_grid_monday, utc_now_iso
from progress.domain.recurrence import (
    expand_calendar_event,
    expand_routine_blocks,
    preview_monthly_recurrence_notes,
)
from progress.domain.validation import validate_required_name, validate_time_minute
from progress.storage.db import DatabaseManager
from progress.storage.repositories import (
    CalendarRepository,
    RoutineRepository,
)


class CalendarService:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def create_event(
        self,
        title: str,
        start_date: date,
        end_date_exclusive: date | None = None,
        all_day: bool = False,
        start_minute: int | None = None,
        end_minute: int | None = None,
        location: str = "",
        description: str = "",
        recurrence_rule: str = "none",
        weekdays_mask: int = 0,
        month_day: int | None = None,
        recurrence_until: date | None = None,
        priority: bool = False,
        origin_type: str = "calendar",
    ) -> int:
        clean = validate_required_name(title, "Título do evento")
        if all_day:
            end_excl = end_date_exclusive or (start_date + timedelta(days=1))
            if end_excl <= start_date:
                raise ValueError("Data final do evento deve ser posterior ao início.")
            s_min = None
            e_min = None
        else:
            end_excl = end_date_exclusive or (start_date + timedelta(days=1))
            s_min = validate_time_minute(start_minute if start_minute is not None else 9 * 60)
            e_min = end_minute if end_minute is not None else ((s_min or 0) + 60)
            if e_min <= (s_min or 0) or e_min > 1440:
                raise ValueError("Horário de término deve ser após o início (até 24:00).")

        with self.db.transaction() as conn:
            return CalendarRepository.create_event(
                conn,
                {
                    "series_group_id": uuid.uuid4().hex,
                    "title": clean,
                    "description": description.strip(),
                    "location": location.strip(),
                    "all_day": all_day,
                    "start_date": start_date.isoformat(),
                    "end_date_exclusive": end_excl.isoformat(),
                    "start_minute": s_min,
                    "end_minute": e_min,
                    "recurrence_rule": recurrence_rule,
                    "weekdays_mask": weekdays_mask,
                    "month_day": month_day if recurrence_rule == "monthly" else None,
                    "recurrence_until": recurrence_until.isoformat() if recurrence_until else None,
                    "priority": priority,
                    "completed": False,
                    "origin_type": origin_type,
                    "created_at_utc": utc_now_iso(),
                },
            )

    def toggle_event_completed(self, event_id: int, completed: bool) -> None:
        with self.db.transaction() as conn:
            CalendarRepository.update_event(conn, event_id, {"completed": 1 if completed else 0})

    def update_event(self, event_id: int, fields: dict[str, Any]) -> None:
        with self.db.transaction() as conn:
            CalendarRepository.update_event(conn, event_id, fields)

    def delete_event(self, event_id: int) -> None:
        with self.db.transaction() as conn:
            CalendarRepository.delete_event(conn, event_id)

    def cancel_event_occurrence(self, event_id: int, original_date: date) -> None:
        with self.db.transaction() as conn:
            CalendarRepository.upsert_event_exception(
                conn, event_id, original_date.isoformat(), "cancelled"
            )

    def reschedule_event_occurrence(self, event_id: int, original_date: date, new_date: date) -> None:
        with self.db.transaction() as conn:
            CalendarRepository.upsert_event_exception(
                conn, event_id, original_date.isoformat(), "rescheduled", moved_to_date_iso=new_date.isoformat()
            )

    def preview_monthly_notes(self, start_date: date, month_day: int, months: int = 6) -> list[str]:
        return preview_monthly_recurrence_notes(start_date, month_day, months)

    def find_time_conflicts(self, target_date: date, start_minute: int, end_minute: int, exclude_event_id: int | None = None) -> list[str]:
        agenda = self.get_agenda_for_range(target_date, target_date)
        conflicts: list[str] = []
        for item in agenda["items_by_date"].get(target_date, []):
            if item.get("all_day") or item.get("start_minute") is None or item.get("end_minute") is None:
                continue
            if exclude_event_id and item.get("kind") == "event" and item.get("source_id") == exclude_event_id:
                continue
            if start_minute < item["end_minute"] and item["start_minute"] < end_minute:
                conflicts.append(item["title"])
        return conflicts

    def get_agenda_for_range(self, range_start: date, range_end: date) -> dict[str, Any]:
        s_iso = range_start.isoformat()
        e_iso = range_end.isoformat()
        with self.db.read() as conn:
            events = CalendarRepository.list_events(conn)
            e_exc = CalendarRepository.list_event_exceptions_for_range(conn, s_iso, e_iso)
            blocks = RoutineRepository.list_blocks(conn, include_paused=False)
            b_exc = RoutineRepository.list_block_exceptions_for_range(conn, s_iso, e_iso)

        items_by_date: dict[date, list[dict]] = {}
        warnings: list[str] = []

        for ev in events:
            occs, ev_warn = expand_calendar_event(ev, range_start, range_end, e_exc.get(int(ev["id"]), {}))
            warnings.extend(ev_warn)
            for occ in occs:
                items_by_date.setdefault(occ.effective_date, []).append(
                    {
                        "kind": "event",
                        "source_id": occ.source_id,
                        "original_date": occ.original_date,
                        "title": occ.title,
                        "start_minute": occ.start_minute,
                        "end_minute": occ.end_minute,
                        "all_day": occ.all_day,
                        "status": "completed" if occ.extra.get("completed") else occ.status,
                        "priority": bool(occ.extra.get("priority")),
                        "completed": bool(occ.extra.get("completed")),
                        "origin_type": occ.extra.get("origin_type", "calendar"),
                        "location": occ.extra.get("location", ""),
                        "description": occ.extra.get("description", ""),
                    }
                )

        block_occs = expand_routine_blocks(blocks, range_start, range_end, b_exc)
        for occ in block_occs:
            if occ.status == "cancelled":
                continue
            items_by_date.setdefault(occ.effective_date, []).append(
                {
                    "kind": "block",
                    "source_id": occ.source_id,
                    "original_date": occ.original_date,
                    "title": occ.title,
                    "start_minute": occ.start_minute,
                    "end_minute": occ.end_minute,
                    "all_day": False,
                    "status": occ.status,
                    "area": occ.extra.get("area"),
                }
            )

        for d_key in items_by_date:
            items_by_date[d_key].sort(key=lambda x: (0 if x["all_day"] else 1, x["start_minute"] or 0, x["title"]))

        return {
            "items_by_date": items_by_date,
            "warnings": warnings,
        }

    def list_pending_legacy_deadlines(self, from_date: date) -> list[dict]:
        with self.db.read() as conn:
            return CalendarRepository.list_pending_legacy_deadlines(conn, from_date.isoformat())

    def convert_legacy_deadlines_to_events(self, task_ids: list[int]) -> list[int]:
        """Converte prazos futuros escolhidos do Kanban legado em eventos independentes sem duplicar existentes."""
        created_ids: list[int] = []
        with self.db.transaction() as conn:
            existing_events = CalendarRepository.list_events(conn)
            existing_keys = {
                (ev["title"].strip().lower(), ev["start_date"]) for ev in existing_events
            }
            for tid in task_ids:
                row = conn.execute(
                    """
                    SELECT t.id, t.title, t.description, t.due_date, t.migrated_event_id, p.name AS project_name
                    FROM tasks t
                    LEFT JOIN projects p ON p.id = t.project_id
                    WHERE t.id = ?
                    """,
                    (int(tid),),
                ).fetchone()
                if not row or not row["due_date"] or row["migrated_event_id"] is not None:
                    continue
                due_iso = str(row["due_date"])
                due_d = date.fromisoformat(due_iso)
                p_name = (row["project_name"] or "").strip()
                title = f"{p_name}: {row['title']}" if p_name else str(row["title"])
                dup = next(
                    (
                        ev for ev in existing_events
                        if ev["start_date"] == due_iso
                        and ev["title"].strip().lower() in (title.lower(), str(row["title"]).strip().lower())
                    ),
                    None,
                )
                if dup:
                    CalendarRepository.mark_task_migrated_to_event(conn, int(tid), int(dup["id"]))
                    continue
                ev_id = CalendarRepository.create_event(
                    conn,
                    {
                        "series_group_id": uuid.uuid4().hex,
                        "title": title,
                        "description": str(row["description"] or ""),
                        "location": "",
                        "all_day": True,
                        "start_date": due_iso,
                        "end_date_exclusive": (due_d + timedelta(days=1)).isoformat(),
                        "start_minute": None,
                        "end_minute": None,
                        "recurrence_rule": "none",
                        "weekdays_mask": 0,
                        "month_day": None,
                        "recurrence_until": None,
                        "priority": False,
                        "completed": False,
                        "origin_type": "calendar",
                        "created_at_utc": utc_now_iso(),
                    },
                )
                existing_keys.add((title.lower(), due_iso))
                CalendarRepository.mark_task_migrated_to_event(conn, int(tid), ev_id)
                created_ids.append(ev_id)
        return created_ids

    def dismiss_legacy_deadlines(self, task_ids: list[int]) -> None:
        with self.db.transaction() as conn:
            CalendarRepository.dismiss_legacy_deadlines(conn, task_ids)

    def get_month_view(self, year: int, month: int) -> dict[str, Any]:
        weeks = month_grid_monday(year, month)
        agenda = self.get_agenda_for_range(weeks[0][0], weeks[-1][-1])
        return {
            "year": year,
            "month": month,
            "weeks": weeks,
            "items_by_date": agenda["items_by_date"],
            "warnings": agenda["warnings"],
        }
