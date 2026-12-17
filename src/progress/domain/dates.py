"""Utilitários puros de data local, UTC, formatação pt-BR, sono e virada de meia-noite."""

from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def normalize_search_text(text: str) -> str:
    """Normaliza texto para busca tolerante a acentos e maiúsculas/minúsculas."""
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    without_accents = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return " ".join(without_accents.split())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def parse_iso_datetime(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def local_today(tz_name: str, now_utc: datetime | None = None) -> date:
    now = now_utc or utc_now()
    return now.astimezone(ZoneInfo(tz_name)).date()


def format_date_br(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def parse_date_br_or_iso(text: str) -> date:
    s = text.strip()
    if "/" in s:
        parts = s.split("/")
        if len(parts) != 3:
            raise ValueError("Data inválida. Use dd/mm/aaaa.")
        day, month, year = (int(p) for p in parts)
        return date(year, month, day)
    return date.fromisoformat(s)


def format_minutes_hm(minutes: int) -> str:
    if minutes <= 0:
        return "0min"
    h, m = divmod(int(minutes), 60)
    if h == 0:
        return f"{m}min"
    if m == 0:
        return f"{h}h"
    return f"{h}h{m:02d}"


def format_clock_minute(minute_of_day: int | None) -> str:
    if minute_of_day is None:
        return "Dia inteiro"
    h, m = divmod(int(minute_of_day) % (24 * 60), 60)
    return f"{h:02d}:{m:02d}"


def format_int_br(value: int) -> str:
    return f"{int(value):,}".replace(",", ".")


def parse_decimal_br(text: str) -> float:
    cleaned = text.strip().replace(".", "").replace(",", ".")
    return float(cleaned)


def parse_positive_int_br(text: str, field_label: str = "Volume") -> int:
    raw = (text or "").strip()
    if not raw:
        raise ValueError(f"{field_label}: informe um número inteiro positivo (ex.: 350).")
    if "," in raw:
        raise ValueError(f"{field_label}: use apenas números inteiros positivos (ex.: 350).")
    if "." in raw:
        if not re.fullmatch(r"\d{1,3}(?:\.\d{3})+", raw):
            raise ValueError(f"{field_label}: use apenas números inteiros positivos (ex.: 350).")
        cleaned = raw.replace(".", "")
    else:
        if raw.startswith("-"):
            raise ValueError(f"{field_label}: o valor deve ser maior que zero.")
        if not raw.isdigit():
            raise ValueError(f"{field_label}: digite apenas algarismos inteiros positivos (ex.: 350).")
        cleaned = raw
    val = int(cleaned)
    if val <= 0:
        raise ValueError(f"{field_label}: o valor deve ser maior que zero.")
    return val


def weekday_bit(d: date) -> int:
    """Retorna bitmask onde segunda=0 .. domingo=6."""
    return 1 << d.weekday()


def mask_includes_date(mask: int, d: date) -> bool:
    return bool(mask & weekday_bit(d))


def week_bounds_monday(d: date) -> tuple[date, date]:
    start = d - timedelta(days=d.weekday())
    end = start + timedelta(days=6)
    return start, end


def month_grid_monday(year: int, month: int) -> list[list[date]]:
    """Retorna matriz de semanas (segunda a domingo) cobrindo o mês."""
    first = date(year, month, 1)
    _, last_day = calendar.monthrange(year, month)
    last = date(year, month, last_day)
    grid_start = first - timedelta(days=first.weekday())
    grid_end = last + timedelta(days=(6 - last.weekday()))
    weeks: list[list[date]] = []
    cur = grid_start
    while cur <= grid_end:
        weeks.append([cur + timedelta(days=i) for i in range(7)])
        cur += timedelta(days=7)
    return weeks


def compute_sleep_span(
    start_local: datetime,
    end_local: datetime,
    tz_name: str,
) -> tuple[datetime, datetime, int, date]:
    """Calcula início UTC, fim UTC, duração em minutos e data de despertar."""
    tz = ZoneInfo(tz_name)
    s = start_local if start_local.tzinfo else start_local.replace(tzinfo=tz)
    e = end_local if end_local.tzinfo else end_local.replace(tzinfo=tz)
    s_utc = s.astimezone(timezone.utc)
    e_utc = e.astimezone(timezone.utc)
    delta_min = int((e_utc - s_utc).total_seconds() // 60)
    if delta_min <= 0:
        raise ValueError("O horário de acordar deve ser posterior ao horário de dormir.")
    assigned = e.astimezone(tz).date()
    return s_utc, e_utc, delta_min, assigned


def split_study_span_by_local_date(
    start_local: datetime,
    end_local: datetime,
    tz_name: str,
) -> list[tuple[date, int, datetime, datetime]]:
    """Divide uma sessão de estudo que cruza meia-noite em minutos por data local."""
    tz = ZoneInfo(tz_name)
    s = start_local if start_local.tzinfo else start_local.replace(tzinfo=tz)
    e = end_local if end_local.tzinfo else end_local.replace(tzinfo=tz)
    if e <= s:
        raise ValueError("O término deve ser posterior ao início.")

    slices: list[tuple[date, int, datetime, datetime]] = []
    cur = s
    while cur < e:
        next_midnight = datetime.combine(cur.date() + timedelta(days=1), time(0, 0), tzinfo=tz)
        seg_end = min(e, next_midnight)
        mins = int((seg_end.astimezone(timezone.utc) - cur.astimezone(timezone.utc)).total_seconds() // 60)
        if mins > 0:
            slices.append((cur.date(), mins, cur.astimezone(timezone.utc), seg_end.astimezone(timezone.utc)))
        cur = seg_end
    if not slices:
        raise ValueError("A duração mínima da sessão é de 1 minuto.")
    return slices


def format_weekdays_readable(mask: int, single_date: str | None = None) -> str:
    """Formata bitmask de dias da semana (ou data única) de forma legível em português."""
    if single_date:
        return f"Única em {format_date_br(date.fromisoformat(single_date))}"
    m = int(mask) & 0b1111111
    if m == 0b1111111:
        return "Todos os dias"
    if m == 0b0011111:
        return "Seg a sex"
    if m == 0b0111111:
        return "Seg a sáb"
    if m == 0b1100000:
        return "Fins de semana"
    if m == 0:
        return "Sem dias"
    short = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")
    picked = [short[i] for i in range(7) if m & (1 << i)]
    return ", ".join(picked)


def format_relative_day_title(target: date, today: date) -> str:
    """Retorna título contextual para a data consultada: Hoje, Ontem, Amanhã ou dia da semana."""
    delta = (target - today).days
    br = format_date_br(target)
    if delta == 0:
        return f"Hoje · {br}"
    if delta == -1:
        return f"Ontem · {br}"
    if delta == 1:
        return f"Amanhã · {br}"
    names = (
        "Segunda-feira",
        "Terça-feira",
        "Quarta-feira",
        "Quinta-feira",
        "Sexta-feira",
        "Sábado",
        "Domingo",
    )
    return f"{names[target.weekday()]} · {br}"
