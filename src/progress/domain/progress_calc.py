"""Cálculos puros de progresso, mapas, XP, nível, consistência, sequência e semana perfeita."""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction
from typing import Callable, Mapping, Sequence

from progress.constants import (
    CARDIO_MODALITIES,
    HEATMAP_TIER1_MAX_PCT,
    HEATMAP_TIER2_MAX_PCT,
    HEATMAP_TIER3_MAX_PCT,
    MAX_DAILY_AREA_XP,
    STARTING_LEVEL,
    XP_PER_LEVEL,
)
from progress.domain.dates import week_bounds_monday
from progress.domain.models import AreaProgress, ConsistencyMetrics, LevelSummary


def compute_heatmap_level(actual: int, goal: int) -> int:
    """
    Calcula nível 0..4 por quartos completos antes de arredondar para exibição:
    - < 25% -> 0 (cinza; ponto discreto exibido se actual > 0)
    - 25% a < 50% -> 1
    - 50% a < 75% -> 2
    - 75% a < 100% -> 3
    - >= 100% -> 4
    """
    if goal <= 0 or actual <= 0:
        return 0
    if actual * 4 < goal:
        return 0
    if actual * 4 < 2 * goal:
        return 1
    if actual * 4 < 3 * goal:
        return 2
    if actual < goal:
        return 3
    return 4


def compute_area_xp(actual: int, goal: int) -> int:
    """XP diário por área: piso(20 * min(realizado / meta, 1)). Meta <= 0 gera 0."""
    if goal <= 0 or actual <= 0:
        return 0
    capped = min(actual, goal)
    return (MAX_DAILY_AREA_XP * capped) // goal


def compute_other_habits_xp(habit_pairs: Sequence[tuple[int, int]]) -> int:
    """Média das frações limitadas a 1 dos hábitos personalizados previstos no dia."""
    active = [(a, g) for a, g in habit_pairs if g > 0]
    if not active:
        return 0
    total_frac = sum(Fraction(min(max(a, 0), g), g) for a, g in active)
    avg = total_frac / len(active)
    return int(avg * MAX_DAILY_AREA_XP)


def evaluate_day_area(
    area: str,
    local_date: date,
    actual: int,
    goal: int,
    unit: str,
    today: date,
    detail_text: str = "",
) -> AreaProgress:
    if local_date > today and actual <= 0:
        return AreaProgress(
            area=area,
            local_date=local_date,
            actual=actual,
            goal=goal,
            unit=unit,
            level=0,
            state="future",
            xp=0,
            percentage_exact=0.0,
            detail_text=detail_text,
        )
    if goal <= 0:
        state = "extra" if actual > 0 else "free"
        return AreaProgress(
            area=area,
            local_date=local_date,
            actual=actual,
            goal=0,
            unit=unit,
            level=0,
            state=state,
            xp=0,
            percentage_exact=0.0,
            detail_text=detail_text,
        )
    level = compute_heatmap_level(actual, goal)
    xp = compute_area_xp(actual, goal)
    pct = (actual * 100.0) / goal
    state = "progress" if actual > 0 else "zero"
    return AreaProgress(
        area=area,
        local_date=local_date,
        actual=actual,
        goal=goal,
        unit=unit,
        level=level,
        state=state,
        xp=xp,
        percentage_exact=pct,
        detail_text=detail_text,
    )


