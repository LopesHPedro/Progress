"""Validadores puros de domínio."""

from __future__ import annotations

from datetime import datetime


def validate_required_name(value: str, field_label: str = "Nome") -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} é obrigatório.")
    if len(cleaned) > 200:
        raise ValueError(f"{field_label} deve ter no máximo 200 caracteres.")
    return cleaned


def validate_positive_int(value: int, field_label: str = "Valor") -> int:
    iv = int(value)
    if iv <= 0:
        raise ValueError(f"{field_label} deve ser maior que zero.")
    return iv


def validate_non_negative_int(value: int, field_label: str = "Valor") -> int:
    iv = int(value)
    if iv < 0:
        raise ValueError(f"{field_label} não pode ser negativo.")
    return iv


def validate_time_minute(minute: int | None) -> int | None:
    if minute is None:
        return None
    m = int(minute)
    if m < 0 or m >= 24 * 60:
        raise ValueError("Horário deve estar entre 00:00 e 23:59.")
    return m


def find_overlapping_intervals(
    new_start: datetime,
    new_end: datetime,
    existing_spans: list[tuple[int, datetime, datetime]],
) -> list[int]:
    """Retorna IDs de intervalos existentes que se sobrepõem ao novo intervalo."""
    overlaps: list[int] = []
    for item_id, ex_start, ex_end in existing_spans:
        if new_start < ex_end and ex_start < new_end:
            overlaps.append(item_id)
    return overlaps
