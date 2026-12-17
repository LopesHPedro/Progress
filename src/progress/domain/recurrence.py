"""Expansão pura de recorrência de eventos e blocos de rotina dentro de intervalos."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Iterable

from progress.domain.dates import mask_includes_date
from progress.domain.models import RecurrenceOccurrence


def expand_calendar_event(
    event: dict,
    range_start: date,
    range_end: date,
    exceptions_by_orig_date: dict[date, dict],
) -> tuple[list[RecurrenceOccurrence], list[str]]:
    """
    Expande um evento (pontual ou recorrente) somente para [range_start, range_end].
    Retorna ocorrências e eventuais avisos (ex.: dia 31 pulado em fevereiro).
    """
    rule = event["recurrence_rule"]
    start_date = date.fromisoformat(event["start_date"])
    until_date = date.fromisoformat(event["recurrence_until"]) if event.get("recurrence_until") else None
    effective_end = min(range_end, until_date) if until_date else range_end

    occurrences: list[RecurrenceOccurrence] = []
    warnings: list[str] = []

    if rule == "none":
        end_excl = date.fromisoformat(event["end_date_exclusive"])
        cur = start_date
        while cur < end_excl:
            exc = exceptions_by_orig_date.get(cur)
            if exc and exc["action"] == "cancelled":
                cur += timedelta(days=1)
                continue
            eff_date = date.fromisoformat(exc["moved_to_date"]) if (exc and exc.get("moved_to_date")) else cur
            if range_start <= eff_date <= range_end:
                occurrences.append(
                    RecurrenceOccurrence(
                        source_id=event["id"],
                        original_date=cur,
                        effective_date=eff_date,
                        title=(exc.get("override_title") if exc and exc.get("override_title") else event["title"]),
                        start_minute=(
                            exc["override_start_minute"]
                            if exc and exc.get("override_start_minute") is not None
                            else event.get("start_minute")
                        ),
                        end_minute=(
                            exc["override_end_minute"]
                            if exc and exc.get("override_end_minute") is not None
                            else event.get("end_minute")
                        ),
                        all_day=bool(event["all_day"]),
                        status="rescheduled" if exc and exc["action"] == "rescheduled" else "pending",
                        extra={
                            "location": event.get("location") or "",
                            "description": event.get("description") or "",
                            "priority": bool(event.get("priority", 0)),
                            "completed": bool(event.get("completed", 0)),
                            "origin_type": event.get("origin_type") or "calendar",
                        },
                    )
                )
            cur += timedelta(days=1)
        return occurrences, warnings

    if effective_end < start_date:
        return occurrences, warnings

    candidate_dates: list[date] = []
    if rule == "daily":
        cur = max(start_date, range_start)
        while cur <= effective_end:
            candidate_dates.append(cur)
            cur += timedelta(days=1)
    elif rule == "weekly":
        mask = int(event.get("weekdays_mask") or 0)
        cur = max(start_date, range_start)
        while cur <= effective_end:
            if mask_includes_date(mask, cur):
                candidate_dates.append(cur)
            cur += timedelta(days=1)
    elif rule == "monthly":
        target_day = int(event.get("month_day") or start_date.day)
        y, m = start_date.year, start_date.month
        while True:
            _, days_in_month = calendar.monthrange(y, m)
            month_first = date(y, m, 1)
            if month_first > effective_end:
                break
            if target_day > days_in_month:
                if date(y, m, days_in_month) >= max(start_date, range_start):
                    warnings.append(
                        f"Dia {target_day} não existe em {m:02d}/{y}; ocorrência mensal pulada."
                    )
            else:
                cand = date(y, m, target_day)
                if cand >= start_date and cand <= effective_end and cand >= range_start:
                    candidate_dates.append(cand)
            if m == 12:
                y, m = y + 1, 1
            else:
                m += 1

    # Também incluir exceções movidas para dentro da janela
    seen_orig = set(candidate_dates)
    for orig_d, exc in exceptions_by_orig_date.items():
        if exc["action"] == "rescheduled" and exc.get("moved_to_date"):
            moved = date.fromisoformat(exc["moved_to_date"])
            if range_start <= moved <= range_end and orig_d not in seen_orig:
                candidate_dates.append(orig_d)

    for orig_d in sorted(set(candidate_dates)):
        exc = exceptions_by_orig_date.get(orig_d)
        if exc and exc["action"] == "cancelled":
            continue
        eff_date = (
            date.fromisoformat(exc["moved_to_date"])
            if exc and exc["action"] == "rescheduled" and exc.get("moved_to_date")
            else orig_d
        )
        if not (range_start <= eff_date <= range_end):
            continue
        occurrences.append(
            RecurrenceOccurrence(
                source_id=event["id"],
                original_date=orig_d,
                effective_date=eff_date,
                title=(exc.get("override_title") if exc and exc.get("override_title") else event["title"]),
                start_minute=(
                    exc["override_start_minute"]
                    if exc and exc.get("override_start_minute") is not None
                    else event.get("start_minute")
                ),
                end_minute=(
                    exc["override_end_minute"]
                    if exc and exc.get("override_end_minute") is not None
                    else event.get("end_minute")
                ),
                all_day=bool(event["all_day"]),
                status="rescheduled" if exc and exc["action"] == "rescheduled" else "pending",
                extra={
                    "location": event.get("location") or "",
                    "description": event.get("description") or "",
                    "priority": bool(event.get("priority", 0)),
                    "completed": bool(event.get("completed", 0)),
                    "origin_type": event.get("origin_type") or "calendar",
                },
            )
        )

    return occurrences, warnings


def preview_monthly_recurrence_notes(start_date: date, month_day: int, count_months: int = 6) -> list[str]:
    """Gera prévia explicando quando um dia mensal inexistente é pulado (T23)."""
    notes: list[str] = []
    y, m = start_date.year, start_date.month
    for _ in range(count_months):
        _, dim = calendar.monthrange(y, m)
        if month_day > dim:
            notes.append(f"{m:02d}/{y}: dia {month_day} não existe — mês pulado.")
        else:
            cand = date(y, m, month_day)
            if cand >= start_date:
                notes.append(f"{cand.strftime('%d/%m/%Y')}: ocorrência prevista.")
        if m == 12:
            y, m = y + 1, 1
        else:
            m += 1
    return notes


def expand_routine_blocks(
    blocks: Iterable[dict],
    range_start: date,
    range_end: date,
    exceptions_by_block: dict[int, dict[date, dict]],
) -> list[RecurrenceOccurrence]:
    """Expande blocos recorrentes respeitando vigência e exceções por (block_id, original_date)."""
    out: list[RecurrenceOccurrence] = []
    for block in blocks:
        if block.get("paused") or block.get("deleted"):
            continue
        eff_from = date.fromisoformat(block["effective_from"])
        eff_until = date.fromisoformat(block["effective_until"]) if block.get("effective_until") else None
        b_exc = exceptions_by_block.get(block["id"], {})
        single_d = date.fromisoformat(block["single_date"]) if block.get("single_date") else None

        cur = max(range_start, eff_from)
        end = min(range_end, eff_until) if eff_until else range_end
        seen_orig: set[date] = set()
        if single_d is not None:
            if cur <= single_d <= end:
                seen_orig.add(single_d)
        else:
            while cur <= end:
                if mask_includes_date(int(block["weekdays_mask"]), cur):
                    seen_orig.add(cur)
                cur += timedelta(days=1)

        # Incluir ocorrências reagendadas de outra data que caem no intervalo
        for orig_d, exc in b_exc.items():
            if exc["action"] == "rescheduled" and exc.get("moved_to_date"):
                moved = date.fromisoformat(exc["moved_to_date"])
                if range_start <= moved <= range_end:
                    seen_orig.add(orig_d)

        for orig_d in sorted(seen_orig):
            exc = b_exc.get(orig_d)
            if exc and exc["action"] == "cancelled":
                eff_date = orig_d
                status = "cancelled"
            elif exc and exc["action"] == "skipped":
                eff_date = orig_d
                status = "skipped"
            elif exc and exc["action"] == "rescheduled" and exc.get("moved_to_date"):
                eff_date = date.fromisoformat(exc["moved_to_date"])
                status = "rescheduled"
            else:
                eff_date = orig_d
                status = "pending"

            if not (range_start <= eff_date <= range_end):
                continue

            start_min = (
                exc["override_start_minute"]
                if exc and exc.get("override_start_minute") is not None
                else block["start_minute"]
            )
            dur_min = (
                exc["override_duration_minutes"]
                if exc and exc.get("override_duration_minutes") is not None
                else block["duration_minutes"]
            )
            out.append(
                RecurrenceOccurrence(
                    source_id=block["id"],
                    original_date=orig_d,
                    effective_date=eff_date,
                    title=block["title"],
                    start_minute=start_min,
                    end_minute=(start_min + dur_min) if start_min is not None else None,
                    all_day=False,
                    status=status,
                    extra={
                        "area": block["area"],
                        "duration_minutes": dur_min,
                        "focus_minutes": block.get("focus_minutes") or dur_min,
                        "break_minutes": block.get("break_minutes") or 0,
                        "activity_id": block.get("activity_id"),
                        "default_detail": block.get("default_detail") or "",
                        "workout_template_id": block.get("workout_template_id"),
                        "workout_modality": block.get("workout_modality"),
                        "counts_as_study": bool(block.get("counts_as_study", 1)),
                    },
                )
            )
    return out
