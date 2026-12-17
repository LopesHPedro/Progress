"""Serviço de rotina: blocos recorrentes, metas versionadas por vigência, preferências e modelo inicial."""

from __future__ import annotations

import json
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from progress.constants import (
    DEFAULT_ACTIVITIES,
    DEFAULT_GENERIC_BLOCK_COUNT,
    DEFAULT_GENERIC_BLOCK_START_MINUTES,
    DEFAULT_HYDRATION_GOAL_ML,
    DEFAULT_NUTRITION_GOAL,
    DEFAULT_PREFERENCES,
    DEFAULT_SLEEP_GOAL_MINUTES,
    EXAMPLE_STUDY_SCHEDULE,
    DEFAULT_TIMER_BREAK_MINUTES,
    DEFAULT_TIMER_FOCUS_MINUTES,
    DEFAULT_WEEKLY_CALISTHENICS_GOAL,
    DEFAULT_WEEKLY_CARDIO_GOAL,
    DEFAULT_WORKOUT_GOAL,
    MASK_EVERY_DAY,
    MASK_MON_SAT,
    MASK_MON_WED_FRI,
    SUGGESTED_ROUTINE_BLOCKS,
)
from progress.domain.dates import (
    format_clock_minute,
    local_today,
    mask_includes_date,
    normalize_search_text,
    utc_now_iso,
)
from progress.domain.validation import validate_non_negative_int, validate_required_name, validate_time_minute
from progress.paths import AppPaths, ensure_private_file_mode
from progress.storage.db import DatabaseManager
from progress.storage.migrations import _V5_ACTIVITY_EQUIVALENTS
from progress.storage.repositories import (
    ActivityRepository,
    DailyWorkoutRepository,
    HabitRepository,
    PreferencesRepository,
    RoutineRepository,
    TimerRepository,
)

_UNSET = object()


