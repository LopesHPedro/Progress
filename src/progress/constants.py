"""Constantes centralizadas do jogo, paleta visual, unidades e modelo sugerido."""

from __future__ import annotations

# Regras do jogo
MAX_DAILY_AREA_XP = 20
XP_PER_LEVEL = 500
STARTING_LEVEL = 1
HEATMAP_WEEKS = 12
HEATMAP_DAYS = 7

# Limiares percentuais dos mapas por quartos completos (comparados antes de arredondar)
HEATMAP_QUARTER_THRESHOLDS = (25, 50, 75, 100)
HEATMAP_TIER1_MAX_PCT = 25   # 0% .. < 25% -> cinza (com ponto se > 0)
HEATMAP_TIER2_MAX_PCT = 50   # 25% .. < 50% -> tom 1
HEATMAP_TIER3_MAX_PCT = 75   # 50% .. < 75% -> tom 2; 75% .. < 100% -> tom 3; >= 100% -> tom 4

# Obsidian — fonte de cores para GTK e Cairo.
PALETTE = {
    "black": "#000000",
    "background": "#0D0D0D",
    "surface": "#171717",
    "surface_elevated": "#222222",
    "border": "#303030",
    "muted": "#606060",
    "text_secondary": "#A3A3A3",
    "text_primary": "#F5F5F5",
    "white": "#FFFFFF",
    "accent": "#39FF14",
    "success": "#50E878",
    "warning": "#FFD60A",
    "danger": "#FF453A",
    "information": "#0A84FF",
    "window_minimize": "#FFD60A",
    "window_maximize": "#28C840",
    "window_close": "#FF453A",
}


def _map_tone(token: str, weight: float) -> str:
    """Mistura a cor com a base do mapa para graduar os níveis intermediários."""
    base = bytes.fromhex(PALETTE["border"][1:])
    target = bytes.fromhex(PALETTE[token][1:])
    return "#" + bytes(round(a + (b - a) * weight) for a, b in zip(base, target)).hex().upper()


HEATMAP_GREEN_COLORS = (
    PALETTE["border"], _map_tone("success", 0.30), _map_tone("success", 0.55),
    _map_tone("success", 0.80), PALETTE["accent"],
)
HEATMAP_MONO_COLORS = (
    PALETTE["border"], PALETTE["muted"], PALETTE["text_secondary"],
    _map_tone("white", 0.76), PALETTE["text_primary"],
)

# Espaçamento e tipografia (pt escala com text-scaling-factor no GTK4)
SPACING_BASE = 4
SPACING_CONTROL = 8
SPACING_GROUP = 16
SPACING_MARGIN = 24
BORDER_RADIUS = 6

FONT_PT_BODY = "11.25pt"       # ~15 px a 96 DPI
FONT_PT_SUBTITLE = "13.5pt"    # ~18 px a 96 DPI
FONT_PT_TITLE = "18pt"         # ~24 px a 96 DPI

# Áreas do jogo
NATIVE_AREAS = ("study", "workout", "hydration", "nutrition", "recovery")
AREA_LABELS = {
    "study": "Estudo",
    "workout": "Treino",
    "hydration": "Hidratação",
    "nutrition": "Alimentação",
    "recovery": "Recuperação",
    "other": "Outros hábitos",
}

HEATMAP_AREAS = ("study", "workout", "hydration", "nutrition")

# Atividades padrão de estudo
DEFAULT_ACTIVITIES = (
    "Aula 1",
    "Aula 2",
    "Aula 3",
    "Aula 4",
    "Aula 5",
)

# Modalidades simplificadas e metas semanais de treino
WORKOUT_MODALITIES = (
    ("calisthenics", "Calistenia"),
    ("running", "Corrida"),
    ("rope", "Corda"),
    ("bike", "Bike"),
)
WORKOUT_MODALITY_LABELS = dict(WORKOUT_MODALITIES)
CARDIO_MODALITIES = ("running", "rope", "bike")
DEFAULT_WEEKLY_CALISTHENICS_GOAL = 3
DEFAULT_WEEKLY_CARDIO_GOAL = 3

# Atalhos padrão de corpo e temporizador
DEFAULT_WATER_SHORTCUTS_ML = (250, 500)
DEFAULT_HYDRATION_GOAL_ML = 2800
DEFAULT_MEAL_SLOTS = (
    ("breakfast", "07:00", "Café da manhã"),
    ("lunch", "12:00", "Almoço"),
    ("afternoon", "16:00", "Café da tarde / pré-treino"),
    ("dinner", "18:30", "Jantar"),
)
DEFAULT_MEAL_NAMES = tuple(slot[2] for slot in DEFAULT_MEAL_SLOTS)
DEFAULT_NUTRITION_GOAL = 4
DEFAULT_WORKOUT_GOAL = 1
DEFAULT_SLEEP_GOAL_MINUTES = 480  # 8h

