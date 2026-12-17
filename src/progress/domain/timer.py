"""Lógica pura de temporizador regressivo e cronômetro baseada em instantes UTC."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from progress.constants import DEFAULT_TIMER_BREAK_MINUTES, DEFAULT_TIMER_FOCUS_MINUTES
from progress.domain.dates import parse_iso_datetime


@dataclass(frozen=True)
class TimerState:
    mode: str = "countdown"       # "countdown" | "stopwatch"
    phase: str = "idle"           # "idle" | "focus" | "break"
    status: str = "idle"          # "idle" | "running" | "paused"
    focus_duration_seconds: int = DEFAULT_TIMER_FOCUS_MINUTES * 60
    break_duration_seconds: int = DEFAULT_TIMER_BREAK_MINUTES * 60
    accumulated_seconds: int = 0
    phase_started_at_utc: str | None = None
    session_started_at_utc: str | None = None
    local_date: str = ""
    block_id: int | None = None
    block_occurrence_date: str | None = None
    project_id: int | None = None
    task_id: int | None = None
    activity_id: int | None = None
    subject: str = ""
    updated_at_utc: str = ""


def compute_elapsed_seconds(state: TimerState, now_utc: datetime) -> int:
    """Calcula tempo decorrido na fase atual usando referência real de horário UTC."""
    base = max(0, int(state.accumulated_seconds))
    if state.status == "running" and state.phase_started_at_utc:
        started = parse_iso_datetime(state.phase_started_at_utc)
        delta = int((now_utc - started).total_seconds())
        if delta > 0:
            return base + delta
    return base


def phase_target_seconds(state: TimerState) -> int:
    if state.phase == "focus":
        return max(60, int(state.focus_duration_seconds))
    if state.phase == "break":
        return max(0, int(state.break_duration_seconds))
    return 0


def compute_display_seconds(state: TimerState, now_utc: datetime) -> int:
    """Retorna os segundos exibidos no relógio conforme modo (regressivo ou crescente) e fase."""
    if state.phase == "idle":
        return max(60, int(state.focus_duration_seconds)) if state.mode == "countdown" else 0
    elapsed = compute_elapsed_seconds(state, now_utc)
    if state.mode == "stopwatch" and state.phase == "focus":
        return elapsed
    target = phase_target_seconds(state)
    return max(0, target - elapsed)


def is_phase_expired(state: TimerState, now_utc: datetime) -> bool:
    """Indica se uma fase em execução atingiu o tempo planejado no modo regressivo."""
    if state.status != "running":
        return False
    if state.phase == "focus":
        if state.mode != "countdown":
            return False
        return compute_elapsed_seconds(state, now_utc) >= phase_target_seconds(state)
    if state.phase == "break":
        return compute_elapsed_seconds(state, now_utc) >= phase_target_seconds(state)
    return False


def compute_recorded_focus_minutes(state: TimerState, now_utc: datetime) -> int:
    """
    Converte o tempo efetivo de foco em minutos inteiros para study_sessions.
    - Descansos e pausas nunca são contabilizados.
    - No modo regressivo, limita ao máximo da duração configurada para o foco.
    - Em sessões parciais ou cronômetro: >= 60s usa piso (elapsed // 60); entre 30s e 59s arredonda para 1 min; < 30s retorna 0.
    """
    if state.phase != "focus":
        return 0
    elapsed = compute_elapsed_seconds(state, now_utc)
    if state.mode == "countdown":
        elapsed = min(elapsed, phase_target_seconds(state))
    if elapsed < 30:
        return 0
    if elapsed < 60:
        return 1
    return elapsed // 60


def format_timer_clock(total_seconds: int) -> str:
    secs = max(0, int(total_seconds))
    hours, rem = divmod(secs, 3600)
    mins, s = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{s:02d}"
    return f"{mins:02d}:{s:02d}"
