"""Cálculo puro de recordes de treino comparando mesma unidade e variação."""

from __future__ import annotations

from datetime import date
from typing import Iterable

from progress.domain.models import RecordEntry


def compute_exercise_records(rows: Iterable[dict]) -> list[RecordEntry]:
    """
    Recebe linhas com:
    - exercise_name, variation, unit, actual_value, local_date, session_id, template_name, status
    Ignora sessões não válidas ou valores <= 0.
    Agrupa por (exercise_name.lower(), variation.lower(), unit) e escolhe o maior valor
    (em empate, o mais recente). Corrigir ou remover o recorde atual revela o próximo válido.
    """
    best_by_key: dict[tuple[str, str, str], RecordEntry] = {}
    for row in rows:
        if row.get("status") not in ("completed", "partial"):
            continue
        val = int(row.get("actual_value") or 0)
        if val <= 0:
            continue
        name = str(row["exercise_name"]).strip()
        variation = str(row.get("variation") or "").strip()
        unit = str(row["unit"]).strip()
        canonical = str(row.get("canonical_key") or "").strip().lower()
        d = date.fromisoformat(row["local_date"]) if isinstance(row["local_date"], str) else row["local_date"]
        key = (canonical or name.lower(), variation.lower(), unit)
        cand = RecordEntry(
            exercise_name=name,
            variation=variation,
            unit=unit,
            best_value=val,
            achieved_date=d,
            session_id=int(row["session_id"]),
            template_name=str(row.get("template_name") or ""),
        )
        prev = best_by_key.get(key)
        if prev is None or cand.best_value > prev.best_value or (
            cand.best_value == prev.best_value and cand.achieved_date > prev.achieved_date
        ):
            best_by_key[key] = cand

    return sorted(
        best_by_key.values(),
        key=lambda r: (r.exercise_name.lower(), r.variation.lower(), r.unit),
    )