def compute_level_summary(total_xp: int) -> LevelSummary:
    safe_xp = max(0, int(total_xp))
    level = STARTING_LEVEL + (safe_xp // XP_PER_LEVEL)
    remainder = safe_xp % XP_PER_LEVEL
    remaining = XP_PER_LEVEL - remainder
    return LevelSummary(
        total_xp=safe_xp,
        level=level,
        xp_in_level=remainder,
        xp_for_next_level=XP_PER_LEVEL,
        xp_remaining=remaining,
    )


def compute_consistency_and_streak(
    day_records: Sequence[tuple[date, int, int]],
    today: date,
) -> ConsistencyMetrics:
    """
    Calcula consistência e sequência a partir de (data, actual, goal).
    - Consistência usa apenas dias previstos encerrados (d < today e goal > 0).
    - Hoje é reportado separadamente.
    - Folgas (goal <= 0) preservam a sequência sem contar no denominador.
    """
    ordered = sorted(day_records, key=lambda x: x[0])
    closed_planned = [(d, a, g) for d, a, g in ordered if d < today and g > 0]
    completed_closed = sum(1 for _, a, g in closed_planned if a >= g)

    if not closed_planned:
        rate_percent = None
        label = "Sem dias previstos"
    else:
        rate_percent = (completed_closed * 100.0) / len(closed_planned)
        label = f"{rate_percent:.0f}% ({completed_closed}/{len(closed_planned)})"

    best_streak = 0
    running = 0
    for d, a, g in ordered:
        if d >= today:
            continue
        if g <= 0:
            continue  # Folga preserva sequência
        if a >= g:
            running += 1
            if running > best_streak:
                best_streak = running
        else:
            running = 0

    current_streak = running
    today_entry = next(((a, g) for d, a, g in ordered if d == today), (0, 0))
    t_actual, t_goal = today_entry
    if t_goal > 0:
        if t_actual >= t_goal:
            current_streak += 1
            best_streak = max(best_streak, current_streak)
            today_status = "met"
        else:
            today_status = "pending"
    else:
        today_status = "extra" if t_actual > 0 else "free"

    return ConsistencyMetrics(
        completed_days=completed_closed,
        planned_closed_days=len(closed_planned),
        rate_percent=rate_percent,
        label=label,
        current_streak=current_streak,
        best_streak=best_streak,
        today_status=today_status,
    )


def is_perfect_week(
    week_monday: date,
    today: date,
    daily_area_pairs: Mapping[date, Sequence[tuple[int, int]]],
) -> bool:
    """
    Semana perfeita exige:
    1) Semana já encerrada (domingo < today).
    2) Pelo menos uma meta prevista (> 0) na semana.
    3) Todas as metas previstas na semana cumpridas (actual >= goal).
    """
    _, week_sunday = week_bounds_monday(week_monday)
    if week_sunday >= today:
        return False

    planned_count = 0
    for offset in range(7):
        d = week_monday + timedelta(days=offset)
        for actual, goal in daily_area_pairs.get(d, ()):
            if goal > 0:
                planned_count += 1
                if actual < goal:
                    return False
    return planned_count > 0


def compute_routine_compliance_score(
    area_daily_records: Mapping[str, Sequence[tuple[date, int, int]]],
    today: date,
    include_today: bool = False,
) -> dict:
    """
    Calcula o indicador 'Cumprimento da rotina' (0..10):
    1) Para cada área e dia com meta positiva: nota = 10 * min(realizado / meta, 1).
    2) Ignora datas futuras e dias sem meta (goal <= 0).
    3) Por padrão consolida até ontem (d < today); se include_today=True, inclui hoje como Parcial.
    4) Retorna média simples das áreas avaliáveis e o detalhamento de hoje separado.
    """
    area_scores: dict[str, float | None] = {}
    area_counts: dict[str, int] = {}
    today_area_scores: dict[str, float | None] = {}

    for area, records in area_daily_records.items():
        vals: list[float] = []
        today_val: float | None = None
        for d, actual, goal in records:
            if d > today or goal <= 0:
                continue
            day_score = 10.0 * min(max(0, actual) / goal, 1.0)
            if d == today:
                today_val = day_score
                if not include_today:
                    continue
            vals.append(day_score)
        area_scores[area] = (sum(vals) / len(vals)) if vals else None
        area_counts[area] = len(vals)
        today_area_scores[area] = today_val

    evaluable = [s for s in area_scores.values() if s is not None]
    overall = (sum(evaluable) / len(evaluable)) if evaluable else None

    today_eval = [s for s in today_area_scores.values() if s is not None]
    today_overall = (sum(today_eval) / len(today_eval)) if today_eval else None

    return {
        "overall": overall,
        "evaluable_areas": len(evaluable),
        "area_scores": area_scores,
        "area_counts": area_counts,
        "is_partial": include_today,
        "today_overall": today_overall,
        "today_area_scores": today_area_scores,
    }


def compute_badge_tier_progress(
    current_value: int,
    tiers: Sequence[tuple[str, str, int]],
) -> dict:
    """
    Recebe lista ordenada de (numeral, nome, threshold) e retorna todos os patamares
    alcançados e o próximo patamar a conquistar.
    """
    unlocked: list[tuple[str, str, int]] = []
    next_tier: tuple[str, str, int] | None = None
    for numeral, name, threshold in tiers:
        if current_value >= threshold:
            unlocked.append((numeral, name, threshold))
        elif next_tier is None:
            next_tier = (numeral, name, threshold)
    return {
        "current_value": current_value,
        "unlocked": unlocked,
        "highest": unlocked[-1] if unlocked else None,
        "next": next_tier,
    }


def compute_workout_week_progress(
    marks_by_date: Mapping[date, set[str]],
    week_monday: date,
    max_date: date | None = None,
) -> dict:
    """
    Conta na semana (segunda a domingo) quantos dias tiveram Calistenia e quantos
    tiveram Cardio (corrida, corda ou bike), sem contar dois cardios no mesmo dia nem
    duplicar o dia ativo quando Calistenia e Cardio ocorrem juntos.
    """
    cal_days = 0
    cardio_days = 0
    active_days = 0
    for offset in range(7):
        d = week_monday + timedelta(days=offset)
        if max_date is not None and d > max_date:
            continue
        mods = marks_by_date.get(d) or set()
        if not mods:
            continue
        active_days += 1
        if "calisthenics" in mods:
            cal_days += 1
        if any(m in CARDIO_MODALITIES for m in mods):
            cardio_days += 1
    return {
        "week_start": week_monday,
        "week_end": week_monday + timedelta(days=6),
        "calisthenics_days": cal_days,
        "cardio_days": cardio_days,
        "active_days": active_days,
    }


def compute_workout_weekly_compliance(
    start_date: date,
    end_date: date,
    marks_by_date: Mapping[date, set[str]],
    weekly_goals_fn: Callable[[date], tuple[int, int, bool]],
    today: date,
    include_today: bool = False,
) -> dict:
    """
    Avalia o cumprimento semanal de Treinos no período [start_date, end_date]:
    - Calistenia até 5,0 pts (proporcional aos dias cumpridos até cal_target).
    - Cardio até 5,0 pts (proporcional aos dias cumpridos até cardio_target).
    - Excesso numa categoria nunca compensa a outra.
    - Semanas cortadas pelo filtro ou futuras não são punidas como falha.
    - Semana em andamento é incluída como parcial se include_today=True e o período
      cobrir desde a segunda-feira da semana.
    """
    eff_end = min(end_date, today if include_today else (today - timedelta(days=1)))
    if start_date > min(end_date, today):
        return {
            "score": None,
            "today_score": None,
            "is_partial": False,
            "evaluable_weeks": 0,
            "weeks": [],
            "calisthenics_days": 0,
            "cardio_days": 0,
            "active_days": 0,
        }

    first_mon, _ = week_bounds_monday(start_date)
    last_bound = min(end_date, today)
    last_mon, _ = week_bounds_monday(last_bound)

    weeks_out: list[dict] = []
    evaluable_scores: list[float] = []
    partial_present = False
    today_week_score: float | None = None

    total_cal_obs = 0
    total_cardio_obs = 0
    total_active_obs = 0

    cur_mon = first_mon
    while cur_mon <= last_mon:
        cur_sun = cur_mon + timedelta(days=6)
        cal_t, card_t, enabled = weekly_goals_fn(cur_mon)

        # Dias observados dentro do recorte [start_date, last_bound]
        obs_cal = 0
        obs_cardio = 0
        obs_active = 0
        days_list: list[dict] = []
        for off in range(7):
            d = cur_mon + timedelta(days=off)
            in_filter = start_date <= d <= last_bound
            mods = set(marks_by_date.get(d) or set())
            has_cal = "calisthenics" in mods
            has_card = any(m in CARDIO_MODALITIES for m in mods)
            is_today_d = d == today
            count_in_obs = in_filter and (d < today or (is_today_d and include_today))
            if count_in_obs:
                if mods:
                    obs_active += 1
                if has_cal:
                    obs_cal += 1
                if has_card:
                    obs_cardio += 1
            days_list.append(
                {
                    "date": d,
                    "in_filter": in_filter,
                    "is_today": is_today_d,
                    "is_future": d > today,
                    "calisthenics": has_cal,
                    "cardio": has_card,
                    "modalities": sorted(mods),
                }
            )

        total_cal_obs += obs_cal
        total_cardio_obs += obs_cardio
        total_active_obs += obs_active

        cut_start = cur_mon < start_date
        cut_end_past = end_date < cur_sun and cur_sun < today
        is_current_week = cur_mon <= today <= cur_sun
        covers_from_mon = not cut_start
        has_goal = bool(enabled and (cal_t > 0 or card_t > 0))

        week_score: float | None = None
        eval_state = "no_goal"
        is_partial_week = False

        if not has_goal:
            eval_state = "no_goal"
        elif cut_start or cut_end_past:
            eval_state = "cut"
        elif is_current_week:
            if include_today and covers_from_mon:
                is_partial_week = True
                partial_present = True
                eval_state = "partial"
            else:
                eval_state = "in_progress"
        elif cur_sun < today and not cut_start and not cut_end_past:
            eval_state = "complete"
        else:
            eval_state = "in_progress"

        # Calcular nota da semana completa/parcial quando avaliável (e nota separada se semana atual completa desde seg)
        def _calc_score(c_d: int, k_d: int) -> float | None:
            if not has_goal:
                return None
            if cal_t > 0 and card_t > 0:
                p_cal = 5.0 * min(c_d / cal_t, 1.0)
                p_card = 5.0 * min(k_d / card_t, 1.0)
                return p_cal + p_card
            if cal_t > 0:
                return 10.0 * min(c_d / cal_t, 1.0)
            return 10.0 * min(k_d / card_t, 1.0)

        if eval_state in ("complete", "partial"):
            week_score = _calc_score(obs_cal, obs_cardio)
            if week_score is not None:
                evaluable_scores.append(week_score)
        elif is_current_week and has_goal and covers_from_mon:
            # Calcular projeção da semana atual incluindo hoje para referência separada
            cur_cal = 0
            cur_card = 0
            for off in range(7):
                d = cur_mon + timedelta(days=off)
                if start_date <= d <= today:
                    ms = marks_by_date.get(d) or set()
                    if "calisthenics" in ms:
                        cur_cal += 1
                    if any(m in CARDIO_MODALITIES for m in ms):
                        cur_card += 1
            today_week_score = _calc_score(cur_cal, cur_card)

        weeks_out.append(
            {
                "week_start": cur_mon,
                "week_end": cur_sun,
                "calisthenics_days": obs_cal,
                "cardio_days": obs_cardio,
                "active_days": obs_active,
                "calisthenics_goal": cal_t if enabled else 0,
                "cardio_goal": card_t if enabled else 0,
                "enabled": enabled,
                "eval_state": eval_state,  # "complete", "partial", "cut", "in_progress", "no_goal"
                "is_partial": is_partial_week,
                "cut_by_filter": bool(cut_start or cut_end_past),
                "score": week_score,
                "days": days_list,
            }
        )
        cur_mon += timedelta(days=7)

    overall_score = (sum(evaluable_scores) / len(evaluable_scores)) if evaluable_scores else None
    return {
        "score": overall_score,
        "today_score": today_week_score,
        "is_partial": partial_present,
        "evaluable_weeks": len(evaluable_scores),
        "weeks": weeks_out,
        "calisthenics_days": total_cal_obs,
        "cardio_days": total_cardio_obs,
        "active_days": total_active_obs,
    }