class RoutineService:
    def __init__(self, db: DatabaseManager, paths: AppPaths) -> None:
        self.db = db
        self.paths = paths

    def get_preferences(self) -> dict[str, Any]:
        prefs = dict(DEFAULT_PREFERENCES)
        with self.db.read() as conn:
            stored = PreferencesRepository.get_all(conn)
        prefs.update(stored)
        # Sincronizar espelho JSON em XDG config
        if self.paths.prefs_path.exists():
            try:
                file_prefs = json.loads(self.paths.prefs_path.read_text(encoding="utf-8"))
                if not stored:
                    prefs.update(file_prefs)
            except (OSError, json.JSONDecodeError):
                pass
        return prefs

    def update_preferences(self, updates: dict[str, Any]) -> dict[str, Any]:
        current = self.get_preferences()
        current.update(updates)
        with self.db.transaction() as conn:
            PreferencesRepository.set_many(conn, updates)
        self._write_prefs_file(current)
        return current

    def _write_prefs_file(self, prefs: dict[str, Any]) -> None:
        tmp = self.paths.prefs_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.paths.prefs_path)
        ensure_private_file_mode(self.paths.prefs_path)

    def today(self) -> date:
        return local_today(self.get_preferences()["timezone"])

    def timezone_name(self) -> str:
        return str(self.get_preferences()["timezone"])

    def list_activities(self, include_archived: bool = False) -> list[dict]:
        with self.db.read() as conn:
            return ActivityRepository.list_all(conn, include_archived=include_archived)

    def create_activity(self, name: str, allow_existing: bool = True) -> int:
        collapsed = " ".join((name or "").strip().split())
        clean = validate_required_name(collapsed, "Nome da atividade")
        norm = normalize_search_text(clean)
        with self.db.transaction() as conn:
            for a in ActivityRepository.list_all(conn, include_archived=True):
                if normalize_search_text(str(a["name"])) == norm:
                    if not a.get("archived"):
                        if not allow_existing:
                            raise ValueError(f"Já existe uma atividade chamada '{a['name']}'.")
                        return int(a["id"])
                    ActivityRepository.set_archived(conn, int(a["id"]), False)
                    ActivityRepository.rename(conn, int(a["id"]), clean)
                    return int(a["id"])
            return ActivityRepository.create(conn, clean, now_utc=utc_now_iso())

    def rename_activity(self, activity_id: int, new_name: str) -> None:
        collapsed = " ".join((new_name or "").strip().split())
        clean = validate_required_name(collapsed, "Nome da atividade")
        norm = normalize_search_text(clean)
        with self.db.transaction() as conn:
            for other in ActivityRepository.list_all(conn, include_archived=False):
                if int(other["id"]) != int(activity_id) and normalize_search_text(str(other["name"])) == norm:
                    raise ValueError(f"Já existe uma atividade chamada '{other['name']}'.")
            ActivityRepository.rename(conn, int(activity_id), clean)
            # Atualizar título derivado nos blocos de estudo vinculados
            conn.execute(
                "UPDATE routine_blocks SET title = ? WHERE activity_id = ? AND area = 'study'",
                (clean, int(activity_id)),
            )

    def archive_activity(self, activity_id: int, archived: bool = True) -> None:
        with self.db.transaction() as conn:
            ActivityRepository.set_archived(conn, int(activity_id), archived)

    def list_blocks_using_activity(self, activity_id: int) -> list[dict]:
        with self.db.read() as conn:
            return ActivityRepository.list_blocks_referencing(conn, activity_id)

    def count_sessions_for_activity(self, activity_id: int) -> int:
        with self.db.read() as conn:
            return ActivityRepository.count_sessions(conn, activity_id)

    def delete_activity(self, activity_id: int, replacement_activity_id: int | None = None) -> dict[str, Any]:
        """Exclui (ou arquiva se houver sessões) a atividade, atualizando blocos e preservando histórico."""
        if replacement_activity_id is not None and int(replacement_activity_id) == int(activity_id):
            raise ValueError("Escolha outra atividade para substituir.")
        with self.db.transaction() as conn:
            affected = len(ActivityRepository.list_blocks_referencing(conn, activity_id))
            hard_deleted = ActivityRepository.delete_or_archive(conn, activity_id, replacement_activity_id)
        return {"affected_blocks": affected, "hard_deleted": hard_deleted}

    def list_blocks(self, include_paused: bool = True, study_only: bool = True) -> list[dict]:
        with self.db.read() as conn:
            rows = RoutineRepository.list_blocks(conn, include_paused=include_paused)
        if study_only:
            return [b for b in rows if b.get("area") == "study"]
        return rows

    def create_block(
        self,
        title: str | None = None,
        area: str = "study",
        weekdays_mask: int = MASK_EVERY_DAY,
        start_minute: int | None = None,
        duration_minutes: int = 50,
        project_id: int | None = None,
        activity_id: int | None = None,
        counts_as_study: bool = True,
        effective_from: date | None = None,
        effective_until: date | None = None,
        focus_minutes: int | None = None,
        break_minutes: int | None = None,
        workout_template_id: int | None = None,
        workout_modality: str | None = None,
        single_date: date | None = None,
        default_detail: str = "",
    ) -> int:
        s_min = validate_time_minute(start_minute)
        dur_min = validate_non_negative_int(duration_minutes, "Duração")
        eff_from = (single_date or effective_from or self.today()).isoformat()
        eff_until = single_date.isoformat() if single_date else (effective_until.isoformat() if effective_until else None)
        with self.db.transaction() as conn:
            clean_title = (title or "").strip()
            if not clean_title:
                if activity_id is not None:
                    act = ActivityRepository.get(conn, int(activity_id))
                    clean_title = str(act["name"]) if act else "Estudo"
                else:
                    clean_title = "Estudo"
            clean_title = validate_required_name(clean_title, "Nome do bloco")
            return RoutineRepository.create_block(
                conn,
                {
                    "series_group_id": uuid.uuid4().hex,
                    "title": clean_title,
                    "area": area,
                    "weekdays_mask": int(weekdays_mask) if single_date is None else (1 << single_date.weekday()),
                    "start_minute": s_min,
                    "duration_minutes": dur_min,
                    "focus_minutes": focus_minutes if focus_minutes is not None else dur_min,
                    "break_minutes": break_minutes if break_minutes is not None else 0,
                    "activity_id": activity_id,
                    "default_detail": default_detail.strip(),
                    "workout_template_id": workout_template_id,
                    "workout_modality": workout_modality,
                    "single_date": single_date.isoformat() if single_date else None,
                    "counts_as_study": counts_as_study,
                    "effective_from": eff_from,
                    "effective_until": eff_until,
                    "created_at_utc": utc_now_iso(),
                },
            )

    def find_block_overlaps(
        self,
        weekdays_mask: int,
        start_minute: int | None,
        duration_minutes: int,
        effective_from: date,
        effective_until: date | None = None,
        exclude_block_id: int | None = None,
    ) -> list[dict]:
        if start_minute is None or duration_minutes <= 0:
            return []
        end_minute = start_minute + duration_minutes
        overlaps: list[dict] = []
        for b in self.list_blocks(include_paused=False):
            if exclude_block_id is not None and int(b["id"]) == int(exclude_block_id):
                continue
            b_start = b.get("start_minute")
            b_dur = int(b.get("duration_minutes") or 0)
            if b_start is None or b_dur <= 0:
                continue
            if not (int(b["weekdays_mask"]) & int(weekdays_mask)):
                continue
            b_from = date.fromisoformat(b["effective_from"])
            b_until = date.fromisoformat(b["effective_until"]) if b.get("effective_until") else None
            if effective_until and b_from > effective_until:
                continue
            if b_until and effective_from > b_until:
                continue
            b_end = int(b_start) + b_dur
            if start_minute < b_end and int(b_start) < end_minute:
                overlaps.append(b)
        return overlaps

    def duplicate_block(self, block_id: int) -> int:
        with self.db.read() as conn:
            orig = RoutineRepository.get_block(conn, block_id)
        if not orig:
            raise ValueError("Bloco não encontrado.")
        s_date = date.fromisoformat(orig["single_date"]) if orig.get("single_date") else None
        eff_from = s_date or self.today()
        eff_until = date.fromisoformat(orig["effective_until"]) if (orig.get("effective_until") and not s_date) else None
        return self.create_block(
            title=orig.get("activity_name") or orig["title"],
            area=orig["area"],
            weekdays_mask=orig["weekdays_mask"],
            start_minute=orig["start_minute"],
            duration_minutes=orig["duration_minutes"],
            activity_id=orig.get("activity_id"),
            default_detail=orig.get("default_detail") or "",
            counts_as_study=bool(orig["counts_as_study"]),
            effective_from=eff_from,
            effective_until=eff_until,
            focus_minutes=orig.get("focus_minutes"),
            break_minutes=orig.get("break_minutes"),
            workout_template_id=orig.get("workout_template_id"),
            workout_modality=orig.get("workout_modality"),
            single_date=s_date,
        )

    def delete_block(self, block_id: int, from_date: date | None = None) -> None:
        """Exclui o modelo recorrente preservando histórico, sessões concluídas, XP e selos."""
        ref = from_date or self.today()
        with self.db.transaction() as conn:
            timer_row = TimerRepository.get_active(conn)
            if (
                timer_row
                and timer_row["phase"] != "idle"
                and timer_row.get("block_id") is not None
                and int(timer_row["block_id"]) == int(block_id)
            ):
                raise ValueError(
                    "Há uma sessão ativa vinculada a este bloco. Finalize ou reinicie o temporizador antes de excluir."
                )
            yesterday_iso = (ref - timedelta(days=1)).isoformat()
            RoutineRepository.soft_delete_block(conn, block_id, yesterday_iso, ref.isoformat())

    def set_block_paused(self, block_id: int, paused: bool) -> None:
        with self.db.transaction() as conn:
            RoutineRepository.update_block(conn, block_id, {"paused": 1 if paused else 0})

    def reorder_block(self, block_id: int, new_position: int) -> None:
        with self.db.transaction() as conn:
            RoutineRepository.update_block(conn, block_id, {"position": int(new_position)})

    def end_block_series(self, block_id: int, last_date: date) -> None:
        with self.db.transaction() as conn:
            RoutineRepository.update_block(conn, block_id, {"effective_until": last_date.isoformat()})

    def edit_block_this_and_future(
        self,
        block_id: int,
        from_date: date,
        updates: dict[str, Any],
    ) -> int:
        """
        Editar 'esta e próximas' encerra a versão anterior no dia anterior
        e cria outra versão a partir da data escolhida (preserva dias passados e exceções).
        Evita duplicação caso o usuário acione salvar duas vezes para a mesma série.
        """
        with self.db.transaction() as conn:
            orig = RoutineRepository.get_block(conn, block_id)
            if not orig:
                raise ValueError("Bloco não encontrado.")
            orig_from = date.fromisoformat(orig["effective_from"])
            if from_date <= orig_from or orig.get("single_date"):
                RoutineRepository.update_block(conn, block_id, updates)
                return block_id

            prev_until = (from_date - timedelta(days=1)).isoformat()
            RoutineRepository.update_block(conn, block_id, {"effective_until": prev_until})
            new_data = dict(orig)
            new_data.update(updates)
            new_data["series_group_id"] = orig["series_group_id"]
            new_data["effective_from"] = from_date.isoformat()
            new_data["created_at_utc"] = utc_now_iso()
            return RoutineRepository.create_block(conn, new_data)

    def edit_block_series(
        self,
        block_id: int,
        from_date: date,
        title: str | None = None,
        area: str | None = None,
        weekdays_mask: int = 0,
        start_minute: int | None = None,
        duration_minutes: int = 50,
        activity_id: int | None = None,
        default_detail: str = "",
        counts_as_study: bool = True,
        focus_minutes: int | None = None,
        break_minutes: int | None = None,
        workout_template_id: int | None = None,
        workout_modality: str | None = None,
        effective_until: date | None = None,
        single_date: date | None = None,
        paused: bool | None = None,
        only_this_date: bool = False,
    ) -> int:
        """Salva edição completa de bloco (série ou ocorrência única) com validação e idempotência."""
        raw_t = (title or "").strip()
        if not raw_t:
            if activity_id is not None:
                acts = {int(a["id"]): a["name"] for a in self.list_activities(include_archived=True)}
                raw_t = str(acts.get(int(activity_id)) or "Estudo")
            else:
                raw_t = "Estudo"
        clean = validate_required_name(raw_t, "Título do bloco")
        s_min = validate_time_minute(start_minute)
        dur = validate_non_negative_int(duration_minutes, "Duração")
        if dur <= 0:
            raise ValueError("A duração deve ser positiva.")
        if effective_until is not None and effective_until < from_date and single_date is None:
            raise ValueError("A data de término não pode ser anterior ao início da vigência.")
        if single_date is None and int(weekdays_mask) == 0:
            raise ValueError("Selecione ao menos um dia da semana.")

        if only_this_date:
            with self.db.transaction() as conn:
                orig = RoutineRepository.get_block(conn, block_id)
                if not orig:
                    raise ValueError("Bloco não encontrado.")
                RoutineRepository.upsert_block_exception(
                    conn,
                    block_id,
                    from_date.isoformat(),
                    "rescheduled",
                    moved_to_date_iso=from_date.isoformat(),
                    override_start_minute=s_min,
                    override_duration_minutes=dur,
                )
            return block_id

        eff_from = single_date or from_date
        eff_until_iso = (
            single_date.isoformat()
            if single_date is not None
            else (effective_until.isoformat() if effective_until is not None else None)
        )
        eff_mask = (1 << single_date.weekday()) if single_date is not None else int(weekdays_mask)
        f_min = int(focus_minutes) if focus_minutes is not None else dur
        b_min = int(break_minutes) if break_minutes is not None else 0

        updates: dict[str, Any] = {
            "title": clean,
            "weekdays_mask": eff_mask,
            "start_minute": s_min,
            "duration_minutes": dur,
            "focus_minutes": f_min,
            "break_minutes": b_min,
            "project_id": None,
            "activity_id": activity_id,
            "default_detail": default_detail.strip(),
            "counts_as_study": 1 if counts_as_study else 0,
            "workout_template_id": workout_template_id,
            "workout_modality": workout_modality,
            "effective_from": eff_from.isoformat(),
            "effective_until": eff_until_iso,
            "single_date": single_date.isoformat() if single_date is not None else None,
        }
        if area is not None:
            updates["area"] = area
        if paused is not None:
            updates["paused"] = 1 if paused else 0

        return self.edit_block_this_and_future(block_id, eff_from, updates)

    def update_block_fields(
        self,
        block_id: int,
        title: str,
        weekdays_mask: int,
        start_minute: int | None,
        duration_minutes: int,
        project_id: int | None = None,
        activity_id: int | None = None,
        counts_as_study: Any = _UNSET,
        focus_minutes: Any = _UNSET,
        break_minutes: Any = _UNSET,
        workout_template_id: Any = _UNSET,
        workout_modality: Any = _UNSET,
        effective_from: Any = _UNSET,
        effective_until: Any = _UNSET,
        single_date: Any = _UNSET,
        paused: Any = _UNSET,
        area: Any = _UNSET,
        default_detail: Any = _UNSET,
    ) -> None:
        clean = validate_required_name(title, "Título do bloco")
        s_min = validate_time_minute(start_minute)
        dur = validate_non_negative_int(duration_minutes, "Duração")
        fields: dict[str, Any] = {
            "title": clean,
            "weekdays_mask": int(weekdays_mask),
            "start_minute": s_min,
            "duration_minutes": dur,
            "project_id": None,
            "activity_id": activity_id,
        }
        if counts_as_study is not _UNSET:
            fields["counts_as_study"] = 1 if counts_as_study else 0
        if focus_minutes is not _UNSET:
            fields["focus_minutes"] = int(focus_minutes) if focus_minutes is not None else None
        if break_minutes is not _UNSET:
            fields["break_minutes"] = int(break_minutes) if break_minutes is not None else None
        if workout_template_id is not _UNSET:
            fields["workout_template_id"] = workout_template_id
        if workout_modality is not _UNSET:
            fields["workout_modality"] = workout_modality
        if effective_from is not _UNSET:
            fields["effective_from"] = effective_from.isoformat() if isinstance(effective_from, date) else effective_from
        if effective_until is not _UNSET:
            fields["effective_until"] = effective_until.isoformat() if isinstance(effective_until, date) else effective_until
        if single_date is not _UNSET:
            fields["single_date"] = single_date.isoformat() if isinstance(single_date, date) else single_date
        if paused is not _UNSET:
            fields["paused"] = 1 if paused else 0
        if area is not _UNSET and area is not None:
            fields["area"] = area
        if default_detail is not _UNSET:
            fields["default_detail"] = (default_detail or "").strip()
        with self.db.transaction() as conn:
            RoutineRepository.update_block(conn, block_id, fields)

    @staticmethod
    def _resolve_or_create_default_activity(conn: Any, name: str) -> tuple[int | None, str]:
        """Resolve atividade ativa equivalente (ex.: A1/A2) ou cria se ausente e não arquivada."""
        all_acts = ActivityRepository.list_all(conn, include_archived=True)
        active_norms = {normalize_search_text(str(a["name"])): a for a in all_acts if not a.get("archived")}
        archived_norms = {normalize_search_text(str(a["name"])): a for a in all_acts if a.get("archived")}
        eqs = _V5_ACTIVITY_EQUIVALENTS.get(name, (normalize_search_text(name),))
        matched_active = next((active_norms[e] for e in eqs if e in active_norms), None)
        if matched_active is not None:
            return int(matched_active["id"]), str(matched_active["name"])
        matched_arch = next((archived_norms[e] for e in eqs if e in archived_norms), None)
        if matched_arch is not None:
            return None, name
        aid = ActivityRepository.create(conn, name, now_utc=utc_now_iso())
        return aid, name

    def apply_10_study_blocks(
        self,
        weekdays_mask: int = MASK_MON_SAT,
        effective_from: date | None = None,
        focus_minutes: int | None = None,
        break_minutes: int | None = None,
        replace_conflicts: bool = False,
        dry_run: bool = False,
        assign_default_activities: bool = True,
    ) -> dict[str, Any]:
        """
        Aplica os 10 horários padrão de estudo de exemplo.
        - Reaproveita blocos equivalentes já existentes sem duplicar meta.
        - Detecta conflitos/sobreposições com blocos antigos e preserva histórico.
        """
        eff = effective_from or self.today()
        existing = [
            b for b in self.list_blocks(include_paused=False)
            if b["area"] == "study" and (not b.get("effective_until") or date.fromisoformat(b["effective_until"]) >= eff)
        ]

        reused_ids: list[int] = []
        to_create: list[tuple[int, int, str, int, int]] = []
        conflicts: list[dict] = []
        conflict_ids: set[int] = set()

        for idx, (_, start_m, act_name, default_focus, default_pause) in enumerate(EXAMPLE_STUDY_SCHEDULE):
            focus = default_focus if focus_minutes is None else focus_minutes
            pause = default_pause if break_minutes is None else break_minutes
            end_m = start_m + focus + pause
            # Verificar equivalente exato (mesmo horário e duração de foco)
            equiv = next(
                (
                    b for b in existing
                    if b.get("start_minute") == start_m
                    and int(b.get("focus_minutes") or b["duration_minutes"]) == focus
                    and int(b.get("break_minutes") or 0) == pause
                    and (int(b["weekdays_mask"]) & int(weekdays_mask))
                ),
                None,
            )
            if equiv is not None:
                reused_ids.append(int(equiv["id"]))
                continue

            for b in existing:
                b_start = b.get("start_minute")
                b_dur = int(b.get("duration_minutes") or 0)
                if b_start is None or b_dur <= 0:
                    continue
                if not (int(b["weekdays_mask"]) & int(weekdays_mask)):
                    continue
                b_end = int(b_start) + b_dur
                if start_m < b_end and int(b_start) < end_m:
                    if int(b["id"]) not in conflict_ids:
                        conflict_ids.add(int(b["id"]))
                        conflicts.append(b)
            to_create.append((idx, start_m, act_name, focus, pause))

        if dry_run:
            return {
                "reused_count": len(reused_ids),
                "reused_ids": reused_ids,
                "to_create_count": len(to_create),
                "conflicts": conflicts,
            }

        created_ids: list[int] = []
        prev_until = (eff - timedelta(days=1)).isoformat()
        with self.db.transaction() as conn:
            if replace_conflicts and conflict_ids:
                for cid in conflict_ids:
                    orig = RoutineRepository.get_block(conn, cid)
                    if orig and date.fromisoformat(orig["effective_from"]) >= eff:
                        RoutineRepository.soft_delete_block(conn, cid, prev_until, eff.isoformat())
                    else:
                        RoutineRepository.update_block(conn, cid, {"effective_until": prev_until})
                        conn.execute(
                            "DELETE FROM routine_block_exceptions WHERE block_id = ? AND original_date >= ? AND action != 'completed'",
                            (cid, eff.isoformat()),
                        )

            for idx, start_m, act_name, focus, pause in to_create:
                if assign_default_activities:
                    act_id, resolved_title = self._resolve_or_create_default_activity(conn, act_name)
                else:
                    act_id, resolved_title = None, f"Estudo {idx + 1}"
                bid = RoutineRepository.create_block(
                    conn,
                    {
                        "series_group_id": uuid.uuid4().hex,
                        "title": resolved_title,
                        "area": "study",
                        "weekdays_mask": int(weekdays_mask),
                        "start_minute": start_m,
                        "duration_minutes": focus,
                        "focus_minutes": focus,
                        "break_minutes": pause,
                        "project_id": None,
                        "activity_id": act_id,
                        "counts_as_study": True,
                        "effective_from": eff.isoformat(),
                        "effective_until": None,
                        "created_at_utc": utc_now_iso(),
                    },
                )
                created_ids.append(bid)

        return {
            "reused_count": len(reused_ids),
            "reused_ids": reused_ids,
            "created_ids": created_ids,
            "all_ids": reused_ids + created_ids,
            "conflicts": conflicts,
        }

    def apply_8_study_blocks(
        self,
        weekdays_mask: int = MASK_MON_SAT,
        effective_from: date | None = None,
        focus_minutes: int | None = None,
        break_minutes: int | None = None,
        replace_conflicts: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Alias de compatibilidade; delega para apply_10_study_blocks."""
        return self.apply_10_study_blocks(
            weekdays_mask=weekdays_mask,
            effective_from=effective_from,
            focus_minutes=focus_minutes,
            break_minutes=break_minutes,
            replace_conflicts=replace_conflicts,
            dry_run=dry_run,
        )

    def validate_study_blocks_grid(
        self,
        rows: list[dict[str, Any]],
        break_minutes: int = DEFAULT_TIMER_BREAK_MINUTES,
    ) -> dict[str, Any]:
        """Valida grade editável de blocos de estudo considerando foco = fim - início e pausa reservada."""
        brk = validate_non_negative_int(break_minutes, "Pausa após foco (min)")
        row_errors: dict[int, str] = {}
        spans: list[tuple[int, int, int]] = []
        total_focus = 0
        total_break = 0

        for idx, row in enumerate(rows):
            s_min = row.get("start_minute")
            e_min = row.get("end_minute")
            if s_min is None or e_min is None:
                row_errors[idx] = "Informe início e fim válidos em HH:MM."
                continue
            s_i = int(s_min)
            e_i = int(e_min)
            if not (0 <= s_i < 24 * 60) or not (0 < e_i <= 24 * 60):
                row_errors[idx] = "Horários devem estar entre 00:00 e 24:00."
                continue
            if e_i <= s_i:
                row_errors[idx] = "O fim do foco deve ser posterior ao início."
                continue
            pause = validate_non_negative_int(row.get("break_minutes", brk), "Pausa após foco (min)")
            if e_i + pause > 24 * 60:
                row_errors[idx] = "Horário + pausa ultrapassa 24:00."
                continue
            total_focus += (e_i - s_i)
            total_break += pause
            spans.append((idx, s_i, e_i + pause))

        for a_i in range(len(spans)):
            idx_a, sa, ea = spans[a_i]
            for b_i in range(a_i + 1, len(spans)):
                idx_b, sb, eb = spans[b_i]
                if sa < eb and sb < ea:
                    msg_a = f"Sobrepõe linha {idx_b + 1} ({format_clock_minute(sb)})."
                    msg_b = f"Sobrepõe linha {idx_a + 1} ({format_clock_minute(sa)})."
                    row_errors.setdefault(idx_a, msg_a)
                    row_errors.setdefault(idx_b, msg_b)

        return {
            "valid": len(row_errors) == 0,
            "row_errors": row_errors,
            "total_focus_minutes": total_focus,
            "total_break_minutes": total_break,
        }

    def apply_study_blocks_grid(
        self,
        rows: list[dict[str, Any]],
        weekdays_mask: int = MASK_MON_SAT,
        effective_from: date | None = None,
        break_minutes: int = DEFAULT_TIMER_BREAK_MINUTES,
        replace_conflicts: bool = False,
    ) -> dict[str, Any]:
        """Salva grade de blocos validada de forma atômica e idempotente (sem duplicar ao reaplicar)."""
        if int(weekdays_mask) == 0:
            raise ValueError("Selecione ao menos um dia da semana.")
        brk = validate_non_negative_int(break_minutes, "Pausa após foco (min)")
        val = self.validate_study_blocks_grid(rows, break_minutes=brk)
        if not val["valid"]:
            first_idx = sorted(val["row_errors"].keys())[0]
            raise ValueError(f"Linha {first_idx + 1}: {val['row_errors'][first_idx]}")

        eff = effective_from or self.today()
        eff_iso = eff.isoformat()
        prev_until_iso = (eff - timedelta(days=1)).isoformat()

        all_vigente_study = [
            b for b in self.list_blocks(include_paused=True, study_only=True)
            if not b.get("single_date") and (not b.get("effective_until") or date.fromisoformat(b["effective_until"]) >= eff)
        ]
        active_study = [b for b in all_vigente_study if not b.get("paused")]

        # Associar linhas a blocos existentes (por existing_block_id ou por horário inicial)
        matched_ids: set[int] = set()
        planned_ops: list[tuple[dict | None, dict[str, Any]]] = []
        for row in rows:
            s_min = int(row["start_minute"])
            e_min = int(row["end_minute"])
            focus_min = e_min - s_min
            aid = int(row["activity_id"]) if row.get("activity_id") is not None else None
            det = str(row.get("default_detail") or "").strip()

            target_blk = None
            ex_bid = row.get("existing_block_id")
            if ex_bid is not None:
                target_blk = next((b for b in active_study if int(b["id"]) == int(ex_bid) and int(b["id"]) not in matched_ids), None)
            if target_blk is None:
                target_blk = next(
                    (
                        b for b in active_study
                        if int(b["id"]) not in matched_ids
                        and b.get("start_minute") == s_min
                        and (int(b["weekdays_mask"]) & int(weekdays_mask))
                    ),
                    None,
                )
            if target_blk is not None:
                matched_ids.add(int(target_blk["id"]))
            planned_ops.append(
                (
                    target_blk,
                    {
                        "start_minute": s_min,
                        "duration_minutes": focus_min,
                        "focus_minutes": focus_min,
                        "break_minutes": int(row.get("break_minutes", brk)),
                        "activity_id": aid,
                        "default_detail": det,
                        "weekdays_mask": int(weekdays_mask),
                    },
                )
            )

        # Verificar conflitos contra blocos ativos não reutilizados
        conflicts: list[dict] = []
        for b in active_study:
            if int(b["id"]) in matched_ids:
                continue
            b_s = b.get("start_minute")
            b_foc = int(b.get("focus_minutes") or b.get("duration_minutes") or 0)
            b_brk = int(b.get("break_minutes") or 0)
            if b_s is None or b_foc <= 0:
                continue
            if not (int(b["weekdays_mask"]) & int(weekdays_mask)):
                continue
            b_end = int(b_s) + b_foc + b_brk
            for _, op in planned_ops:
                r_s = int(op["start_minute"])
                r_end = r_s + int(op["focus_minutes"]) + op["break_minutes"]
                if r_s < b_end and int(b_s) < r_end:
                    conflicts.append(b)
                    break

        if conflicts and not replace_conflicts:
            desc = ", ".join(f"{format_clock_minute(c.get('start_minute'))} ({c['title']})" for c in conflicts[:4])
            raise ValueError(f"Conflito com blocos existentes: {desc}. Marque a opção para substituir conflitos.")

        created_ids: list[int] = []
        updated_ids: list[int] = []
        now = utc_now_iso()
        with self.db.transaction() as conn:
            act_names = {int(a["id"]): str(a["name"]) for a in ActivityRepository.list_all(conn, include_archived=True)}
            if replace_conflicts:
                to_replace = [b for b in all_vigente_study if int(b["id"]) not in matched_ids]
                for c in to_replace:
                    cid = int(c["id"])
                    if date.fromisoformat(c["effective_from"]) >= eff:
                        RoutineRepository.soft_delete_block(conn, cid, prev_until_iso, eff_iso)
                    else:
                        RoutineRepository.update_block(conn, cid, {"effective_until": prev_until_iso})
                        conn.execute(
                            "DELETE FROM routine_block_exceptions WHERE block_id = ? AND original_date >= ? AND action != 'completed'",
                            (cid, eff_iso),
                        )

            for target_blk, op in planned_ops:
                aid = op["activity_id"]
                t_name = act_names.get(aid, "Estudo") if aid is not None else "Estudo"
                if target_blk is not None:
                    bid = int(target_blk["id"])
                    orig_from = date.fromisoformat(target_blk["effective_from"])
                    if eff <= orig_from:
                        RoutineRepository.update_block(
                            conn,
                            bid,
                            {
                                "title": t_name,
                                "weekdays_mask": op["weekdays_mask"],
                                "start_minute": op["start_minute"],
                                "duration_minutes": op["duration_minutes"],
                                "focus_minutes": op["focus_minutes"],
                                "break_minutes": op["break_minutes"],
                                "activity_id": aid,
                                "default_detail": op["default_detail"],
                                "effective_from": eff_iso,
                            },
                        )
                        updated_ids.append(bid)
                    else:
                        # Preservar histórico anterior encerrando versão antiga e criando versão vigente
                        RoutineRepository.update_block(conn, bid, {"effective_until": prev_until_iso})
                        new_id = RoutineRepository.create_block(
                            conn,
                            {
                                "series_group_id": target_blk["series_group_id"],
                                "title": t_name,
                                "area": "study",
                                "weekdays_mask": op["weekdays_mask"],
                                "start_minute": op["start_minute"],
                                "duration_minutes": op["duration_minutes"],
                                "focus_minutes": op["focus_minutes"],
                                "break_minutes": op["break_minutes"],
                                "activity_id": aid,
                                "default_detail": op["default_detail"],
                                "counts_as_study": True,
                                "effective_from": eff_iso,
                                "effective_until": None,
                                "created_at_utc": now,
                            },
                        )
                        updated_ids.append(new_id)
                else:
                    new_id = RoutineRepository.create_block(
                        conn,
                        {
                            "series_group_id": uuid.uuid4().hex,
                            "title": t_name,
                            "area": "study",
                            "weekdays_mask": op["weekdays_mask"],
                            "start_minute": op["start_minute"],
                            "duration_minutes": op["duration_minutes"],
                            "focus_minutes": op["focus_minutes"],
                            "break_minutes": op["break_minutes"],
                            "activity_id": aid,
                            "default_detail": op["default_detail"],
                            "counts_as_study": True,
                            "effective_from": eff_iso,
                            "effective_until": None,
                            "created_at_utc": now,
                        },
                    )
                    created_ids.append(new_id)

        return {
            "created_ids": created_ids,
            "updated_ids": updated_ids,
            "all_ids": updated_ids + created_ids,
            "total_focus_minutes": val["total_focus_minutes"],
            "total_break_minutes": val["total_break_minutes"],
        }

    def configure_generic_study_blocks(
        self,
        count: int = DEFAULT_GENERIC_BLOCK_COUNT,
        start_minutes: list[int] | None = None,
        duration_minutes: int = DEFAULT_TIMER_FOCUS_MINUTES,
        weekdays_mask: int = MASK_EVERY_DAY,
        effective_from: date | None = None,
        replace_existing_study: bool = False,
    ) -> list[int]:
        """Mantido por compatibilidade; usa criação de N blocos genéricos de estudo."""
        blk_count = validate_non_negative_int(count, "Quantidade de blocos")
        if blk_count == 0 or blk_count > 20:
            raise ValueError("A quantidade de blocos deve estar entre 1 e 20.")
        dur = validate_non_negative_int(duration_minutes, "Duração de foco")
        if dur <= 0:
            raise ValueError("A duração de foco deve ser positiva.")

        eff = effective_from or self.today()
        times = list(start_minutes) if start_minutes is not None else []
        if not times:
            defaults = list(DEFAULT_GENERIC_BLOCK_START_MINUTES)
            for idx in range(blk_count):
                if idx < len(defaults):
                    times.append(defaults[idx])
                else:
                    last_m = times[-1] if times else 8 * 60
                    times.append(min(23 * 60, last_m + 60))
        if len(times) < blk_count:
            for idx in range(len(times), blk_count):
                times.append(min(23 * 60, (times[-1] if times else 8 * 60) + 60))

        created_ids: list[int] = []
        with self.db.transaction() as conn:
            if replace_existing_study:
                prev_until = (eff - timedelta(days=1)).isoformat()
                for b in RoutineRepository.list_blocks(conn, include_paused=True):
                    if b["area"] == "study" and not b.get("effective_until"):
                        RoutineRepository.update_block(conn, int(b["id"]), {"effective_until": prev_until})

            for idx in range(blk_count):
                s_min = validate_time_minute(times[idx])
                bid = RoutineRepository.create_block(
                    conn,
                    {
                        "series_group_id": uuid.uuid4().hex,
                        "title": f"Bloco de estudo {idx + 1}",
                        "area": "study",
                        "weekdays_mask": int(weekdays_mask),
                        "start_minute": s_min,
                        "duration_minutes": dur,
                        "focus_minutes": dur,
                        "break_minutes": DEFAULT_TIMER_BREAK_MINUTES,
                        "project_id": None,
                        "activity_id": None,
                        "counts_as_study": True,
                        "effective_from": eff.isoformat(),
                        "effective_until": None,
                        "created_at_utc": utc_now_iso(),
                    },
                )
                created_ids.append(bid)
        return created_ids

    # --- Metas semanais de Treino (v5: Calistenia e Cardio) ---
    def list_workout_weekly_goals(self) -> list[dict]:
        with self.db.read() as conn:
            return DailyWorkoutRepository.list_weekly_goals(conn)

    def set_workout_weekly_goal(
        self,
        calisthenics_target: int = DEFAULT_WEEKLY_CALISTHENICS_GOAL,
        cardio_target: int = DEFAULT_WEEKLY_CARDIO_GOAL,
        effective_from: date | None = None,
        enabled: bool = True,
    ) -> int:
        cal_t = validate_non_negative_int(calisthenics_target, "Meta semanal de Calistenia")
        card_t = validate_non_negative_int(cardio_target, "Meta semanal de Cardio")
        if cal_t > 7 or card_t > 7:
            raise ValueError("As metas semanais de treino devem ficar entre 0 e 7 dias.")
        eff = (effective_from or self.today()).isoformat()
        with self.db.transaction() as conn:
            return DailyWorkoutRepository.upsert_weekly_goal(
                conn, eff, cal_t, card_t, enabled, utc_now_iso()
            )

    def get_workout_weekly_goal_for_week(
        self,
        week_monday: date,
        weekly_goals: list[dict] | None = None,
    ) -> tuple[int, int, bool]:
        """Retorna (calisthenics_target, cardio_target, enabled) vigente para a semana [seg..dom]."""
        rows = weekly_goals if weekly_goals is not None else self.list_workout_weekly_goals()
        week_sun_iso = (week_monday + timedelta(days=6)).isoformat()
        applicable = [r for r in rows if str(r["effective_from"]) <= week_sun_iso]
        if not applicable:
            return 0, 0, False
        latest = applicable[-1]
        return int(latest["calisthenics_target"]), int(latest["cardio_target"]), bool(latest["enabled"])

    # --- Metas de Sono (separadas dos checks antigos de recovery) ---
    def list_sleep_goals(self) -> list[dict]:
        with self.db.read() as conn:
            return RoutineRepository.list_sleep_goals(conn)

    def set_sleep_goal(
        self,
        target_minutes: int,
        effective_from: date | None = None,
        enabled: bool = True,
        weekdays_mask: int = MASK_EVERY_DAY,
    ) -> int:
        val = validate_non_negative_int(target_minutes, "Meta de sono (minutos)")
        eff = effective_from or self.today()
        with self.db.transaction() as conn:
            return RoutineRepository.upsert_sleep_goal(
                conn, eff.isoformat(), weekdays_mask, val, enabled, utc_now_iso()
            )

    def get_sleep_goal_for_date(self, target_date: date) -> int:
        with self.db.read() as conn:
            day_state = RoutineRepository.get_day_plan_state(conn, target_date.isoformat())
            if day_state and day_state.get("sleep_goal_minutes") is not None:
                return int(day_state["sleep_goal_minutes"])
            versions = RoutineRepository.list_sleep_goals(conn)
        applicable = [v for v in versions if date.fromisoformat(v["effective_from"]) <= target_date]
        if not applicable:
            return 0
        latest = applicable[-1]
        if not latest["enabled"] or not mask_includes_date(int(latest["weekdays_mask"]), target_date):
            return 0
        return int(latest["target_minutes"])

    def get_weekly_routine_summary(self, ref_date: date | None = None) -> list[dict[str, Any]]:
        """Retorna resumo dos 7 dias da semana em ordem cronológica com foco separado das pausas."""
        base = ref_date or self.today()
        monday = base - timedelta(days=base.weekday())
        blocks = self.list_blocks(include_paused=False)
        out: list[dict[str, Any]] = []
        for idx in range(7):
            d = monday + timedelta(days=idx)
            day_items: list[dict] = []
            focus_mins = 0
            break_mins = 0
            block_count = 0
            for b in blocks:
                eff_from = date.fromisoformat(b["effective_from"])
                eff_until = date.fromisoformat(b["effective_until"]) if b.get("effective_until") else None
                if d < eff_from or (eff_until and d > eff_until):
                    continue
                if b.get("single_date"):
                    if b["single_date"] != d.isoformat():
                        continue
                elif not mask_includes_date(int(b["weekdays_mask"]), d):
                    continue
                day_items.append(b)
                if b["area"] == "study" and b.get("counts_as_study", 1):
                    f_m = int(b.get("focus_minutes") or b["duration_minutes"])
                    b_m = int(b.get("break_minutes") or 0)
                    focus_mins += f_m
                    break_mins += b_m
                    block_count += 1
            day_items.sort(key=lambda x: (x.get("start_minute") if x.get("start_minute") is not None else 9999, x["title"]))
            out.append(
                {
                    "weekday_index": idx,
                    "date": d,
                    "blocks": day_items,
                    "block_count": block_count,
                    "focus_minutes": focus_mins,
                    "break_minutes": break_mins,
                }
            )
        return out

    def list_area_goals(self, area: str | None = None) -> list[dict]:
        with self.db.read() as conn:
            return RoutineRepository.list_area_goals(conn, area=area)

    def set_area_goal(
        self,
        area: str,
        target_value: int,
        unit: str,
        weekdays_mask: int = MASK_EVERY_DAY,
        effective_from: date | None = None,
        enabled: bool = True,
        criterion: str = "",
    ) -> int:
        val = validate_non_negative_int(target_value, "Meta")
        eff = effective_from or self.today()
        with self.db.transaction() as conn:
            return RoutineRepository.upsert_area_goal(
                conn,
                area=area,
                effective_from_iso=eff.isoformat(),
                weekdays_mask=int(weekdays_mask),
                target_value=val,
                unit=unit,
                enabled=enabled,
                criterion=criterion,
                created_at_utc=utc_now_iso(),
            )

    def set_area_enabled(self, area: str, enabled: bool, effective_from: date | None = None) -> int:
        eff = effective_from or self.today()
        goals = self.list_area_goals(area)
        latest = next((g for g in reversed(goals) if date.fromisoformat(g["effective_from"]) <= eff), None)
        target = int(latest["target_value"]) if latest else 1
        unit = latest["unit"] if latest else "units"
        mask = int(latest["weekdays_mask"]) if latest else MASK_EVERY_DAY
        criterion = latest["criterion"] if latest else ""
        return self.set_area_goal(
            area=area,
            target_value=target,
            unit=unit,
            weekdays_mask=mask,
            effective_from=eff,
            enabled=enabled,
            criterion=criterion,
        )

    def create_custom_habit(
        self,
        name: str,
        unit: str,
        target_value: int,
        weekdays_mask: int = MASK_EVERY_DAY,
        linked_area: str | None = None,
        effective_from: date | None = None,
    ) -> int:
        clean = validate_required_name(name, "Nome do hábito")
        val = validate_non_negative_int(target_value, "Meta do hábito")
        eff = (effective_from or self.today()).isoformat()
        with self.db.transaction() as conn:
            hid = HabitRepository.create_habit(conn, clean, unit, linked_area, utc_now_iso())
            HabitRepository.set_habit_goal(conn, hid, eff, weekdays_mask, val)
            return hid

    def list_custom_habits(self) -> list[dict]:
        with self.db.read() as conn:
            habits = HabitRepository.list_habits(conn)
            goals = HabitRepository.list_habit_goals(conn)
        by_h: dict[int, list[dict]] = {}
        for g in goals:
            by_h.setdefault(int(g["habit_id"]), []).append(g)
        for h in habits:
            h["goals"] = by_h.get(int(h["id"]), [])
        return habits

    def apply_suggested_routine_template(
        self,
        effective_from: date | None = None,
        hydration_ml: int = DEFAULT_HYDRATION_GOAL_ML,
        meals_target: int = DEFAULT_NUTRITION_GOAL,
        workout_mask: int = MASK_MON_WED_FRI,
        recovery_mask: int = MASK_EVERY_DAY,
    ) -> dict[str, int]:
        """Aplica o modelo opcional de rotina descrito na especificação (somente por escolha do usuário)."""
        eff = effective_from or self.today()
        created_projects = 0
        created_blocks = 0

        with self.db.transaction() as conn:
            for act_name in DEFAULT_ACTIVITIES:
                self._resolve_or_create_default_activity(conn, act_name)

            existing_blocks = RoutineRepository.list_blocks(conn, include_paused=True)
            existing_slots = {
                (str(b["area"]), b.get("start_minute"))
                for b in existing_blocks
                if not b.get("effective_until") or date.fromisoformat(b["effective_until"]) >= eff
            }

            for b_def in SUGGESTED_ROUTINE_BLOCKS:
                if (b_def["area"], b_def["start_minute"]) in existing_slots:
                    continue
                act_id = None
                title = b_def["title"]
                if b_def.get("activity_name"):
                    act_id, resolved_title = self._resolve_or_create_default_activity(
                        conn, str(b_def["activity_name"])
                    )
                    if act_id is not None:
                        title = resolved_title
                RoutineRepository.create_block(
                    conn,
                    {
                        "series_group_id": uuid.uuid4().hex,
                        "title": title,
                        "area": b_def["area"],
                        "weekdays_mask": b_def["weekdays_mask"],
                        "start_minute": b_def["start_minute"],
                        "duration_minutes": b_def["duration_minutes"],
                        "focus_minutes": b_def.get("focus_minutes", b_def["duration_minutes"]),
                        "break_minutes": b_def.get("break_minutes", 0),
                        "activity_id": act_id,
                        "counts_as_study": True,
                        "effective_from": eff.isoformat(),
                        "effective_until": None,
                        "created_at_utc": utc_now_iso(),
                    },
                )
                created_blocks += 1

            # Metas iniciais por área
            RoutineRepository.upsert_area_goal(
                conn, "hydration", eff.isoformat(), MASK_EVERY_DAY, hydration_ml, "ml", True, "", utc_now_iso()
            )
            RoutineRepository.upsert_area_goal(
                conn, "nutrition", eff.isoformat(), MASK_EVERY_DAY, meals_target, "meals", True, "", utc_now_iso()
            )
            RoutineRepository.upsert_area_goal(
                conn, "workout", eff.isoformat(), workout_mask, DEFAULT_WORKOUT_GOAL, "sessions", True, "", utc_now_iso()
            )
            RoutineRepository.upsert_area_goal(
                conn, "recovery", eff.isoformat(), recovery_mask, 1, "check", True, "rest", utc_now_iso()
            )
            DailyWorkoutRepository.upsert_weekly_goal(
                conn,
                eff.isoformat(),
                DEFAULT_WEEKLY_CALISTHENICS_GOAL,
                DEFAULT_WEEKLY_CARDIO_GOAL,
                True,
                utc_now_iso(),
            )
            PreferencesRepository.set_many(conn, {"onboarding_completed": True})

        prefs = self.get_preferences()
        prefs["onboarding_completed"] = True
        self._write_prefs_file(prefs)
        return {"projects": created_projects, "blocks": created_blocks}

    def mark_onboarding_empty(self) -> None:
        self.update_preferences({"onboarding_completed": True})

    def compute_goal_for_date(
        self,
        area: str,
        target_date: date,
        goals_rows: list[dict],
        blocks: list[dict],
        block_exceptions: dict[int, dict[date, dict]],
        prefs: dict[str, Any],
        day_plan_states: dict[str, dict] | None = None,
        day_overrides: dict[tuple[str, int], dict] | None = None,
    ) -> tuple[int, str]:
        """Calcula a meta vigente para uma área em uma data específica."""
        d_iso = target_date.isoformat()
        dps = (day_plan_states or {}).get(d_iso)

        if area == "study":
            return self._compute_study_goal_for_date(
                target_date, blocks, block_exceptions, prefs, dps=dps, day_overrides=day_overrides
            ), "minutes"

        if area == "hydration" and dps and dps.get("hydration_goal_ml") is not None:
            return int(dps["hydration_goal_ml"]), "ml"
        if area == "nutrition" and dps and dps.get("nutrition_goal") is not None:
            return int(dps["nutrition_goal"]), "meals"
        if area == "workout":
            if dps and dps.get("workout_goal") is not None:
                return int(dps["workout_goal"]), "sessions"
            if prefs.get("workout_goal_mode", "follow_routine") == "follow_routine":
                planned_wk = self._count_scheduled_blocks_for_area("workout", target_date, blocks, block_exceptions)
                return planned_wk, "sessions"

        # Metas versionadas por vigência (area_goals)
        applicable = [
            g for g in goals_rows
            if g["area"] == area and date.fromisoformat(g["effective_from"]) <= target_date
        ]
        if not applicable:
            return 0, "units"
        latest = applicable[-1]
        if not latest["enabled"]:
            return 0, str(latest["unit"])
        if not mask_includes_date(int(latest["weekdays_mask"]), target_date):
            return 0, str(latest["unit"])
        if area == "recovery" and prefs.get("recovery_criterion") == "sleep":
            return int(prefs.get("sleep_goal_minutes", DEFAULT_SLEEP_GOAL_MINUTES)), "minutes"
        return int(latest["target_value"]), str(latest["unit"])

    def _count_scheduled_blocks_for_area(
        self,
        area: str,
        target_date: date,
        blocks: list[dict],
        block_exceptions: dict[int, dict[date, dict]],
    ) -> int:
        cnt = 0
        for b in blocks:
            if b["area"] != area or b.get("paused") or b.get("deleted"):
                continue
            eff_from = date.fromisoformat(b["effective_from"])
            eff_until = date.fromisoformat(b["effective_until"]) if b.get("effective_until") else None
            if target_date < eff_from or (eff_until and target_date > eff_until):
                continue
            b_exc = block_exceptions.get(int(b["id"]), {})
            scheduled = (
                b["single_date"] == target_date.isoformat()
                if b.get("single_date")
                else mask_includes_date(int(b["weekdays_mask"]), target_date)
            )
            if scheduled:
                exc = b_exc.get(target_date)
                if not (exc and exc["action"] in ("cancelled", "rescheduled")):
                    cnt += 1
            for _, exc in b_exc.items():
                if exc["action"] == "rescheduled" and exc.get("moved_to_date") == target_date.isoformat():
                    cnt += 1
        return cnt

    def _compute_study_goal_for_date(
        self,
        target_date: date,
        blocks: list[dict],
        block_exceptions: dict[int, dict[date, dict]],
        prefs: dict[str, Any],
        dps: dict | None = None,
        day_overrides: dict[tuple[str, int], dict] | None = None,
    ) -> int:
        d_iso = target_date.isoformat()
        customized = bool(dps and dps.get("study_plan_customized"))
        ovr_map = day_overrides or {}

        total_planned = 0
        for b in blocks:
            if b["area"] != "study" or b.get("paused") or b.get("deleted"):
                continue

            eff_from = date.fromisoformat(b["effective_from"])
            eff_until = date.fromisoformat(b["effective_until"]) if b.get("effective_until") else None
            if target_date < eff_from or (eff_until and target_date > eff_until):
                continue

            bid = int(b["id"])
            ovr = ovr_map.get((d_iso, bid))
            b_exc = block_exceptions.get(bid, {})
            scheduled_today = (
                b["single_date"] == d_iso
                if b.get("single_date")
                else mask_includes_date(int(b["weekdays_mask"]), target_date)
            )

            def effective_focus(exc_row: dict | None) -> int:
                if ovr and ovr.get("override_focus_minutes") is not None:
                    return int(ovr["override_focus_minutes"])
                if exc_row and exc_row.get("override_duration_minutes") is not None:
                    return int(exc_row["override_duration_minutes"])
                return int(b.get("focus_minutes") or b["duration_minutes"])

            def included_in_day_goal() -> bool:
                if ovr and ovr.get("included_in_goal") is not None:
                    return bool(ovr["included_in_goal"])
                if customized:
                    return False  # Dia foi planejado explicitamente e este bloco não foi selecionado
                return bool(b.get("counts_as_study", 1))

            if scheduled_today:
                exc = b_exc.get(target_date)
                if exc and exc["action"] in ("cancelled", "rescheduled"):
                    pass
                elif included_in_day_goal():
                    total_planned += effective_focus(exc)

            for _, exc in b_exc.items():
                if exc["action"] == "rescheduled" and exc.get("moved_to_date") == d_iso:
                    if included_in_day_goal():
                        total_planned += effective_focus(exc)

        return total_planned
