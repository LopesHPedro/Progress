"""Serviço de estudos: sessões vinculadas a blocos/avulsas, divisão na meia-noite e totais filtráveis."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from progress.domain.dates import split_study_span_by_local_date, utc_now_iso
from progress.domain.validation import validate_positive_int
from progress.services.routine_service import RoutineService
from progress.storage.db import DatabaseManager
from progress.storage.repositories import ActivityRepository, StudyRepository


class StudyService:
    def __init__(self, db: DatabaseManager, routine: RoutineService) -> None:
        self.db = db
        self.routine = routine

    def record_session(
        self,
        local_date: date,
        duration_minutes: int,
        project_id: int | None = None,
        activity_id: int | None = None,
        subject: str = "",
        block_id: int | None = None,
        block_occurrence_date: date | None = None,
        task_id: int | None = None,
        idempotency_key: str | None = None,
    ) -> int:
        dur = validate_positive_int(duration_minutes, "Duração do estudo")
        tz_name = self.routine.timezone_name()
        key = idempotency_key or uuid.uuid4().hex
        now_utc = utc_now_iso()
        with self.db.transaction() as conn:
            ActivityRepository.touch_usage(conn, activity_id, now_utc)
            return StudyRepository.create_session(
                conn,
                {
                    "local_date": local_date.isoformat(),
                    "duration_minutes": dur,
                    "project_id": None,
                    "activity_id": activity_id,
                    "subject": subject.strip(),
                    "block_id": block_id,
                    "block_occurrence_date": block_occurrence_date.isoformat() if block_occurrence_date else None,
                    "task_id": None,
                    "started_at_utc": None,
                    "ended_at_utc": None,
                    "tz_name": tz_name,
                    "idempotency_key": key,
                    "created_at_utc": now_utc,
                },
            )

    def record_session_span(
        self,
        start_local: datetime,
        end_local: datetime,
        project_id: int | None = None,
        activity_id: int | None = None,
        subject: str = "",
        block_id: int | None = None,
        block_occurrence_date: date | None = None,
        task_id: int | None = None,
        idempotency_key: str | None = None,
    ) -> list[int]:
        """Distribui minutos por dia quando o estudo com início e fim atravessa meia-noite."""
        tz_name = self.routine.timezone_name()
        slices = split_study_span_by_local_date(start_local, end_local, tz_name)
        base_key = idempotency_key or uuid.uuid4().hex
        ids: list[int] = []
        now_utc = utc_now_iso()
        with self.db.transaction() as conn:
            ActivityRepository.touch_usage(conn, activity_id, now_utc)
            for idx, (slice_date, mins, s_utc, e_utc) in enumerate(slices):
                sid = StudyRepository.create_session(
                    conn,
                    {
                        "local_date": slice_date.isoformat(),
                        "duration_minutes": mins,
                        "project_id": None,
                        "activity_id": activity_id,
                        "subject": subject.strip(),
                        "block_id": block_id,
                        "block_occurrence_date": block_occurrence_date.isoformat() if block_occurrence_date else None,
                        "task_id": None,
                        "started_at_utc": s_utc.isoformat(),
                        "ended_at_utc": e_utc.isoformat(),
                        "tz_name": tz_name,
                        "idempotency_key": f"{base_key}:{idx}",
                        "created_at_utc": now_utc,
                    },
                )
                ids.append(sid)
        return ids

    def update_session(
        self,
        session_id: int,
        local_date: date,
        duration_minutes: int,
        project_id: int | None = None,
        activity_id: int | None = None,
        subject: str = "",
    ) -> None:
        dur = validate_positive_int(duration_minutes, "Duração do estudo")
        with self.db.transaction() as conn:
            ActivityRepository.touch_usage(conn, activity_id, utc_now_iso())
            StudyRepository.update_session(
                conn, session_id, dur, None, activity_id, subject.strip(), local_date.isoformat()
            )

    def update_session_classification(
        self,
        session_id: int,
        project_id: int | None = None,
        task_id: int | None = None,
        activity_id: int | None = None,
        subject: str = "",
        duration_minutes: int | None = None,
    ) -> None:
        dur = validate_positive_int(duration_minutes, "Duração do estudo") if duration_minutes is not None else None
        with self.db.transaction() as conn:
            ActivityRepository.touch_usage(conn, activity_id, utc_now_iso())
            StudyRepository.update_session_classification(
                conn, session_id, None, None, activity_id, subject.strip(), duration_minutes=dur
            )

    def delete_session(self, session_id: int) -> None:
        with self.db.transaction() as conn:
            StudyRepository.delete_session(conn, session_id)

    def list_sessions(
        self,
        start_date: date | None = None,
        end_date: date | None = None,
        project_id: int | None = None,
        activity_id: int | None = None,
    ) -> list[dict]:
        with self.db.read() as conn:
            return StudyRepository.list_sessions(
                conn,
                start_iso=start_date.isoformat() if start_date else None,
                end_iso=end_date.isoformat() if end_date else None,
                project_id=project_id,
                activity_id=activity_id,
            )

    def summarize_totals(
        self,
        start_date: date,
        end_date: date,
        project_id: int | None = None,
        activity_id: int | None = None,
    ) -> dict:
        sessions = self.list_sessions(start_date, end_date, project_id=None, activity_id=activity_id)
        total_minutes = sum(int(s["duration_minutes"]) for s in sessions)
        by_activity: dict[str, int] = {}
        for s in sessions:
            a_name = s.get("activity_name") or "Sem atividade"
            by_activity[a_name] = by_activity.get(a_name, 0) + int(s["duration_minutes"])
        return {
            "total_minutes": total_minutes,
            "session_count": len(sessions),
            "by_activity": by_activity,
            "sessions": sessions,
        }
