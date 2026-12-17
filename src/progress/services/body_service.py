"""Serviço de corpo e descanso: hidratação, alimentação, sono, descanso e marcações simples de treino."""

from __future__ import annotations

from datetime import date, datetime

from progress.constants import CARDIO_MODALITIES, WORKOUT_MODALITY_LABELS
from progress.domain.dates import compute_sleep_span, parse_iso_datetime, utc_now_iso, week_bounds_monday
from progress.domain.progress_calc import compute_workout_week_progress
from progress.domain.validation import find_overlapping_intervals, validate_positive_int, validate_required_name
from progress.services.routine_service import RoutineService
from progress.storage.db import DatabaseManager
from progress.storage.repositories import BodyRepository, DailyWorkoutRepository


class BodyService:
    def __init__(self, db: DatabaseManager, routine: RoutineService) -> None:
        self.db = db
        self.routine = routine

    # --- Hidratação ---
    def log_water(self, amount_ml: int, local_date: date | None = None, idempotency_key: str | None = None) -> int:
        ml = validate_positive_int(amount_ml, "Volume de água (ml)")
        d = (local_date or self.routine.today()).isoformat()
        with self.db.transaction() as conn:
            return BodyRepository.add_hydration(
                conn, d, ml, utc_now_iso(), self.routine.timezone_name(), idempotency_key
            )

    def delete_water(self, log_id: int) -> None:
        with self.db.transaction() as conn:
            BodyRepository.delete_hydration(conn, log_id)

    def list_water(self, start_date: date, end_date: date) -> list[dict]:
        with self.db.read() as conn:
            return BodyRepository.list_hydration(conn, start_date.isoformat(), end_date.isoformat())

    # --- Alimentação ---
    def log_meal(
        self,
        name: str,
        description: str = "",
        local_date: date | None = None,
        idempotency_key: str | None = None,
    ) -> int:
        clean = validate_required_name(name, "Nome da refeição")
        d = (local_date or self.routine.today()).isoformat()
        with self.db.transaction() as conn:
            return BodyRepository.add_meal(
                conn, d, clean, description.strip(), utc_now_iso(), self.routine.timezone_name(), idempotency_key
            )

    def delete_meal(self, log_id: int) -> None:
        with self.db.transaction() as conn:
            BodyRepository.delete_meal(conn, log_id)

    def list_meals(self, start_date: date, end_date: date) -> list[dict]:
        with self.db.read() as conn:
            return BodyRepository.list_meals(conn, start_date.isoformat(), end_date.isoformat())

    # --- Sono ---
    def check_sleep_overlap(self, start_local: datetime, end_local: datetime) -> list[int]:
        s_utc, e_utc, _, _ = compute_sleep_span(start_local, end_local, self.routine.timezone_name())
        with self.db.read() as conn:
            existing = BodyRepository.list_sleep(conn)
        spans = [
            (int(r["id"]), parse_iso_datetime(r["start_utc"]), parse_iso_datetime(r["end_utc"]))
            for r in existing
        ]
        return find_overlapping_intervals(s_utc, e_utc, spans)

    def log_sleep(
        self,
        start_local: datetime,
        end_local: datetime,
        readiness_rating: int | None = None,
        notes: str = "",
        allow_overlap: bool = False,
    ) -> tuple[int, list[int]]:
        tz_name = self.routine.timezone_name()
        s_utc, e_utc, dur_min, assigned = compute_sleep_span(start_local, end_local, tz_name)
        overlaps = self.check_sleep_overlap(start_local, end_local)
        if overlaps and not allow_overlap:
            raise ValueError(
                f"O intervalo de sono se sobrepõe a {len(overlaps)} registro(s) existente(s)."
            )
        if readiness_rating is not None and not (1 <= int(readiness_rating) <= 5):
            raise ValueError("Avaliação deve ser entre 1 e 5.")
        with self.db.transaction() as conn:
            sid = BodyRepository.add_sleep(
                conn,
                assigned_date_iso=assigned.isoformat(),
                start_utc=s_utc.isoformat(),
                end_utc=e_utc.isoformat(),
                duration_minutes=dur_min,
                tz_name=tz_name,
                readiness_rating=readiness_rating,
                notes=notes.strip(),
                created_at_utc=utc_now_iso(),
            )
        return sid, overlaps

    def delete_sleep(self, log_id: int) -> None:
        with self.db.transaction() as conn:
            BodyRepository.delete_sleep(conn, log_id)

    def list_sleep(self, start_date: date | None = None, end_date: date | None = None) -> list[dict]:
        with self.db.read() as conn:
            return BodyRepository.list_sleep(
                conn,
                start_date.isoformat() if start_date else None,
                end_date.isoformat() if end_date else None,
            )

    # --- Descanso e pausa ---
    def confirm_planned_rest(self, local_date: date | None = None, notes: str = "") -> int:
        d = (local_date or self.routine.today()).isoformat()
        with self.db.transaction() as conn:
            return BodyRepository.add_rest(
                conn, d, "planned_rest", 0, True, notes.strip(), utc_now_iso(), self.routine.timezone_name()
            )

    def log_break(self, duration_minutes: int, local_date: date | None = None, notes: str = "") -> int:
        dur = validate_positive_int(duration_minutes, "Duração da pausa")
        d = (local_date or self.routine.today()).isoformat()
        with self.db.transaction() as conn:
            return BodyRepository.add_rest(
                conn, d, "break", dur, True, notes.strip(), utc_now_iso(), self.routine.timezone_name()
            )

    def delete_rest(self, log_id: int) -> None:
        with self.db.transaction() as conn:
            BodyRepository.delete_rest(conn, log_id)

    def list_rest(self, start_date: date, end_date: date) -> list[dict]:
        with self.db.read() as conn:
            return BodyRepository.list_rest(conn, start_date.isoformat(), end_date.isoformat())

    # --- Marcações diárias simplificadas de Treino (v5) ---
    def get_workout_marks_for_date(self, target_date: date | None = None) -> set[str]:
        d_iso = (target_date or self.routine.today()).isoformat()
        with self.db.read() as conn:
            return set(DailyWorkoutRepository.list_marks_for_date(conn, d_iso))

    def get_workout_marks_range(self, start_date: date, end_date: date) -> dict[date, set[str]]:
        with self.db.read() as conn:
            rows = DailyWorkoutRepository.list_marks(conn, start_date.isoformat(), end_date.isoformat())
        grouped: dict[date, set[str]] = {}
        for r in rows:
            grouped.setdefault(date.fromisoformat(r["local_date"]), set()).add(str(r["modality"]))
        return grouped

    def toggle_workout_modality(self, target_date: date, modality: str, active: bool) -> set[str]:
        if modality not in WORKOUT_MODALITY_LABELS:
            raise ValueError(f"Modalidade inválida: {modality}")
        d_iso = target_date.isoformat()
        with self.db.transaction() as conn:
            if active:
                DailyWorkoutRepository.set_mark(conn, d_iso, modality, utc_now_iso())
            else:
                DailyWorkoutRepository.remove_mark(conn, d_iso, modality)
            return set(DailyWorkoutRepository.list_marks_for_date(conn, d_iso))

    def clear_workout_marks_for_date(self, target_date: date) -> None:
        with self.db.transaction() as conn:
            DailyWorkoutRepository.clear_date(conn, target_date.isoformat())

    def get_workout_week_summary(self, target_date: date | None = None) -> dict:
        ref = target_date or self.routine.today()
        mon, sun = week_bounds_monday(ref)
        marks = self.get_workout_marks_range(mon, sun)
        prog = compute_workout_week_progress(marks, mon)
        cal_goal, card_goal, enabled = self.routine.get_workout_weekly_goal_for_week(mon)
        if not enabled:
            cal_goal, card_goal = 0, 0
        mods_today = sorted(marks.get(ref, set()))
        has_cal_today = "calisthenics" in mods_today
        has_cardio_today = any(m in CARDIO_MODALITIES for m in mods_today)
        return {
            "date": ref,
            "week_start": mon,
            "week_end": sun,
            "calisthenics_days": prog["calisthenics_days"],
            "cardio_days": prog["cardio_days"],
            "active_days": prog["active_days"],
            "calisthenics_goal": cal_goal,
            "cardio_goal": card_goal,
            "weekly_enabled": enabled,
            "modalities_today": mods_today,
            "modalities_labels_today": [WORKOUT_MODALITY_LABELS[m] for m in mods_today if m in WORKOUT_MODALITY_LABELS],
            "has_calisthenics_today": has_cal_today,
            "has_cardio_today": has_cardio_today,
        }
