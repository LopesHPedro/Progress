"""Serviço do Painel Hoje: lista cronológica, múltiplos registros por bloco, estados e ações rápidas."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from progress.constants import DEFAULT_MEAL_SLOTS
from progress.domain.dates import utc_now_iso
from progress.domain.recurrence import expand_calendar_event, expand_routine_blocks
from progress.domain.validation import validate_non_negative_int, validate_positive_int
from progress.services.body_service import BodyService
from progress.services.routine_service import RoutineService
from progress.services.study_service import StudyService
from progress.storage.db import DatabaseManager
from progress.storage.repositories import (
    ActivityRepository,
    BodyRepository,
    CalendarRepository,
    HabitRepository,
    RoutineRepository,
    StudyRepository,
)

_UNSET = object()


class TodayService:
    def __init__(
        self,
        db: DatabaseManager,
        routine: RoutineService,
        study: StudyService,
        body: BodyService,
    ) -> None:
        self.db = db
        self.routine = routine
        self.study = study
        self.body = body

    def get_day_overview(self, target_date: date) -> dict[str, Any]:
        today = self.routine.today()
        d_iso = target_date.isoformat()
        with self.db.read() as conn:
            blocks = RoutineRepository.list_blocks(conn, include_paused=False)
            b_exc = RoutineRepository.list_block_exceptions_for_range(conn, d_iso, d_iso)
            day_overrides = RoutineRepository.list_block_day_overrides_for_date(conn, d_iso)
            day_plan_state = RoutineRepository.get_day_plan_state(conn, d_iso)
            goals_rows = RoutineRepository.list_area_goals(conn)
            events = CalendarRepository.list_events(conn)
            e_exc = CalendarRepository.list_event_exceptions_for_range(conn, d_iso, d_iso)
            sessions = StudyRepository.list_sessions(conn, start_iso=d_iso, end_iso=d_iso)
            habits = HabitRepository.list_habits(conn)
            habit_goals = HabitRepository.list_habit_goals(conn)
            habit_logs = HabitRepository.list_habit_logs(conn, d_iso, d_iso)

        prefs = self.routine.get_preferences()
        sleep_goal_minutes = self.routine.get_sleep_goal_for_date(target_date)
        block_by_id = {int(b["id"]): b for b in blocks}
        day_overrides_by_key = {(d_iso, bid): ovr for bid, ovr in day_overrides.items()}
        day_plan_states = {d_iso: day_plan_state} if day_plan_state else {}
        customized = bool(day_plan_state and day_plan_state.get("study_plan_customized"))

        # Sessões agrupadas por (block_id, block_occurrence_date)
        logged_by_block: dict[tuple[int, str], int] = {}
        sessions_by_block: dict[tuple[int, str], list[dict]] = {}
        for s in sessions:
            if s.get("block_id") is not None:
                occ_d = s.get("block_occurrence_date") or s["local_date"]
                key = (int(s["block_id"]), occ_d)
                logged_by_block[key] = logged_by_block.get(key, 0) + int(s["duration_minutes"])
                sessions_by_block.setdefault(key, []).append(s)

        block_occs = expand_routine_blocks(blocks, target_date, target_date, b_exc)
        scheduled_items: list[dict] = []
        unscheduled_items: list[dict] = []
        completed_items: list[dict] = []
        study_blocks: list[dict] = []
        all_routine_study_blocks: list[dict] = []
        workout_blocks: list[dict] = []

        for occ in block_occs:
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
            if occ.status in ("skipped", "cancelled"):
                eff_status = occ.status
            elif done_min >= planned_min and planned_min > 0:
                eff_status = "completed"
            elif done_min > 0:
                eff_status = "in_progress"
            else:
                eff_status = occ.status

            if ovr is not None:
                eff_act_id = ovr.get("activity_id")
                eff_act_name = ovr.get("activity_name")
                eff_desc = ovr.get("custom_description") or ""
            else:
                eff_act_id = occ.extra.get("activity_id")
                eff_act_name = tpl_block.get("activity_name")
                eff_desc = (
                    (blk_sessions[0].get("subject") or "")
                    if blk_sessions
                    else (occ.extra.get("default_detail") or tpl_block.get("default_detail") or "")
                )

            if occ.extra["area"] == "study":
                if ovr and ovr.get("included_in_goal") is not None:
                    included_in_goal = bool(ovr["included_in_goal"])
                elif customized:
                    included_in_goal = False
                else:
                    included_in_goal = bool(tpl_block.get("counts_as_study", 1))
            else:
                included_in_goal = True

            item = {
                "kind": "block",
                "block_id": occ.source_id,
                "original_date": occ.original_date.isoformat(),
                "effective_date": occ.effective_date.isoformat(),
                "title": occ.title,
                "area": occ.extra["area"],
                "start_minute": occ.start_minute,
                "end_minute": (occ.start_minute + planned_min) if occ.start_minute is not None else None,
                "planned_minutes": planned_min,
                "focus_minutes": planned_min,
                "break_minutes": int(occ.extra.get("break_minutes") or 0),
                "logged_minutes": done_min,
                "remaining_minutes": remaining_min,
                "activity_id": eff_act_id,
                "activity_name": eff_act_name,
                "custom_description": eff_desc,
                "sessions": blk_sessions,
                "status": eff_status,
                "included_in_goal": included_in_goal,
                "out_of_plan": occ.extra["area"] == "study" and not included_in_goal and done_min > 0,
                "workout_template_id": occ.extra.get("workout_template_id"),
                "workout_modality": occ.extra.get("workout_modality"),
            }
            if occ.extra["area"] == "study" and eff_status != "cancelled":
                all_routine_study_blocks.append(item)
                if included_in_goal or done_min > 0:
                    study_blocks.append(item)
            elif occ.extra["area"] == "workout" and eff_status != "cancelled":
                workout_blocks.append(item)

            if eff_status in ("completed", "skipped", "cancelled"):
                completed_items.append(item)
            elif occ.start_minute is not None:
                scheduled_items.append(item)
            else:
                unscheduled_items.append(item)

        # Eventos do calendário (Compromissos do dia, sem duplicatas)
        day_activities: list[dict] = []
        seen_ev_keys: set[tuple[int, str]] = set()
        for ev in events:
            ev_occs, _ = expand_calendar_event(
                ev, target_date, target_date, e_exc.get(int(ev["id"]), {})
            )
            for occ in ev_occs:
                if occ.status == "cancelled":
                    continue
                ev_key = (int(occ.source_id), occ.original_date.isoformat())
                if ev_key in seen_ev_keys:
                    continue
                seen_ev_keys.add(ev_key)
                ev_item = {
                    "kind": "event",
                    "event_id": occ.source_id,
                    "original_date": occ.original_date.isoformat(),
                    "title": occ.title,
                    "description": occ.extra.get("description", ""),
                    "start_minute": occ.start_minute,
                    "end_minute": occ.end_minute,
                    "all_day": occ.all_day,
                    "location": occ.extra.get("location", ""),
                    "priority": bool(occ.extra.get("priority", False)),
                    "completed": bool(occ.extra.get("completed", False)),
                    "origin_type": occ.extra.get("origin_type") or "calendar",
                    "status": occ.status,
                }
                day_activities.append(ev_item)
                if occ.all_day or occ.start_minute is None:
                    unscheduled_items.append(ev_item)
                else:
                    scheduled_items.append(ev_item)

        day_activities.sort(
            key=lambda x: (
                0 if x["priority"] else 1,
                x["start_minute"] if x["start_minute"] is not None else 9999,
                x["title"],
            )
        )

        # Hábitos personalizados previstos hoje
        logs_by_habit: dict[int, int] = {}
        for hl in habit_logs:
            hid = int(hl["habit_id"])
            logs_by_habit[hid] = logs_by_habit.get(hid, 0) + int(hl["value"])
        custom_habits_view: list[dict] = []
        for h in habits:
            hid = int(h["id"])
            applicable_g = [
                g for g in habit_goals
                if int(g["habit_id"]) == hid and date.fromisoformat(g["effective_from"]) <= target_date
            ]
            goal_val = 0
            if applicable_g:
                latest_g = applicable_g[-1]
                from progress.domain.dates import mask_includes_date
                if mask_includes_date(int(latest_g["weekdays_mask"]), target_date):
                    goal_val = int(latest_g["target_value"])
            custom_habits_view.append(
                {
                    "id": hid,
                    "name": h["name"],
                    "unit": h["unit"],
                    "linked_area": h.get("linked_area"),
                    "goal": goal_val,
                    "actual": logs_by_habit.get(hid, 0),
                }
            )

        scheduled_items.sort(key=lambda x: (x.get("start_minute") or 0, x["title"]))

        water_logs = self.body.list_water(target_date, target_date)
        meal_logs = self.body.list_meals(target_date, target_date)
        sleep_logs = self.body.list_sleep(target_date, target_date)
        rest_logs = self.body.list_rest(target_date, target_date)
        workout_marks = self.body.get_workout_marks_for_date(target_date)
        workout_week_summary = self.body.get_workout_week_summary(target_date)

        study_actual = sum(int(s["duration_minutes"]) for s in sessions)
        study_planned = self.routine._compute_study_goal_for_date(
            target_date,
            blocks,
            b_exc,
            prefs,
            dps=day_plan_state,
            day_overrides=day_overrides_by_key,
        )
        hydration_goal_ml, _ = self.routine.compute_goal_for_date(
            "hydration", target_date, goals_rows, blocks, b_exc, prefs, day_plan_states, day_overrides_by_key
        )
        nutrition_goal, _ = self.routine.compute_goal_for_date(
            "nutrition", target_date, goals_rows, blocks, b_exc, prefs, day_plan_states, day_overrides_by_key
        )
        workout_goal, _ = self.routine.compute_goal_for_date(
            "workout", target_date, goals_rows, blocks, b_exc, prefs, day_plan_states, day_overrides_by_key
        )

        # Horários de refeições fixos configuráveis
        slots_cfg = prefs.get("meal_slots") or [
            {"key": k, "time": t, "name": n} for k, t, n in DEFAULT_MEAL_SLOTS
        ]
        matched_meal_ids: set[int] = set()
        meal_slots_state: list[dict] = []
        for slot in slots_cfg:
            s_key = str(slot["key"])
            s_name = str(slot["name"])
            found_log = None
            for m in meal_logs:
                mid = int(m["id"])
                if mid in matched_meal_ids:
                    continue
                if (m.get("meal_slot_key") or "") == s_key:
                    found_log = m
                    matched_meal_ids.add(mid)
                    break
            if found_log is None:
                for m in meal_logs:
                    mid = int(m["id"])
                    if mid in matched_meal_ids:
                        continue
                    if not m.get("meal_slot_key") and (m.get("name") or "").strip().lower() == s_name.strip().lower():
                        found_log = m
                        matched_meal_ids.add(mid)
                        break
            meal_slots_state.append(
                {
                    "key": s_key,
                    "time": str(slot.get("time") or ""),
                    "name": s_name,
                    "checked": found_log is not None,
                    "log": found_log,
                }
            )
        extra_meals = [m for m in meal_logs if int(m["id"]) not in matched_meal_ids]

        all_routine_study_blocks.sort(
            key=lambda x: (x.get("start_minute") if x.get("start_minute") is not None else 9999, x["title"])
        )
        study_blocks.sort(key=lambda x: (x.get("start_minute") if x.get("start_minute") is not None else 9999, x["title"]))
        workout_blocks.sort(key=lambda x: (x.get("start_minute") if x.get("start_minute") is not None else 9999, x["title"]))
        total_study_blocks = sum(1 for b in study_blocks if b["included_in_goal"])
        completed_study_blocks = sum(
            1 for b in study_blocks if b["included_in_goal"] and b["status"] == "completed"
        )
        progress_pct = (
            min(100, int(round((study_actual * 100.0) / study_planned)))
            if study_planned > 0
            else (100 if study_actual > 0 else 0)
        )
        act_totals: dict[tuple[int | None, str], int] = {}
        for s in sessions:
            a_key = (s.get("activity_id"), s.get("activity_name") or "Sem atividade")
            act_totals[a_key] = act_totals.get(a_key, 0) + int(s["duration_minutes"])
        by_activity = [
            {"activity_id": ak[0], "activity_name": ak[1], "minutes": mins}
            for ak, mins in sorted(act_totals.items(), key=lambda kv: (-kv[1], kv[0][1]))
        ]

        return {
            "date": d_iso,
            "is_today": target_date == today,
            "is_future": target_date > today,
            "can_realize": target_date <= today,
            "day_plan_state": day_plan_state,
            "scheduled": scheduled_items,
            "unscheduled": unscheduled_items,
            "day_activities": day_activities,
            "completed": completed_items,
            "study_blocks": study_blocks,
            "all_routine_study_blocks": all_routine_study_blocks,
            "workout_blocks": workout_blocks,
            "daily_study_summary": {
                "completed_blocks": completed_study_blocks,
                "total_blocks": total_study_blocks,
                "effective_minutes": study_actual,
                "planned_focus_minutes": study_planned,
                "progress_percent": progress_pct,
                "by_activity": by_activity,
            },
            "study_sessions": sessions,
            "study_actual_minutes": study_actual,
            "study_planned_minutes": study_planned,
            "water_logs": water_logs,
            "water_total_ml": sum(int(w["amount_ml"]) for w in water_logs),
            "hydration_goal_ml": hydration_goal_ml,
            "meal_logs": meal_logs,
            "meal_slots": meal_slots_state,
            "extra_meals": extra_meals,
            "nutrition_goal": nutrition_goal,
            "sleep_logs": sleep_logs,
            "sleep_total_minutes": sum(int(s["duration_minutes"]) for s in sleep_logs),
            "sleep_goal_minutes": sleep_goal_minutes,
            "rest_logs": rest_logs,
            "workout_marks": sorted(workout_marks),
            "workout_week_summary": workout_week_summary,
            "workout_goal": workout_goal,
            "custom_habits": custom_habits_view,
        }

    def apply_day_study_plan(
        self,
        target_date: date,
        selected_block_ids: list[int],
        focus_minutes_by_block: dict[int, int] | None = None,
    ) -> None:
        """Personaliza quais blocos da Rotina entram na meta de estudo apenas nesta data."""
        d_iso = target_date.isoformat()
        selected = {int(bid) for bid in selected_block_ids}
        focus_map = focus_minutes_by_block or {}
        with self.db.transaction() as conn:
            blocks = RoutineRepository.list_blocks(conn, include_paused=False)
            b_exc = RoutineRepository.list_block_exceptions_for_range(conn, d_iso, d_iso)
            existing_ovrs = RoutineRepository.list_block_day_overrides_for_date(conn, d_iso)
            occs = expand_routine_blocks(blocks, target_date, target_date, b_exc)
            block_by_id = {int(b["id"]): b for b in blocks}

            RoutineRepository.upsert_day_plan_state(
                conn, d_iso, {"study_plan_customized": 1}
            )
            now_utc = utc_now_iso()
            for occ in occs:
                if occ.extra["area"] != "study" or occ.status == "cancelled":
                    continue
                bid = occ.source_id
                tpl = block_by_id.get(bid, {})
                prev = existing_ovrs.get(bid)
                if prev is not None:
                    a_id = prev.get("activity_id")
                    desc = prev.get("custom_description") or ""
                else:
                    a_id = tpl.get("activity_id")
                    desc = tpl.get("default_detail") or ""
                ovr_focus = focus_map.get(bid)
                if ovr_focus is not None:
                    ovr_focus = validate_positive_int(int(ovr_focus), "Minutos de foco do bloco")
                RoutineRepository.upsert_block_day_override(
                    conn,
                    block_id=bid,
                    occurrence_date_iso=d_iso,
                    project_id=None,
                    task_id=None,
                    activity_id=a_id,
                    custom_description=desc,
                    updated_at_utc=now_utc,
                    included_in_goal=(bid in selected),
                    override_focus_minutes=ovr_focus,
                )

    def set_day_area_goal_override(
        self,
        target_date: date,
        hydration_goal_ml: Any = _UNSET,
        nutrition_goal: Any = _UNSET,
        workout_goal: Any = _UNSET,
        sleep_goal_minutes: Any = _UNSET,
    ) -> None:
        """Define sobrescrita pontual de meta somente para esta data."""
        fields: dict[str, Any] = {}
        if hydration_goal_ml is not _UNSET:
            fields["hydration_goal_ml"] = (
                validate_non_negative_int(int(hydration_goal_ml), "Meta de água do dia")
                if hydration_goal_ml is not None
                else None
            )
        if nutrition_goal is not _UNSET:
            fields["nutrition_goal"] = (
                validate_non_negative_int(int(nutrition_goal), "Meta de refeições do dia")
                if nutrition_goal is not None
                else None
            )
        if workout_goal is not _UNSET:
            fields["workout_goal"] = (
                validate_non_negative_int(int(workout_goal), "Meta de treino do dia")
                if workout_goal is not None
                else None
            )
        if sleep_goal_minutes is not _UNSET:
            fields["sleep_goal_minutes"] = (
                validate_non_negative_int(int(sleep_goal_minutes), "Meta de sono do dia")
                if sleep_goal_minutes is not None
                else None
            )
        if not fields:
            return
        with self.db.transaction() as conn:
            RoutineRepository.upsert_day_plan_state(conn, target_date.isoformat(), fields)

    def toggle_meal_slot(
        self,
        target_date: date,
        slot_key: str,
        slot_name: str,
        checked: bool,
        description: str = "",
    ) -> int | None:
        """Marca ou desmarca um horário fixo de refeição na data."""
        d_iso = target_date.isoformat()
        with self.db.transaction() as conn:
            meals = BodyRepository.list_meals(conn, d_iso, d_iso)
            matches = [
                m
                for m in meals
                if (m.get("meal_slot_key") or "") == slot_key
                or (not m.get("meal_slot_key") and (m.get("name") or "").strip().lower() == slot_name.strip().lower())
            ]
            if checked:
                if matches:
                    return int(matches[0]["id"])
                return BodyRepository.add_meal(
                    conn,
                    d_iso,
                    slot_name,
                    description.strip(),
                    utc_now_iso(),
                    self.routine.timezone_name(),
                    meal_slot_key=slot_key,
                )
            for m in matches:
                BodyRepository.delete_meal(conn, int(m["id"]))
            return None

    def set_block_day_classification(
        self,
        block_id: int,
        occurrence_date: date,
        project_id: int | None = None,
        task_id: int | None = None,
        activity_id: int | None = None,
        custom_description: str = "",
        sync_existing_sessions: bool = True,
    ) -> int:
        """
        Define atividade e detalhe de um bloco somente para esta data.
        Não altera o modelo recorrente em routine_blocks nem registros de outros dias.
        Se sync_existing_sessions=True, reclassifica sessões concluídas desta ocorrência sem duplicar tempo.
        """
        occ_iso = occurrence_date.isoformat()
        clean_desc = custom_description.strip()
        now_utc = utc_now_iso()
        updated_sessions = 0
        with self.db.transaction() as conn:
            ActivityRepository.touch_usage(conn, activity_id, now_utc)
            RoutineRepository.upsert_block_day_override(
                conn,
                block_id=block_id,
                occurrence_date_iso=occ_iso,
                project_id=None,
                task_id=None,
                activity_id=activity_id,
                custom_description=clean_desc,
                updated_at_utc=now_utc,
            )
            if sync_existing_sessions:
                updated_sessions = StudyRepository.update_block_occurrence_sessions_classification(
                    conn,
                    block_id=block_id,
                    occurrence_date_iso=occ_iso,
                    project_id=None,
                    task_id=None,
                    activity_id=activity_id,
                    subject=clean_desc,
                )
        return updated_sessions

    def record_block_part(
        self,
        block_id: int,
        occurrence_date: date,
        duration_minutes: int,
        project_id: int | None,
        activity_id: int | None,
        subject: str = "",
        task_id: int | None = None,
        idempotency_key: str | None = None,
    ) -> int:
        """Registra uma parte ou conclusão de um bloco (T04, T05, T22)."""
        return self.study.record_session(
            local_date=occurrence_date,
            duration_minutes=duration_minutes,
            project_id=project_id,
            activity_id=activity_id,
            subject=subject,
            block_id=block_id,
            block_occurrence_date=occurrence_date,
            task_id=task_id,
            idempotency_key=idempotency_key,
        )

    def skip_block_occurrence(self, block_id: int, original_date: date) -> None:
        """Pular preserva a meta do dia."""
        with self.db.transaction() as conn:
            RoutineRepository.upsert_block_exception(
                conn, block_id, original_date.isoformat(), "skipped"
            )

    def cancel_block_occurrence(self, block_id: int, original_date: date) -> None:
        """Cancelar o planejamento ajusta a meta daquela data mantendo registros existentes."""
        with self.db.transaction() as conn:
            RoutineRepository.upsert_block_exception(
                conn, block_id, original_date.isoformat(), "cancelled"
            )

    def reschedule_block_occurrence(
        self,
        block_id: int,
        original_date: date,
        new_date: date,
        move_only_remaining_balance: bool = False,
        new_start_minute: int | None = None,
    ) -> None:
        """
        Reagenda ocorrência de bloco para outra data sem alterar as demais ocorrências (T07).
        Se já iniciada e move_only_remaining_balance=True, ajusta a duração movida para o saldo.
        """
        with self.db.transaction() as conn:
            block = RoutineRepository.get_block(conn, block_id)
            if not block:
                raise ValueError("Bloco não encontrado.")
            override_dur = None
            if move_only_remaining_balance:
                sessions = StudyRepository.list_sessions(
                    conn, start_iso=original_date.isoformat(), end_iso=original_date.isoformat()
                )
                logged = sum(
                    int(s["duration_minutes"])
                    for s in sessions
                    if s.get("block_id") == block_id
                    and (s.get("block_occurrence_date") or s["local_date"]) == original_date.isoformat()
                )
                remaining = max(1, int(block["duration_minutes"]) - logged)
                override_dur = remaining

            RoutineRepository.upsert_block_exception(
                conn,
                block_id,
                original_date.isoformat(),
                "rescheduled",
                moved_to_date_iso=new_date.isoformat(),
                override_start_minute=new_start_minute,
                override_duration_minutes=override_dur,
            )

    def log_custom_habit(
        self,
        habit_id: int,
        value: int,
        local_date: date | None = None,
        idempotency_key: str | None = None,
    ) -> int:
        val = validate_positive_int(value, "Valor do hábito")
        d = (local_date or self.routine.today()).isoformat()
        with self.db.transaction() as conn:
            return HabitRepository.add_habit_log(
                conn, habit_id, d, val, utc_now_iso(), self.routine.timezone_name(), idempotency_key
            )

    def delete_custom_habit_log(self, log_id: int) -> None:
        with self.db.transaction() as conn:
            HabitRepository.delete_habit_log(conn, log_id)
