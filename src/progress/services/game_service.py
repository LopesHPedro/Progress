"""Serviço de jogo: mapas em lote, XP auditável, nível, Evolução e selos automáticos I..V."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from progress.constants import (
    ACHIEVEMENT_DEFINITIONS,
    AREA_LABELS,
    BADGE_TIERS,
    CARDIO_MODALITIES,
    HEATMAP_AREAS,
    HEATMAP_DAYS,
    HEATMAP_WEEKS,
    NATIVE_AREAS,
    WORKOUT_MODALITY_LABELS,
)
from progress.domain.dates import format_date_br, format_minutes_hm, mask_includes_date, week_bounds_monday
from progress.domain.models import AreaProgress, LevelSummary, XPBreakdownItem
from progress.domain.progress_calc import (
    compute_badge_tier_progress,
    compute_consistency_and_streak,
    compute_level_summary,
    compute_other_habits_xp,
    compute_routine_compliance_score,
    compute_workout_weekly_compliance,
    evaluate_day_area,
    is_perfect_week,
)
from progress.services.body_service import BodyService
from progress.services.routine_service import RoutineService
from progress.storage.db import DatabaseManager
from progress.storage.repositories import (
    BodyRepository,
    DailyWorkoutRepository,
    GameRepository,
    HabitRepository,
    RoutineRepository,
    StudyRepository,
    WorkoutRepository,
)


class GameService:
    def __init__(self, db: DatabaseManager, routine: RoutineService, body: BodyService) -> None:
        self.db = db
        self.routine = routine
        self.body = body

    def _build_day_study_actual(
        self,
        d_iso: str,
        agg: dict[str, dict[str, int]],
        prefs: dict[str, Any],
    ) -> int:
        return max(0, agg["study_total"].get(d_iso, 0))

    def _compute_range_data(
        self,
        start_date: date,
        end_date: date,
        today: date | None = None,
    ) -> dict[str, Any]:
        t_day = today or self.routine.today()
        prefs = self.routine.get_preferences()
        s_mon, _ = week_bounds_monday(start_date)
        _, e_sun = week_bounds_monday(end_date)
        s_iso = start_date.isoformat()
        e_iso = end_date.isoformat()

        with self.db.read() as conn:
            agg = GameRepository.batch_daily_aggregates(conn, s_iso, e_iso)
            goals_rows = RoutineRepository.list_area_goals(conn)
            weekly_wk_goals = DailyWorkoutRepository.list_weekly_goals(conn)
            mark_rows = DailyWorkoutRepository.list_marks(conn, s_mon.isoformat(), e_sun.isoformat())
            blocks = RoutineRepository.list_blocks(conn, include_paused=False)
            block_exc = RoutineRepository.list_block_exceptions_for_range(conn, s_iso, e_iso)
            day_plan_states = RoutineRepository.list_day_plan_states_in_range(conn, s_iso, e_iso)
            day_overrides = RoutineRepository.list_block_day_overrides_in_range(conn, s_iso, e_iso)
            habits = HabitRepository.list_habits(conn)
            habit_goals = HabitRepository.list_habit_goals(conn)
            habit_logs = HabitRepository.list_habit_logs(conn, s_iso, e_iso)

        v5_since_str = str(prefs.get("v5_workout_model_since") or "1970-01-01")
        v5_since = date.fromisoformat(v5_since_str)

        marks_by_date: dict[date, set[str]] = {}
        for mr in mark_rows:
            marks_by_date.setdefault(date.fromisoformat(mr["local_date"]), set()).add(str(mr["modality"]))

        # Alocar XP determinístico semanal (até cal_target dias de Calistenia e card_target dias de Cardio)
        workout_xp_by_date: dict[date, int] = {}
        workout_weekly_goal_cache: dict[date, tuple[int, int, bool]] = {}
        cur_mon = s_mon
        while cur_mon <= e_sun:
            cal_t, card_t, w_enabled = self.routine.get_workout_weekly_goal_for_week(cur_mon, weekly_goals=weekly_wk_goals)
            workout_weekly_goal_cache[cur_mon] = (cal_t, card_t, w_enabled)
            if w_enabled and (cal_t > 0 or card_t > 0):
                cal_used = 0
                card_used = 0
                for off in range(7):
                    d_w = cur_mon + timedelta(days=off)
                    if d_w < v5_since or d_w > t_day:
                        continue
                    mods = marks_by_date.get(d_w) or set()
                    if not mods:
                        continue
                    has_cal = "calisthenics" in mods
                    has_card = any(m in CARDIO_MODALITIES for m in mods)
                    day_xp = 0
                    if cal_t > 0 and card_t > 0:
                        if has_cal and cal_used < cal_t:
                            day_xp += 10
                            cal_used += 1
                        if has_card and card_used < card_t:
                            day_xp += 10
                            card_used += 1
                    elif cal_t > 0 and has_cal and cal_used < cal_t:
                        day_xp += 20
                        cal_used += 1
                    elif card_t > 0 and has_card and card_used < card_t:
                        day_xp += 20
                        card_used += 1
                    workout_xp_by_date[d_w] = day_xp
            cur_mon += timedelta(days=7)

        # Pré-indexar hábitos personalizados não vinculados a áreas nativas
        standalone_habits = [h for h in habits if h.get("linked_area") is None]
        h_goals_by_id: dict[int, list[dict]] = {}
        for g in habit_goals:
            h_goals_by_id.setdefault(int(g["habit_id"]), []).append(g)

        h_logs_by_date_habit: dict[tuple[str, int], int] = {}
        for hl in habit_logs:
            key = (hl["local_date"], int(hl["habit_id"]))
            h_logs_by_date_habit[key] = h_logs_by_date_habit.get(key, 0) + int(hl["value"])

        days_map: dict[date, dict[str, AreaProgress]] = {}
        other_xp_by_date: dict[date, int] = {}
        daily_area_pairs: dict[date, list[tuple[int, int]]] = {}

        cur = start_date
        while cur <= end_date:
            d_iso = cur.isoformat()
            per_area: dict[str, AreaProgress] = {}
            pairs_today: list[tuple[int, int]] = []

            for area in NATIVE_AREAS:
                if area == "workout" and cur >= v5_since:
                    w_mon, _ = week_bounds_monday(cur)
                    cal_t, card_t, w_enabled = workout_weekly_goal_cache.get(w_mon, (0, 0, False))
                    has_wk_goal = bool(w_enabled and (cal_t > 0 or card_t > 0))
                    mods_d = marks_by_date.get(cur) or set()
                    actual_wk = 1 if mods_d else 0
                    if cur > t_day and actual_wk <= 0:
                        ap = AreaProgress("workout", cur, 0, 0, "marks", 0, "future", 0, 0.0)
                    elif not has_wk_goal:
                        st_wk = "extra" if actual_wk > 0 else "free"
                        ap = AreaProgress("workout", cur, actual_wk, 0, "marks", 0, st_wk, 0, 0.0)
                    else:
                        xp_wk = workout_xp_by_date.get(cur, 0)
                        ap = AreaProgress(
                            "workout",
                            cur,
                            actual_wk,
                            1,
                            "marks",
                            4 if actual_wk > 0 else 0,
                            "progress" if actual_wk > 0 else "zero",
                            xp_wk,
                            100.0 if actual_wk > 0 else 0.0,
                        )
                    per_area["workout"] = ap
                    continue

                goal_val, unit = self.routine.compute_goal_for_date(
                    area, cur, goals_rows, blocks, block_exc, prefs,
                    day_plan_states=day_plan_states,
                    day_overrides=day_overrides,
                )
                if area == "study":
                    actual_val = self._build_day_study_actual(d_iso, agg, prefs)
                elif area == "workout":
                    actual_val = agg["workout"].get(d_iso, 0)
                elif area == "hydration":
                    actual_val = agg["hydration"].get(d_iso, 0)
                elif area == "nutrition":
                    actual_val = agg["nutrition"].get(d_iso, 0)
                else:  # recovery
                    if prefs.get("recovery_criterion") == "sleep":
                        actual_val = agg["sleep_minutes"].get(d_iso, 0)
                    else:
                        actual_val = agg["rest_confirmed"].get(d_iso, 0)

                ap = evaluate_day_area(area, cur, actual_val, goal_val, unit, t_day)
                per_area[area] = ap
                if goal_val > 0:
                    pairs_today.append((actual_val, goal_val))

            # Outros hábitos (somente não vinculados a áreas nativas)
            other_pairs: list[tuple[int, int]] = []
            for h in standalone_habits:
                hid = int(h["id"])
                app_g = [
                    g for g in h_goals_by_id.get(hid, [])
                    if date.fromisoformat(g["effective_from"]) <= cur
                ]
                if not app_g:
                    continue
                latest_g = app_g[-1]
                if not mask_includes_date(int(latest_g["weekdays_mask"]), cur):
                    continue
                g_val = int(latest_g["target_value"])
                if g_val <= 0:
                    continue
                a_val = h_logs_by_date_habit.get((d_iso, hid), 0)
                other_pairs.append((a_val, g_val))
                pairs_today.append((a_val, g_val))

            other_xp_by_date[cur] = compute_other_habits_xp(other_pairs)
            days_map[cur] = per_area
            daily_area_pairs[cur] = pairs_today
            cur += timedelta(days=1)

        return {
            "days_map": days_map,
            "other_xp_by_date": other_xp_by_date,
            "daily_area_pairs": daily_area_pairs,
            "aggregates": agg,
            "marks_by_date": marks_by_date,
            "weekly_wk_goals": weekly_wk_goals,
            "v5_since": v5_since,
        }

    def get_dashboard_heatmaps(
        self,
        window_end_date: date | None = None,
        today: date | None = None,
    ) -> dict[str, Any]:
        """Retorna grade de 12 semanas x 7 dias (colunas = semanas seg..dom) para os 4 mapas."""
        t_day = today or self.routine.today()
        ref = window_end_date or t_day
        _, end_sunday = week_bounds_monday(ref)
        start_monday = end_sunday - timedelta(days=HEATMAP_WEEKS * HEATMAP_DAYS - 1)

        data = self._compute_range_data(start_monday, end_sunday, today=t_day)
        days_map = data["days_map"]
        agg = data["aggregates"]

        # Detalhes extras para tooltips (ex.: estudo por atividade, refeições do dia)
        with self.db.read() as conn:
            sessions = StudyRepository.list_sessions(conn, start_iso=start_monday.isoformat(), end_iso=end_sunday.isoformat())
            meals = conn.execute(
                "SELECT local_date, name FROM meal_logs WHERE local_date >= ? AND local_date <= ? ORDER BY id ASC",
                (start_monday.isoformat(), end_sunday.isoformat()),
            ).fetchall()
            mark_rows = DailyWorkoutRepository.list_marks(conn, start_monday.isoformat(), end_sunday.isoformat())
            legacy_workouts = conn.execute(
                "SELECT local_date, template_name_snapshot FROM workout_sessions WHERE status IN ('completed', 'partial') AND local_date >= ? AND local_date <= ?",
                (start_monday.isoformat(), end_sunday.isoformat()),
            ).fetchall()

        study_act_by_day: dict[str, dict[str, int]] = {}
        for s in sessions:
            act = s.get("activity_name") or "Estudo"
            d_s = s["local_date"]
            bucket = study_act_by_day.setdefault(d_s, {})
            bucket[act] = bucket.get(act, 0) + int(s["duration_minutes"])

        meals_by_day: dict[str, list[str]] = {}
        for m in meals:
            meals_by_day.setdefault(m["local_date"], []).append(m["name"])

        workouts_by_day: dict[str, list[str]] = {}
        for mr in mark_rows:
            lbl = WORKOUT_MODALITY_LABELS.get(str(mr["modality"]), str(mr["modality"]))
            workouts_by_day.setdefault(mr["local_date"], []).append(lbl)
        for w in legacy_workouts:
            if w["local_date"] not in workouts_by_day:
                workouts_by_day.setdefault(w["local_date"], []).append(w["template_name_snapshot"])

        grids: dict[str, list[list[AreaProgress]]] = {area: [] for area in HEATMAP_AREAS}
        for w_idx in range(HEATMAP_WEEKS):
            week_cols: dict[str, list[AreaProgress]] = {area: [] for area in HEATMAP_AREAS}
            for d_idx in range(HEATMAP_DAYS):
                cur = start_monday + timedelta(days=w_idx * HEATMAP_DAYS + d_idx)
                d_iso = cur.isoformat()
                for area in HEATMAP_AREAS:
                    ap = days_map[cur][area]
                    tooltip_extra = ""
                    if area == "study":
                        acts = study_act_by_day.get(d_iso, {})
                        if acts:
                            top_act = max(acts.items(), key=lambda kv: kv[1])
                            tooltip_extra = f"incluindo {format_minutes_hm(top_act[1])} de {top_act[0]}"
                    elif area == "workout":
                        w_list = workouts_by_day.get(d_iso, [])
                        if w_list:
                            tooltip_extra = ", ".join(w_list)
                    elif area == "nutrition":
                        m_list = meals_by_day.get(d_iso, [])
                        if m_list:
                            tooltip_extra = ", ".join(m_list)
                    ap_with_detail = AreaProgress(
                        area=ap.area,
                        local_date=ap.local_date,
                        actual=ap.actual,
                        goal=ap.goal,
                        unit=ap.unit,
                        level=ap.level,
                        state=ap.state,
                        xp=ap.xp,
                        percentage_exact=ap.percentage_exact,
                        detail_text=tooltip_extra,
                    )
                    week_cols[area].append(ap_with_detail)
            for area in HEATMAP_AREAS:
                grids[area].append(week_cols[area])

        return {
            "start_date": start_monday,
            "end_date": end_sunday,
            "grids": grids,
            "sleep_minutes": agg["sleep_minutes"],
            "rest_confirmed": agg["rest_confirmed"],
        }

    def compute_xp_and_level(self, today: date | None = None) -> tuple[LevelSummary, list[XPBreakdownItem]]:
        """Calcula XP total histórico a partir dos mesmos registros e metas vigentes."""
        t_day = today or self.routine.today()
        with self.db.read() as conn:
            earliest = GameRepository.find_earliest_activity_date(conn)
        if not earliest:
            return compute_level_summary(0), []

        start = min(earliest, t_day)
        data = self._compute_range_data(start, t_day, today=t_day)
        days_map = data["days_map"]
        other_xp_by_date = data["other_xp_by_date"]

        breakdown: list[XPBreakdownItem] = []
        total_xp = 0
        for d in sorted(days_map.keys(), reverse=True):
            per_area = days_map[d]
            for area in NATIVE_AREAS:
                ap = per_area[area]
                if ap.xp > 0:
                    total_xp += ap.xp
                    breakdown.append(
                        XPBreakdownItem(
                            local_date=d,
                            area=area,
                            area_label=AREA_LABELS[area],
                            actual=ap.actual,
                            goal=ap.goal,
                            unit=ap.unit,
                            xp=ap.xp,
                            reason=f"{ap.actual} de {ap.goal} ({ap.unit}) em {format_date_br(d)}",
                        )
                    )
            oxp = other_xp_by_date.get(d, 0)
            if oxp > 0:
                total_xp += oxp
                breakdown.append(
                    XPBreakdownItem(
                        local_date=d,
                        area="other",
                        area_label=AREA_LABELS["other"],
                        actual=oxp,
                        goal=20,
                        unit="XP",
                        xp=oxp,
                        reason=f"Média dos hábitos personalizados em {format_date_br(d)}",
                    )
                )

        return compute_level_summary(total_xp), breakdown

    def get_area_consistency(self, area: str, days_back: int = 30, today: date | None = None):
        t_day = today or self.routine.today()
        start = t_day - timedelta(days=days_back)
        data = self._compute_range_data(start, t_day, today=t_day)
        records = [
            (d, data["days_map"][d][area].actual, data["days_map"][d][area].goal)
            for d in sorted(data["days_map"].keys())
        ]
        return compute_consistency_and_streak(records, t_day)

    # --- Conquistas permanentes (reavaliadas quando registros mudam) ---
    def sync_and_get_achievements(self, today: date | None = None) -> dict[str, Any]:
        t_day = today or self.routine.today()
        with self.db.read() as conn:
            sessions = StudyRepository.list_sessions(conn)
            mark_days = conn.execute("SELECT COUNT(DISTINCT local_date) FROM daily_workout_marks").fetchone()[0]
            earliest = GameRepository.find_earliest_activity_date(conn)

        total_study_mins = sum(int(s["duration_minutes"]) for s in sessions)
        prog_mins = sum(
            int(s["duration_minutes"])
            for s in sessions
            if (s.get("activity_name") or "").lower() in ("programação", "fso", "full stack open")
        )
        total_workouts = int(mark_days or 0)

        perfect_weeks_count = 0
        first_perfect_week_date: str | None = None
        hydration_best_streak = 0

        if earliest:
            r_data = self._compute_range_data(min(earliest, t_day), t_day, today=t_day)
            # Checar semanas encerradas
            cur_mon, _ = week_bounds_monday(earliest)
            while cur_mon <= t_day:
                _, cur_sun = week_bounds_monday(cur_mon)
                if cur_sun < t_day and is_perfect_week(cur_mon, t_day, r_data["daily_area_pairs"]):
                    perfect_weeks_count += 1
                    if first_perfect_week_date is None:
                        first_perfect_week_date = cur_sun.isoformat()
                cur_mon += timedelta(days=7)

            hyd_records = [
                (d, r_data["days_map"][d]["hydration"].actual, r_data["days_map"][d]["hydration"].goal)
                for d in sorted(r_data["days_map"].keys())
            ]
            hyd_metrics = compute_consistency_and_streak(hyd_records, t_day)
            hydration_best_streak = hyd_metrics.best_streak

        metrics_map = {
            "activity_minutes": prog_mins,
            "perfect_weeks": perfect_weeks_count,
            "total_study_minutes": total_study_mins,
            "total_workouts": total_workouts,
            "hydration_streak": hydration_best_streak,
        }

        items: list[dict[str, Any]] = []
        with self.db.transaction() as conn:
            for adef in ACHIEVEMENT_DEFINITIONS:
                val = metrics_map.get(adef["metric"], 0)
                target = int(adef["target"])
                unlocked = val >= target
                badge_key = f"ach:{adef['key']}"
                earned_d = first_perfect_week_date if (adef["key"] == "first_perfect_week" and first_perfect_week_date) else t_day.isoformat()
                existing = conn.execute("SELECT id, earned_date FROM badges WHERE badge_key = ?", (badge_key,)).fetchone()
                if existing or unlocked:
                    keep_date = existing["earned_date"] if (existing and unlocked) else earned_d
                    GameRepository.upsert_badge(
                        conn,
                        badge_key=badge_key,
                        kind="achievement",
                        title=adef["title"],
                        description=adef["description"],
                        earned_date_iso=keep_date,
                        evidence_obj={"metric": adef["metric"], "value": val, "target": target},
                        revoked=not unlocked,
                    )
                items.append(
                    {
                        "key": adef["key"],
                        "title": adef["title"],
                        "description": adef["description"],
                        "value": val,
                        "target": target,
                        "unlocked": unlocked,
                    }
                )
            badges = GameRepository.list_badges(conn, include_revoked=False)

        next_milestone = next((it for it in items if not it["unlocked"]), None)
        return {
            "achievements": items,
            "next_milestone": next_milestone,
            "badges": badges,
        }

    # --- Evolução v5: Cumprimento da rotina (0..10), 4 quadrantes (Treinos semanal) e Selos I..V ---
    def get_evolution_report(
        self,
        start_date: date,
        end_date: date,
        include_today: bool = False,
        today: date | None = None,
    ) -> dict[str, Any]:
        t_day = today or self.routine.today()
        r_data = self._compute_range_data(start_date, end_date, today=t_day)
        days_map = r_data["days_map"]
        marks_by_date: dict[date, set[str]] = r_data["marks_by_date"]
        weekly_wk_goals: list[dict] = r_data["weekly_wk_goals"]
        v5_since: date = r_data["v5_since"]
        ordered_dates = sorted(d for d in days_map.keys() if d <= t_day)

        is_today_only = start_date == t_day and end_date == t_day
        eff_include = bool(include_today or is_today_only)

        # Avaliação padrão das 3 áreas diárias (study, hydration, nutrition) + histórico pré-v5 para workout
        non_wk_areas = ("study", "hydration", "nutrition")
        area_records = {
            area: [(d, days_map[d][area].actual, days_map[d][area].goal) for d in ordered_dates]
            for area in non_wk_areas
        }
        pre_v5_dates = [d for d in ordered_dates if d < v5_since]
        if pre_v5_dates:
            area_records["workout"] = [(d, days_map[d]["workout"].actual, days_map[d]["workout"].goal) for d in pre_v5_dates]

        compliance = compute_routine_compliance_score(area_records, t_day, include_today=eff_include)

        # Avaliação semanal v5 de Treinos
        wk_eval_start = max(start_date, v5_since)
        wk_comp = compute_workout_weekly_compliance(
            wk_eval_start,
            end_date,
            marks_by_date,
            lambda w_mon: self.routine.get_workout_weekly_goal_for_week(w_mon, weekly_goals=weekly_wk_goals),
            t_day,
            include_today=eff_include,
        )
        wk_chart = (
            wk_comp
            if wk_eval_start <= start_date
            else compute_workout_weekly_compliance(
                start_date,
                end_date,
                marks_by_date,
                lambda w_mon: self.routine.get_workout_weekly_goal_for_week(w_mon, weekly_goals=weekly_wk_goals),
                t_day,
                include_today=eff_include,
            )
        )
        # Fallback para períodos inteiramente anteriores à vigência v5 preservando nota histórica
        hist_wk_score = compliance["area_scores"].get("workout")
        if end_date < v5_since:
            wk_score = hist_wk_score
            wk_today_score = compliance["today_area_scores"].get("workout")
        elif wk_comp["score"] is not None:
            wk_score = wk_comp["score"]
            wk_today_score = wk_comp["today_score"]
        else:
            wk_score = hist_wk_score if pre_v5_dates else None
            wk_today_score = wk_comp["today_score"]

        compliance["area_scores"]["workout"] = wk_score
        compliance["today_area_scores"]["workout"] = wk_today_score
        all_area_scores = [compliance["area_scores"].get(a) for a in HEATMAP_AREAS]
        eval_vals = [v for v in all_area_scores if v is not None]
        compliance["evaluable_areas"] = len(eval_vals)
        compliance["overall"] = (sum(eval_vals) / len(eval_vals)) if eval_vals else None

        today_vals = [compliance["today_area_scores"].get(a) for a in HEATMAP_AREAS if compliance["today_area_scores"].get(a) is not None]
        compliance["today_overall"] = (sum(today_vals) / len(today_vals)) if today_vals else None
        compliance["has_only_today_data"] = bool(
            compliance["overall"] is None and compliance["today_overall"] is not None
        )

        s_iso = start_date.isoformat()
        e_iso = min(end_date, t_day).isoformat()
        with self.db.read() as conn:
            sessions = StudyRepository.list_sessions(conn, start_iso=s_iso, end_iso=e_iso)
            meals = BodyRepository.list_meals(conn, s_iso, e_iso)

        # Quadrante 1: Estudos (classificação por atividade + divisão diária para gráfico)
        by_activity: dict[str, int] = {}
        day_study_by_act: dict[str, dict[str, int]] = {}
        blocks_done_set: set[tuple[int, str]] = set()
        for s in sessions:
            if s["local_date"] == t_day.isoformat() and not eff_include:
                pass
            mins = int(s["duration_minutes"])
            a_name = s.get("activity_name") or "Sem atividade"
            day_act_b = day_study_by_act.setdefault(s["local_date"], {})
            day_act_b[a_name] = day_act_b.get(a_name, 0) + mins
            if s["local_date"] < t_day.isoformat() or eff_include:
                by_activity[a_name] = by_activity.get(a_name, 0) + mins
                if s.get("block_id") is not None:
                    blocks_done_set.add((int(s["block_id"]), s.get("block_occurrence_date") or s["local_date"]))

        study_eval_dates = [d for d in ordered_dates if d < t_day or eff_include]
        study_total_min = sum(days_map[d]["study"].actual for d in study_eval_dates)
        study_planned_min = sum(days_map[d]["study"].goal for d in study_eval_dates)

        # Quadrante 2: Treinos (marcações diárias Calistenia / Cardio)
        wk_eval_dates = [d for d in ordered_dates if d < t_day or eff_include]
        wk_cal_days = sum(1 for d in wk_eval_dates if "calisthenics" in (marks_by_date.get(d) or set()))
        wk_cardio_days = sum(
            1 for d in wk_eval_dates if any(m in CARDIO_MODALITIES for m in (marks_by_date.get(d) or set()))
        )
        wk_active_days = sum(1 for d in wk_eval_dates if bool(marks_by_date.get(d)))
        ref_mon, _ = week_bounds_monday(t_day)
        cur_cal_g, cur_card_g, cur_wk_enabled = self.routine.get_workout_weekly_goal_for_week(
            ref_mon, weekly_goals=weekly_wk_goals
        )
        cur_week_summary = next(
            (w for w in wk_chart["weeks"] if w["week_start"] == ref_mon),
            None,
        )
        # Calcular meta semanal da última semana do filtro caso seja período passado
        last_w = wk_chart["weeks"][-1] if wk_chart["weeks"] else None

        # Quadrante 3: Hidratação
        hyd_eval_dates = [d for d in ordered_dates if d < t_day or eff_include]
        hyd_avg_ml = (
            round(sum(days_map[d]["hydration"].actual for d in hyd_eval_dates) / len(hyd_eval_dates))
            if hyd_eval_dates
            else 0
        )
        hyd_days_met = sum(
            1 for d in hyd_eval_dates
            if days_map[d]["hydration"].goal > 0 and days_map[d]["hydration"].actual >= days_map[d]["hydration"].goal
        )

        # Quadrante 4: Alimentação
        nut_eval_dates = [d for d in ordered_dates if d < t_day or eff_include]
        nut_avg = (
            round(sum(days_map[d]["nutrition"].actual for d in nut_eval_dates) / len(nut_eval_dates), 1)
            if nut_eval_dates
            else 0.0
        )
        nut_complete_days = sum(
            1 for d in nut_eval_dates
            if days_map[d]["nutrition"].goal > 0 and days_map[d]["nutrition"].actual >= days_map[d]["nutrition"].goal
        )
        meal_freq: dict[str, int] = {}
        for m in meals:
            if m["local_date"] == t_day.isoformat() and not eff_include:
                continue
            mn = m["name"].strip()
            meal_freq[mn] = meal_freq.get(mn, 0) + 1

        def build_day_rows(area: str) -> list[dict[str, Any]]:
            rows: list[dict[str, Any]] = []
            for d in reversed(ordered_dates):
                ap = days_map[d][area]
                day_score = (10.0 * min(ap.actual / ap.goal, 1.0)) if ap.goal > 0 else None
                row_d: dict[str, Any] = {
                    "date": d,
                    "actual": ap.actual,
                    "goal": ap.goal,
                    "unit": ap.unit,
                    "state": ap.state,
                    "score": day_score,
                    "is_today": d == t_day,
                }
                if area == "study":
                    acts_d = day_study_by_act.get(d.isoformat(), {})
                    row_d["by_activity"] = sorted(acts_d.items(), key=lambda kv: -kv[1])
                elif area == "workout":
                    mods_d = sorted(marks_by_date.get(d) or set())
                    row_d["modalities"] = mods_d
                    row_d["modalities_labels"] = [WORKOUT_MODALITY_LABELS[m] for m in mods_d if m in WORKOUT_MODALITY_LABELS]
                    row_d["calisthenics"] = "calisthenics" in mods_d
                    row_d["cardio"] = any(m in CARDIO_MODALITIES for m in mods_d)
                rows.append(row_d)
            return rows

        quadrants = {
            "study": {
                "title": "Estudos",
                "score": compliance["area_scores"]["study"],
                "today_score": compliance["today_area_scores"]["study"],
                "effective_minutes": study_total_min,
                "planned_minutes": study_planned_min,
                "by_activity": sorted(by_activity.items(), key=lambda kv: -kv[1]),
                "blocks_with_focus": len(blocks_done_set),
                "day_rows": build_day_rows("study"),
            },
            "workout": {
                "title": "Treinos",
                "score": wk_score,
                "today_score": wk_today_score,
                "active_days": wk_active_days,
                "calisthenics_days": wk_cal_days,
                "cardio_days": wk_cardio_days,
                "calisthenics_goal": (last_w["calisthenics_goal"] if last_w else (cur_cal_g if cur_wk_enabled else 0)),
                "cardio_goal": (last_w["cardio_goal"] if last_w else (cur_card_g if cur_wk_enabled else 0)),
                "current_week": cur_week_summary,
                "evaluable_weeks": wk_comp["evaluable_weeks"],
                "is_partial": wk_comp["is_partial"],
                "weeks": wk_chart["weeks"],
                "day_rows": build_day_rows("workout"),
            },
            "hydration": {
                "title": "Hidratação",
                "score": compliance["area_scores"]["hydration"],
                "today_score": compliance["today_area_scores"]["hydration"],
                "daily_avg_ml": hyd_avg_ml,
                "days_met": hyd_days_met,
                "days_count": len(hyd_eval_dates),
                "day_rows": build_day_rows("hydration"),
            },
            "nutrition": {
                "title": "Alimentação",
                "score": compliance["area_scores"]["nutrition"],
                "today_score": compliance["today_area_scores"]["nutrition"],
                "avg_meals": nut_avg,
                "complete_days": nut_complete_days,
                "days_count": len(nut_eval_dates),
                "by_meal": sorted(meal_freq.items(), key=lambda kv: -kv[1]),
                "day_rows": build_day_rows("nutrition"),
            },
        }

        return {
            "start_date": start_date,
            "end_date": end_date,
            "today": t_day,
            "compliance": compliance,
            "quadrants": quadrants,
        }

    def evaluate_automatic_badges(self, today: date | None = None) -> list[dict[str, Any]]:
        """
        Avalia selos automáticos I..V (Início, Ritmo, Consistência, Dedicação, Persistência)
        sem conceder XP extra nem duplicar selos ao reiniciar.
        """
        t_day = today or self.routine.today()
        with self.db.read() as conn:
            study_sessions = sorted(
                StudyRepository.list_sessions(conn),
                key=lambda s: (s["local_date"], int(s["id"])),
            )
            earliest = GameRepository.find_earliest_activity_date(conn)

        hours_tiers = [(num, nm, hrs) for num, nm, hrs, _ in BADGE_TIERS]
        streak_tiers = [(num, nm, days) for num, nm, _, days in BADGE_TIERS]

        hour_tracks: list[tuple[str, str, list[tuple[str, float]]]] = []
        hour_tracks.append(
            (
                "hours:study_total",
                "Estudo total",
                [(s["local_date"], float(s["duration_minutes"])) for s in study_sessions],
            )
        )
        act_buckets: dict[tuple[int, str], list[tuple[str, float]]] = {}
        for s in study_sessions:
            if s.get("activity_id") is not None:
                a_name = s.get("activity_name") or f"Atividade #{s['activity_id']}"
                key = (int(s["activity_id"]), a_name)
                act_buckets.setdefault(key, []).append((s["local_date"], float(s["duration_minutes"])))
        for (aid, aname), items in sorted(act_buckets.items(), key=lambda kv: kv[0][1].lower()):
            hour_tracks.append((f"hours:act:{aid}", aname, items))

        results: list[dict[str, Any]] = []
        badge_writes: list[tuple[str, str, str, str, str, dict, bool]] = []

        # Avaliar trilhas de horas acumuladas
        for track_key, title, entries in hour_tracks:
            cum_mins: float = 0.0
            earned_dates: dict[str, str] = {}
            for d_iso, mins in entries:
                cum_mins += max(0.0, float(mins))
                for num, _nm, thr_h in hours_tiers:
                    if num not in earned_dates and cum_mins >= thr_h * 60:
                        earned_dates[num] = d_iso
            cur_hours = int(cum_mins // 60)
            prog = compute_badge_tier_progress(cur_hours, hours_tiers)
            highest = prog["highest"]
            nxt = prog["next"]

            for num, t_name, thr_h in hours_tiers:
                bkey = f"tier:{track_key}:{num}"
                unlocked = cur_hours >= thr_h
                badge_writes.append(
                    (
                        bkey,
                        "tier_hours",
                        f"{title} · {t_name} {num}",
                        f"{thr_h}h acumuladas em {title}",
                        earned_dates.get(num, t_day.isoformat()),
                        {"track": track_key, "hours": cur_hours, "threshold": thr_h},
                        not unlocked,
                    )
                )

            if cum_mins > 0 or highest or nxt:
                round_mins = int(round(cum_mins))
                exact_h_str = (
                    f"{cur_hours}h"
                    if round_mins % 60 == 0 and round_mins >= 60
                    else (format_minutes_hm(round_mins) if abs(cum_mins - round_mins) < 0.05 else f"{cum_mins:.1f} min".replace(".", ","))
                )
                if highest and nxt:
                    p_txt = f"{title} · {highest[1]} {highest[0]} · {exact_h_str} de {nxt[2]}h para {nxt[1]}"
                elif highest:
                    p_txt = f"{title} · {highest[1]} {highest[0]} · {exact_h_str} (marco máximo)"
                else:
                    p_txt = f"{title} · {exact_h_str} de {nxt[2]}h para {nxt[1]} {nxt[0]}" if nxt else title
                results.append(
                    {
                        "track_key": track_key,
                        "category": "hours",
                        "title": title,
                        "current_value": cur_hours,
                        "total_minutes": cum_mins,
                        "highest_tier": highest,
                        "highest_earned_date": earned_dates.get(highest[0]) if highest else None,
                        "next_tier": nxt,
                        "progress_text": p_txt,
                        "history_note": "",
                    }
                )

        # Avaliar trilhas de constância por área
        if earliest:
            r_data = self._compute_range_data(min(earliest, t_day), t_day, today=t_day)
            days_sorted = sorted(r_data["days_map"].keys())
        else:
            r_data = None
            days_sorted = []

        for area in HEATMAP_AREAS:
            records = (
                [(d, r_data["days_map"][d][area].actual, r_data["days_map"][d][area].goal) for d in days_sorted]
                if r_data
                else []
            )
            cm = compute_consistency_and_streak(records, t_day)
            earned_dates = {}
            run = 0
            for d, actual, goal in records:
                if d > t_day or goal <= 0:
                    continue
                if actual >= goal:
                    run += 1
                    for num, _nm, thr_d in streak_tiers:
                        if num not in earned_dates and run >= thr_d:
                            earned_dates[num] = d.isoformat()
                elif d < t_day:
                    run = 0

            prog = compute_badge_tier_progress(cm.best_streak, streak_tiers)
            highest = prog["highest"]
            nxt = prog["next"]

            for num, t_name, thr_d in streak_tiers:
                bkey = f"tier:streak:{area}:{num}"
                unlocked = cm.best_streak >= thr_d
                badge_writes.append(
                    (
                        bkey,
                        "tier_streak",
                        f"{AREA_LABELS[area]} · {t_name} {num}",
                        f"Sequência de {thr_d} dias planejados em {AREA_LABELS[area]}",
                        earned_dates.get(num, t_day.isoformat()),
                        {"area": area, "best_streak": cm.best_streak, "threshold": thr_d},
                        not unlocked,
                    )
                )

            a_title = f"Constância · {AREA_LABELS[area]}"
            if highest and nxt:
                p_txt = (
                    f"{a_title} · {highest[1]} {highest[0]} · seq. atual {cm.current_streak}d "
                    f"(recorde {cm.best_streak}d de {nxt[2]}d para {nxt[1]})"
                )
            elif highest:
                p_txt = f"{a_title} · {highest[1]} {highest[0]} · recorde {cm.best_streak}d"
            else:
                p_txt = (
                    f"{a_title} · seq. atual {cm.current_streak}d · "
                    f"{cm.best_streak}d de {nxt[2]}d para {nxt[1]} {nxt[0]}"
                    if nxt
                    else a_title
                )
            results.append(
                {
                    "track_key": f"streak:{area}",
                    "category": "streak",
                    "title": a_title,
                    "current_streak": cm.current_streak,
                    "best_streak": cm.best_streak,
                    "highest_tier": highest,
                    "highest_earned_date": earned_dates.get(highest[0]) if highest else None,
                    "next_tier": nxt,
                    "progress_text": p_txt,
                    "history_note": "Contagem usa dias planejados; folgas preservam a sequência.",
                }
            )

        with self.db.transaction() as conn:
            for bkey, kind, title, desc, ed_iso, ev_obj, revoked in badge_writes:
                existing = conn.execute("SELECT id, earned_date FROM badges WHERE badge_key = ?", (bkey,)).fetchone()
                if existing or not revoked:
                    keep_date = existing["earned_date"] if (existing and not revoked) else ed_iso
                    GameRepository.upsert_badge(
                        conn,
                        badge_key=bkey,
                        kind="achievement",
                        title=title,
                        description=desc,
                        earned_date_iso=keep_date,
                        evidence_obj={"badge_category": kind, **ev_obj},
                        revoked=revoked,
                    )
        return results
