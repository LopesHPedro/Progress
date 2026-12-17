"""Modelos puros e DTOs de domínio."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class AreaProgress:
    area: str
    local_date: date
    actual: int
    goal: int
    unit: str
    level: int            # 0..4
    state: str            # "future", "free", "extra", "zero", "progress"
    xp: int
    percentage_exact: float
    detail_text: str = ""


@dataclass(frozen=True)
class XPBreakdownItem:
    local_date: date
    area: str
    area_label: str
    actual: int
    goal: int
    unit: str
    xp: int
    reason: str


@dataclass(frozen=True)
class LevelSummary:
    total_xp: int
    level: int
    xp_in_level: int
    xp_for_next_level: int
    xp_remaining: int


@dataclass(frozen=True)
class ConsistencyMetrics:
    completed_days: int
    planned_closed_days: int
    rate_percent: float | None
    label: str
    current_streak: int
    best_streak: int
    today_status: str     # "met", "pending", "free", "extra"


@dataclass(frozen=True)
class RecurrenceOccurrence:
    source_id: int
    original_date: date
    effective_date: date
    title: str
    start_minute: int | None
    end_minute: int | None
    all_day: bool
    status: str           # "pending", "in_progress", "completed", "skipped", "cancelled", "rescheduled"
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RecordEntry:
    exercise_name: str
    variation: str
    unit: str
    best_value: int
    achieved_date: date
    session_id: int
    template_name: str
