"""Serviço de gerenciamento de tempo: temporizador regressivo e cronômetro persistidos em UTC."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from progress.constants import DEFAULT_TIMER_BREAK_MINUTES, DEFAULT_TIMER_FOCUS_MINUTES
from progress.domain.dates import parse_iso_datetime, split_study_span_by_local_date, utc_now
from progress.domain.timer import (
    TimerState,
    compute_display_seconds,
    compute_elapsed_seconds,
    compute_recorded_focus_minutes,
    format_timer_clock,
    is_phase_expired,
)
from progress.domain.validation import validate_non_negative_int, validate_positive_int
from progress.services.routine_service import RoutineService
from progress.storage.db import DatabaseManager
from progress.storage.repositories import ActivityRepository, StudyRepository, TimerRepository


class ActiveSessionExistsError(RuntimeError):
    """Lançada quando já existe uma sessão de foco em execução ou pausada."""


class TimerService:
    def __init__(self, db: DatabaseManager, routine: RoutineService) -> None:
        self.db = db
        self.routine = routine

    def get_defaults(self) -> tuple[int, int]:
        prefs = self.routine.get_preferences()
        focus_min = int(prefs.get("timer_focus_minutes", DEFAULT_TIMER_FOCUS_MINUTES))
        break_min = int(prefs.get("timer_break_minutes", DEFAULT_TIMER_BREAK_MINUTES))
        return max(1, focus_min), max(0, break_min)

    def save_defaults(self, focus_minutes: int, break_minutes: int) -> tuple[int, int]:
        f_min = validate_positive_int(focus_minutes, "Duração de foco (min)")
        b_min = validate_non_negative_int(break_minutes, "Duração de descanso (min)")
        self.routine.update_preferences(
            {"timer_focus_minutes": f_min, "timer_break_minutes": b_min}
        )
        # Se estiver ocioso, atualizar display salvo
        with self.db.transaction() as conn:
            row = TimerRepository.get_active(conn)
            if row and row["phase"] == "idle":
                row["focus_duration_seconds"] = f_min * 60
                row["break_duration_seconds"] = b_min * 60
                row["updated_at_utc"] = utc_now().isoformat()
                TimerRepository.upsert_active(conn, row)
        return f_min, b_min

    def restore_defaults(self) -> tuple[int, int]:
        return self.save_defaults(DEFAULT_TIMER_FOCUS_MINUTES, DEFAULT_TIMER_BREAK_MINUTES)

    def _row_to_state(self, row: dict | None, prefs_focus_min: int, prefs_break_min: int) -> TimerState:
        if not row:
            return TimerState(
                mode="countdown",
                phase="idle",
                status="idle",
                focus_duration_seconds=prefs_focus_min * 60,
                break_duration_seconds=prefs_break_min * 60,
                local_date=self.routine.today().isoformat(),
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

    def get_snapshot(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = now_utc or utc_now()
        def_focus, def_break = self.get_defaults()
        with self.db.read() as conn:
            row = TimerRepository.get_active(conn)
        state = self._row_to_state(row, def_focus, def_break)
        elapsed = compute_elapsed_seconds(state, now)
        display_sec = compute_display_seconds(state, now)
        act_name = row.get("activity_name") if row else None
        subj = (state.subject or "").strip()
        if act_name and subj and subj.lower() != act_name.lower():
            ctx_lbl = f"{act_name} · {subj}"
        else:
            ctx_lbl = act_name or subj or (row.get("block_title") if row else None) or "Sem atividade"
        return {
            "state": state,
            "elapsed_seconds": elapsed,
            "display_seconds": display_sec,
            "clock_text": format_timer_clock(display_sec),
            "expired": is_phase_expired(state, now),
            "is_active": state.phase != "idle",
            "is_focus_active": state.phase == "focus",
            "break_ready": state.phase == "break" and state.status == "paused" and state.accumulated_seconds == 0,
            "activity_name": act_name,
            "block_title": row.get("block_title") if row else None,
            "context_label": ctx_lbl,
        }

    def set_idle_config(
        self,
        mode: str | None = None,
        focus_minutes: int | None = None,
        break_minutes: int | None = None,
    ) -> dict[str, Any]:
        if mode is not None and mode not in ("countdown", "stopwatch"):
            raise ValueError("Modo inválido.")
        def_focus, def_break = self.get_defaults()
        now_iso = utc_now().isoformat()
        with self.db.transaction() as conn:
            row = TimerRepository.get_active(conn)
            if row and row["phase"] != "idle":
                raise ActiveSessionExistsError("Finalize ou reinicie a sessão atual antes de alterar o modo.")
            cur_mode = mode or (row["mode"] if row else "countdown")
            f_sec = (
                validate_positive_int(focus_minutes, "Foco") * 60
                if focus_minutes is not None
                else (int(row["focus_duration_seconds"]) if row else def_focus * 60)
            )
            b_sec = (
                validate_non_negative_int(break_minutes, "Descanso") * 60
                if break_minutes is not None
                else (int(row["break_duration_seconds"]) if row else def_break * 60)
            )
            TimerRepository.upsert_active(
                conn,
                {
                    "mode": cur_mode,
                    "phase": "idle",
                    "status": "idle",
                    "focus_duration_seconds": f_sec,
                    "break_duration_seconds": b_sec,
                    "accumulated_seconds": 0,
                    "phase_started_at_utc": None,
                    "session_started_at_utc": None,
                    "local_date": self.routine.today().isoformat(),
                    "block_id": row.get("block_id") if row else None,
                    "block_occurrence_date": row.get("block_occurrence_date") if row else None,
                    "project_id": row.get("project_id") if row else None,
                    "task_id": row.get("task_id") if row else None,
                    "activity_id": row.get("activity_id") if row else None,
                    "subject": row.get("subject", "") if row else "",
                    "updated_at_utc": now_iso,
                },
            )
        return self.get_snapshot()

    def start_focus(
        self,
        mode: str = "countdown",
        local_date: date | None = None,
        block_id: int | None = None,
        block_occurrence_date: date | None = None,
        project_id: int | None = None,
        task_id: int | None = None,
        activity_id: int | None = None,
        subject: str = "",
        focus_minutes: int | None = None,
        break_minutes: int | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        if mode not in ("countdown", "stopwatch"):
            raise ValueError("Modo de temporizador inválido.")
        now = now_utc or utc_now()
        now_iso = now.isoformat()
        def_focus, def_break = self.get_defaults()

        with self.db.transaction() as conn:
            existing = TimerRepository.get_active(conn)
            if existing and existing["phase"] == "focus" and existing["status"] in ("running", "paused"):
                raise ActiveSessionExistsError(
                    "Já existe uma sessão de foco em andamento. Pause, finalize ou reinicie antes de iniciar outra."
                )

            f_min = validate_positive_int(focus_minutes, "Foco") if focus_minutes is not None else def_focus
            b_min = validate_non_negative_int(break_minutes, "Descanso") if break_minutes is not None else def_break
            d_iso = (local_date or self.routine.today()).isoformat()
            occ_iso = block_occurrence_date.isoformat() if block_occurrence_date else (d_iso if block_id else None)

            TimerRepository.upsert_active(
                conn,
                {
                    "mode": mode,
                    "phase": "focus",
                    "status": "running",
                    "focus_duration_seconds": f_min * 60,
                    "break_duration_seconds": b_min * 60,
                    "accumulated_seconds": 0,
                    "phase_started_at_utc": now_iso,
                    "session_started_at_utc": f"{now_iso}:{uuid.uuid4().hex[:8]}",
                    "local_date": d_iso,
                    "block_id": block_id,
                    "block_occurrence_date": occ_iso,
                    "project_id": None,
                    "task_id": None,
                    "activity_id": activity_id,
                    "subject": subject.strip(),
                    "updated_at_utc": now_iso,
                },
            )
        return self.get_snapshot(now)

    def pause(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = now_utc or utc_now()
        def_focus, def_break = self.get_defaults()
        with self.db.transaction() as conn:
            row = TimerRepository.get_active(conn)
            if not row or row["status"] != "running":
                return self.get_snapshot(now)
            state = self._row_to_state(row, def_focus, def_break)
            elapsed = compute_elapsed_seconds(state, now)
            row["accumulated_seconds"] = elapsed
            row["status"] = "paused"
            row["phase_started_at_utc"] = None
            row["updated_at_utc"] = now.isoformat()
            TimerRepository.upsert_active(conn, row)
        return self.get_snapshot(now)

    def resume(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = now_utc or utc_now()
        with self.db.transaction() as conn:
            row = TimerRepository.get_active(conn)
            if not row or row["status"] != "paused":
                return self.get_snapshot(now)
            row["status"] = "running"
            row["phase_started_at_utc"] = now.isoformat()
            row["updated_at_utc"] = now.isoformat()
            TimerRepository.upsert_active(conn, row)
        return self.get_snapshot(now)

    def reset(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = now_utc or utc_now()
        def_focus, def_break = self.get_defaults()
        with self.db.transaction() as conn:
            row = TimerRepository.get_active(conn)
            mode = row["mode"] if row else "countdown"
            f_sec = int(row["focus_duration_seconds"]) if row else def_focus * 60
            b_sec = int(row["break_duration_seconds"]) if row else def_break * 60
            TimerRepository.upsert_active(
                conn,
                {
                    "mode": mode,
                    "phase": "idle",
                    "status": "idle",
                    "focus_duration_seconds": f_sec,
                    "break_duration_seconds": b_sec,
                    "accumulated_seconds": 0,
                    "phase_started_at_utc": None,
                    "session_started_at_utc": None,
                    "local_date": self.routine.today().isoformat(),
                    "block_id": None,
                    "block_occurrence_date": None,
                    "project_id": None,
                    "task_id": None,
                    "activity_id": None,
                    "subject": "",
                    "updated_at_utc": now.isoformat(),
                },
            )
        return self.get_snapshot(now)

    def start_break(self, now_utc: datetime | None = None) -> dict[str, Any]:
        return self.resume(now_utc=now_utc)

    def finish_and_start_focus(self, now_utc: datetime | None = None, **start_kwargs) -> dict[str, Any]:
        """Finaliza a sessão de foco aberta (gravando o tempo parcial) e inicia outra."""
        now = now_utc or utc_now()
        self.finish_focus(now_utc=now, enter_break=False)
        return self.start_focus(now_utc=now, **start_kwargs)

    def skip_break(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = now_utc or utc_now()
        with self.db.read() as conn:
            row = TimerRepository.get_active(conn)
        if not row or row["phase"] != "break":
            return self.get_snapshot(now)
        return self.reset(now)

    def update_active_context(
        self,
        project_id: int | None = None,
        task_id: int | None = None,
        activity_id: int | None = None,
        subject: str = "",
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        now = now_utc or utc_now()
        with self.db.transaction() as conn:
            row = TimerRepository.get_active(conn)
            if not row or row["phase"] == "idle":
                return self.get_snapshot(now)
            row["project_id"] = None
            row["task_id"] = None
            row["activity_id"] = activity_id
            row["subject"] = subject.strip()
            row["updated_at_utc"] = now.isoformat()
            ActivityRepository.touch_usage(conn, activity_id, now.isoformat())
            TimerRepository.upsert_active(conn, row)
        return self.get_snapshot(now)

    def finish_focus(
        self,
        now_utc: datetime | None = None,
        enter_break: bool = False,
        break_ready: bool = False,
    ) -> dict[str, Any]:
        """
        Finaliza a sessão de foco atual e grava os minutos efetivos em study_sessions.
        Nunca contabiliza descansos nem pausas como estudo.
        Se a sessão contínua atravessar a meia-noite local, distribui os minutos por dia sem duplicar.
        """
        now = now_utc or utc_now()
        def_focus, def_break = self.get_defaults()
        tz_name = self.routine.timezone_name()
        recorded_minutes = 0
        session_id: int | None = None

        with self.db.transaction() as conn:
            row = TimerRepository.get_active(conn)
            if not row or row["phase"] != "focus":
                return {
                    "recorded_minutes": 0,
                    "session_id": None,
                    "entered_break": False,
                    "break_ready": False,
                    "snapshot": self.get_snapshot(now),
                }

            state = self._row_to_state(row, def_focus, def_break)
            recorded_minutes = compute_recorded_focus_minutes(state, now)

            if recorded_minutes > 0:
                ActivityRepository.touch_usage(conn, state.activity_id, now.isoformat())
                base_idem = f"timer:{state.session_started_at_utc or state.local_date}"
                raw_start = (state.session_started_at_utc or "").rsplit(":", 1)[0] if state.session_started_at_utc else ""
                tz = ZoneInfo(tz_name)
                did_split = False
                if raw_start:
                    try:
                        s_dt = parse_iso_datetime(raw_start).astimezone(tz)
                        e_dt = now.astimezone(tz)
                        if state.mode == "countdown" and state.accumulated_seconds == 0:
                            e_dt = min(e_dt, s_dt + timedelta(minutes=recorded_minutes))
                        if e_dt.date() > s_dt.date() and state.accumulated_seconds == 0:
                            # Sessão contínua cruzou a meia-noite: distribuir recorded_minutes proporcionalmente
                            span_slices = split_study_span_by_local_date(s_dt, e_dt, tz_name)
                            raw_tot = sum(m for _, m, _, _ in span_slices)
                            if raw_tot > 0 and len(span_slices) > 1:
                                remaining = recorded_minutes
                                for idx, (sl_d, sl_m, sl_s_utc, sl_e_utc) in enumerate(span_slices):
                                    if idx == len(span_slices) - 1:
                                        alloc = max(0, remaining)
                                    else:
                                        alloc = max(1, (recorded_minutes * sl_m) // raw_tot)
                                        alloc = min(alloc, remaining)
                                    remaining -= alloc
                                    if alloc > 0:
                                        subj = state.subject if idx == 0 else (f"{state.subject} (continuação)" if state.subject else "Continuação")
                                        session_id = StudyRepository.create_session(
                                            conn,
                                            {
                                                "local_date": sl_d.isoformat(),
                                                "duration_minutes": alloc,
                                                "project_id": state.project_id,
                                                "activity_id": state.activity_id,
                                                "subject": subj,
                                                "block_id": state.block_id,
                                                "block_occurrence_date": state.block_occurrence_date,
                                                "task_id": state.task_id,
                                                "started_at_utc": sl_s_utc.isoformat(),
                                                "ended_at_utc": sl_e_utc.isoformat(),
                                                "tz_name": tz_name,
                                                "idempotency_key": f"{base_idem}:{idx}",
                                                "created_at_utc": now.isoformat(),
                                            },
                                        )
                                did_split = True
                    except Exception:
                        did_split = False

                if not did_split:
                    session_id = StudyRepository.create_session(
                        conn,
                        {
                            "local_date": state.local_date,
                            "duration_minutes": recorded_minutes,
                            "project_id": state.project_id,
                            "activity_id": state.activity_id,
                            "subject": state.subject,
                            "block_id": state.block_id,
                            "block_occurrence_date": state.block_occurrence_date,
                            "task_id": state.task_id,
                            "started_at_utc": raw_start or None,
                            "ended_at_utc": now.isoformat(),
                            "tz_name": tz_name,
                            "idempotency_key": base_idem,
                            "created_at_utc": now.isoformat(),
                        },
                    )

            should_break = (enter_break or break_ready) and state.break_duration_seconds > 0
            if should_break:
                TimerRepository.upsert_active(
                    conn,
                    {
                        "mode": "countdown",
                        "phase": "break",
                        "status": "paused" if break_ready else "running",
                        "focus_duration_seconds": state.focus_duration_seconds,
                        "break_duration_seconds": state.break_duration_seconds,
                        "accumulated_seconds": 0,
                        "phase_started_at_utc": None if break_ready else now.isoformat(),
                        "session_started_at_utc": None,
                        "local_date": state.local_date,
                        "block_id": state.block_id,
                        "block_occurrence_date": state.block_occurrence_date,
                        "project_id": state.project_id,
                        "task_id": state.task_id,
                        "activity_id": state.activity_id,
                        "subject": state.subject,
                        "updated_at_utc": now.isoformat(),
                    },
                )
            else:
                TimerRepository.upsert_active(
                    conn,
                    {
                        "mode": state.mode,
                        "phase": "idle",
                        "status": "idle",
                        "focus_duration_seconds": state.focus_duration_seconds,
                        "break_duration_seconds": state.break_duration_seconds,
                        "accumulated_seconds": 0,
                        "phase_started_at_utc": None,
                        "session_started_at_utc": None,
                        "local_date": self.routine.today().isoformat(),
                        "block_id": None,
                        "block_occurrence_date": None,
                        "project_id": None,
                        "task_id": None,
                        "activity_id": None,
                        "subject": "",
                        "updated_at_utc": now.isoformat(),
                    },
                )

        return {
            "recorded_minutes": recorded_minutes,
            "session_id": session_id,
            "entered_break": should_break,
            "break_ready": bool(break_ready and should_break),
            "snapshot": self.get_snapshot(now),
        }

    def check_phase_transition(self, now_utc: datetime | None = None) -> dict[str, Any] | None:
        """Verifica se o período atual expirou e realiza a transição automática."""
        now = now_utc or utc_now()
        snap = self.get_snapshot(now)
        if not snap["expired"]:
            return None

        state: TimerState = snap["state"]
        if state.phase == "focus":
            res = self.finish_focus(now_utc=now, enter_break=False, break_ready=True)
            return {
                "event": "focus_completed",
                "recorded_minutes": res["recorded_minutes"],
                "session_id": res["session_id"],
                "entered_break": res["entered_break"],
                "break_ready": res["break_ready"],
                "snapshot": res["snapshot"],
            }
        if state.phase == "break":
            new_snap = self.reset(now_utc=now)
            return {
                "event": "break_completed",
                "recorded_minutes": 0,
                "session_id": None,
                "entered_break": False,
                "snapshot": new_snap,
            }
        return None
