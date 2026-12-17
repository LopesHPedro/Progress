"""Serviço de perfil de demonstração isolado (nunca popula o perfil real do usuário)."""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from progress.services.container import AppContainer


def populate_demo_profile(container: AppContainer, reference_today: date | None = None) -> None:
    """Popula perfil temporário/demo realista para capturas e avaliação visual."""
    today = reference_today or container.routine.today()
    container.routine.apply_suggested_routine_template(effective_from=today - timedelta(days=90))
    container.routine.set_workout_weekly_goal(3, 3, effective_from=today - timedelta(days=90), enabled=True)

    acts = container.routine.list_activities()
    a_by_name = {a["name"]: int(a["id"]) for a in acts}

    # Aplicar 10 horários de estudo padrão (seg-sáb) com atividades iniciais
    container.routine.apply_10_study_blocks(effective_from=today - timedelta(days=30))

    # Histórico dos últimos 60 dias
    rng = random.Random(42)
    tz = ZoneInfo(container.routine.timezone_name())
    lesson_one_id = a_by_name.get("Aula 1")
    lesson_two_id = a_by_name.get("Aula 2")
    lesson_five_id = a_by_name.get("Aula 5")
    for offset in range(60, 0, -1):
        d = today - timedelta(days=offset)
        if d.weekday() < 6:
            mins = rng.choice([150, 250, 350, 450, 500])
            container.study.record_session(d, min(mins, 200), activity_id=lesson_one_id, subject="Exercícios")
            if mins > 200:
                container.study.record_session(d, mins - 200, activity_id=lesson_two_id, subject="Desenvolvimento")
        elif rng.random() > 0.35:
            container.study.record_session(d, 50, activity_id=lesson_five_id, subject="Capítulo diário")

        water_ml = rng.choice([0, 750, 1400, 2100, 2800])
        if water_ml > 0:
            container.body.log_water(water_ml, local_date=d)
        meals_cnt = rng.choice([1, 2, 3, 4])
        for slot_key, _, m_name in (
            ("breakfast", "07:00", "Café da manhã"),
            ("lunch", "12:00", "Almoço"),
            ("afternoon", "16:00", "Café da tarde / pré-treino"),
            ("dinner", "18:30", "Jantar"),
        )[:meals_cnt]:
            container.today.toggle_meal_slot(d, slot_key, m_name, True)

        if d.weekday() in (0, 2, 4) and rng.random() > 0.15:
            container.body.toggle_workout_modality(d, "calisthenics", True)
        if d.weekday() in (1, 3, 5) and rng.random() > 0.35:
            container.body.toggle_workout_modality(d, rng.choice(["running", "rope", "bike"]), True)

        if rng.random() > 0.2:
            container.body.confirm_planned_rest(local_date=d)
        start_sl = datetime.combine(d - timedelta(days=1), time(23, 15), tzinfo=tz)
        end_sl = datetime.combine(d, time(7, 5), tzinfo=tz)
        container.body.log_sleep(start_sl, end_sl, allow_overlap=True)

    # Registros parciais para hoje
    container.study.record_session(today, 100, activity_id=lesson_one_id, subject="Tópico de exemplo")
    container.body.log_water(250, local_date=today)
    container.body.log_water(500, local_date=today)
    container.today.toggle_meal_slot(today, "breakfast", "Café da manhã", True)
    container.today.toggle_meal_slot(today, "lunch", "Almoço", True)
    container.body.toggle_workout_modality(today, "calisthenics", True)
    container.body.log_sleep(
        datetime.combine(today - timedelta(days=1), time(23, 0), tzinfo=tz),
        datetime.combine(today, time(6, 30), tzinfo=tz),
        allow_overlap=True,
    )

    container.calendar.create_event(
        "Revisão de conteúdo",
        today,
        start_minute=14 * 60,
        end_minute=15 * 60,
        location="Sala 1",
        priority=True,
    )
    container.game.sync_and_get_achievements(today=today)