DEFAULT_TIMER_FOCUS_MINUTES = 50
DEFAULT_TIMER_BREAK_MINUTES = 10
# Código do bloco, início, atividade, foco e pausa em minutos.
EXAMPLE_STUDY_SCHEDULE = (
    ("M2", 7 * 60 + 55, "Aula 1", 55, 0),
    ("M3", 8 * 60 + 50, "Aula 1", 55, 25),
    ("M4", 10 * 60 + 10, "Aula 1", 55, 0),
    ("M5", 11 * 60 + 5, "Aula 1", 55, 0),
    ("T1", 13 * 60 + 30, "Aula 2", 55, 0),
    ("T2", 14 * 60 + 25, "Aula 2", 55, 25),
    ("T3", 15 * 60 + 45, "Aula 3", 55, 0),
    ("T4", 16 * 60 + 40, "Aula 1", 55, 0),
    ("N1", 19 * 60, "Aula 4", 50, 0),
    ("N2", 19 * 60 + 50, "Aula 5", 50, 0),
)
DEFAULT_STUDY_10_BLOCK_SCHEDULE = tuple((start, name) for _, start, name, _, _ in EXAMPLE_STUDY_SCHEDULE)
DEFAULT_STUDY_10_BLOCKS = tuple(start_m for start_m, _ in DEFAULT_STUDY_10_BLOCK_SCHEDULE)
DEFAULT_STUDY_BLOCKS = DEFAULT_STUDY_10_BLOCKS
DEFAULT_STUDY_8_BLOCKS = DEFAULT_STUDY_10_BLOCKS  # alias de compatibilidade
DEFAULT_GENERIC_BLOCK_COUNT = len(DEFAULT_STUDY_10_BLOCKS)
DEFAULT_GENERIC_BLOCK_START_MINUTES = DEFAULT_STUDY_10_BLOCKS

DEFAULT_SIDEBAR_WIDTH = 240
DEFAULT_AGENDA_WIDTH = 320

BADGE_TIERS = (
    ("I", "Início", 1, 3),
    ("II", "Ritmo", 10, 7),
    ("III", "Consistência", 25, 14),
    ("IV", "Dedicação", 50, 30),
    ("V", "Persistência", 100, 90),
)

# Dias da semana (0=segunda .. 6=domingo) em bitmask
WEEKDAY_NAMES_SHORT = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")
WEEKDAY_NAMES_FULL = (
    "Segunda-feira",
    "Terça-feira",
    "Quarta-feira",
    "Quinta-feira",
    "Sexta-feira",
    "Sábado",
    "Domingo",
)
MASK_MON_FRI = 0b0011111
MASK_MON_SAT = 0b0111111
MASK_EVERY_DAY = 0b1111111
MASK_MON_WED_FRI = 0b0010101
MASK_TUE_THU_SAT = 0b0101010

# Modelo opcional de rotina sugerido (10 blocos seg-sáb; edição livre pelo usuário)
SUGGESTED_ROUTINE_BLOCKS = tuple(
    {
        "title": act_name,
        "area": "study",
        "weekdays_mask": MASK_MON_SAT,
        "start_minute": start_m,
        "duration_minutes": focus,
        "focus_minutes": focus,
        "break_minutes": pause,
        "activity_name": act_name,
    }
    for _, start_m, act_name, focus, pause in EXAMPLE_STUDY_SCHEDULE
)

# Conquistas permanentes padrão (reavaliadas dinamicamente)
ACHIEVEMENT_DEFINITIONS = (
    {
        "key": "first_study_10h",
        "title": "Primeiras 10h de Programação",
        "description": "Acumular 10 horas (600 min) registradas na atividade Programação.",
        "metric": "activity_minutes",
        "activity_name": "Programação",
        "target": 600,
    },
    {
        "key": "first_perfect_week",
        "title": "Primeira semana cumprida",
        "description": "Encerrar uma semana com pelo menos uma meta prevista e 100% das metas cumpridas.",
        "metric": "perfect_weeks",
        "target": 1,
    },
    {
        "key": "study_50h",
        "title": "50 horas de estudo",
        "description": "Acumular 50 horas (3.000 min) totais de estudo.",
        "metric": "total_study_minutes",
        "target": 3000,
    },
    {
        "key": "workouts_10",
        "title": "10 treinos concluídos",
        "description": "Concluir 10 sessões completas de treino.",
        "metric": "total_workouts",
        "target": 10,
    },
    {
        "key": "hydration_streak_7",
        "title": "7 dias hidratado",
        "description": "Cumprir a meta diária de hidratação por 7 dias previstos seguidos.",
        "metric": "hydration_streak",
        "target": 7,
    },
)

# Preferências padrão
DEFAULT_PREFERENCES = {
    "timezone": "America/Sao_Paulo",
    "monochrome_maps": False,
    "reduced_motion": False,
    "hide_game_summary_on_dashboard": False,
    "water_shortcuts_ml": list(DEFAULT_WATER_SHORTCUTS_ML),
    "meal_names": list(DEFAULT_MEAL_NAMES),
    "meal_slots": [{"key": k, "time": t, "name": n} for k, t, n in DEFAULT_MEAL_SLOTS],
    "workout_goal_mode": "follow_routine",  # "follow_routine" ou "manual"
    "include_english_in_study": True,
    "include_reading_in_study": True,
    "recovery_criterion": "rest",
    "sleep_goal_minutes": DEFAULT_SLEEP_GOAL_MINUTES,
    "timer_focus_minutes": DEFAULT_TIMER_FOCUS_MINUTES,
    "timer_break_minutes": DEFAULT_TIMER_BREAK_MINUTES,
    "timer_sound_enabled": True,
    "sidebar_width": DEFAULT_SIDEBAR_WIDTH,
    "sidebar_collapsed": False,
    "calendar_agenda_width": DEFAULT_AGENDA_WIDTH,
    "onboarding_completed": False,
    "last_backup_utc": None,
    "last_backup_path": None,
}
