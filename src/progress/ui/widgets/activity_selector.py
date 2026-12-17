"""Seletor suspenso convencional de Atividade (vinculado por ID), Descrição opcional e controle 24h HH:MM."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from progress.domain.dates import format_clock_minute
from progress.services.container import AppContainer


class ActivitySelectorWidget(Gtk.Box):
    """Seletor suspenso (Gtk.DropDown) de Atividade por ID com opção opcional de Descrição."""

    def __init__(
        self,
        container: AppContainer,
        initial_activity_id: int | None = None,
        initial_detail: str = "",
        show_detail: bool = True,
        allow_none: bool = True,
        none_label: str = "Escolher depois (em Hoje)",
        compact: bool = False,
        on_changed: Callable[[int | None], None] | None = None,
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.HORIZONTAL if compact else Gtk.Orientation.VERTICAL,
            spacing=6,
        )
        self.container = container
        self.selected_activity_id: int | None = int(initial_activity_id) if initial_activity_id is not None else None
        self.allow_none = allow_none
        self.none_label = none_label
        self.on_changed = on_changed
        self._option_ids: list[int | None] = []
        self._suppress = False

        self.dropdown = Gtk.DropDown()
        self.dropdown.set_hexpand(True)
        self.dropdown.connect("notify::selected", self._on_dropdown_selected)
        self.append(self.dropdown)

        self.detail_entry: Gtk.Entry | None = None
        if show_detail:
            if compact:
                self.detail_entry = Gtk.Entry(placeholder_text="Descrição opcional")
                self.detail_entry.set_hexpand(True)
                self.detail_entry.set_text(initial_detail or "")
                self.append(self.detail_entry)
            else:
                lbl = Gtk.Label(label="Descrição (opcional):", xalign=0.0)
                lbl.add_css_class("muted")
                self.append(lbl)
                self.detail_entry = Gtk.Entry(
                    placeholder_text="Ex.: Exercícios, Escrita, Conversação, Desenvolvimento"
                )
                self.detail_entry.set_text(initial_detail or "")
                self.append(self.detail_entry)

        self.reload_activities()

    def reload_activities(self, preserve_id: int | None = None) -> None:
        target_id = int(preserve_id) if preserve_id is not None else self.selected_activity_id
        acts = self.container.routine.list_activities(include_archived=False)
        labels: list[str] = []
        ids: list[int | None] = []
        if self.allow_none or not acts:
            labels.append(self.none_label)
            ids.append(None)
        for a in acts:
            labels.append(str(a["name"]))
            ids.append(int(a["id"]))

        self._suppress = True
        try:
            self._option_ids = ids
            self.dropdown.set_model(Gtk.StringList.new(labels))
            if target_id is not None and target_id in ids:
                idx = ids.index(target_id)
                self.dropdown.set_selected(idx)
                self.selected_activity_id = target_id
            else:
                self.dropdown.set_selected(0)
                self.selected_activity_id = ids[0] if ids else None
        finally:
            self._suppress = False

    def _on_dropdown_selected(self, dd: Gtk.DropDown, *_args) -> None:
        if self._suppress:
            return
        idx = int(dd.get_selected())
        if 0 <= idx < len(self._option_ids):
            self.selected_activity_id = self._option_ids[idx]
        else:
            self.selected_activity_id = None
        if self.on_changed:
            self.on_changed(self.selected_activity_id)

    def set_selected_activity_id(self, activity_id: int | None) -> None:
        self.selected_activity_id = int(activity_id) if activity_id is not None else None
        self.reload_activities(preserve_id=self.selected_activity_id)

    def get_selected_activity_id(self) -> int | None:
        return self.selected_activity_id

    def get_selected_activity_name(self) -> str | None:
        if self.selected_activity_id is None:
            return None
        acts = {int(a["id"]): str(a["name"]) for a in self.container.routine.list_activities(include_archived=True)}
        return acts.get(int(self.selected_activity_id))

    def get_detail(self) -> str:
        return self.detail_entry.get_text().strip() if self.detail_entry is not None else ""

    def set_detail(self, text: str) -> None:
        if self.detail_entry is not None:
            self.detail_entry.set_text(text or "")


class Time24hControl(Gtk.Box):
    """Relógio digital 24 horas (HH:MM) editável por teclado ou controles +/-."""

    def __init__(
        self,
        initial_minute: int = 8 * 60,
        allow_2400: bool = False,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.allow_2400 = allow_2400
        self.on_changed = on_changed
        self._suppress = False

        max_h = 24 if allow_2400 else 23
        self.hour_spin = Gtk.SpinButton.new_with_range(0, max_h, 1)
        self.hour_spin.set_wrap(True)
        self.hour_spin.set_numeric(False)
        self.hour_spin.set_width_chars(3)
        self.hour_spin.set_max_width_chars(3)
        self.hour_spin.set_update_policy(Gtk.SpinButtonUpdatePolicy.IF_VALID)
        self.hour_spin.connect("output", self._fmt_zero_pad)

        sep = Gtk.Label(label=":")
        sep.add_css_class("mono-num")

        self.min_spin = Gtk.SpinButton.new_with_range(0, 59, 5)
        self.min_spin.set_wrap(True)
        self.min_spin.set_numeric(False)
        self.min_spin.set_width_chars(3)
        self.min_spin.set_max_width_chars(3)
        self.min_spin.set_update_policy(Gtk.SpinButtonUpdatePolicy.IF_VALID)
        self.min_spin.connect("output", self._fmt_zero_pad)

        self.hour_spin.connect("value-changed", self._emit_changed)
        self.min_spin.connect("value-changed", self._emit_changed)
        self.hour_spin.connect("changed", self._emit_changed)
        self.min_spin.connect("changed", self._emit_changed)

        self.append(self.hour_spin)
        self.append(sep)
        self.append(self.min_spin)
        self.set_minute(initial_minute)

    @staticmethod
    def _fmt_zero_pad(spin: Gtk.SpinButton) -> bool:
        val = int(round(spin.get_adjustment().get_value()))
        spin.set_text(f"{val:02d}")
        return True

    def _emit_changed(self, *_args) -> None:
        if self._suppress:
            return
        if self.allow_2400 and int(self.hour_spin.get_value()) == 24 and int(self.min_spin.get_value()) != 0:
            self._suppress = True
            self.min_spin.set_value(0)
            self._suppress = False
        if self.on_changed:
            self.on_changed()

    def set_minute(self, minute: int | None) -> None:
        val = 0 if minute is None else max(0, min(24 * 60 if self.allow_2400 else 23 * 60 + 59, int(minute)))
        hh, mm = divmod(val, 60)
        self._suppress = True
        try:
            self.hour_spin.set_value(hh)
            self.min_spin.set_value(mm)
        finally:
            self._suppress = False

    def get_minute(self) -> int | None:
        """Retorna minuto do dia (0..1439 ou 1440 se allow_2400) ou None se texto digitado for inválido."""
        h_raw = self.hour_spin.get_text().strip()
        m_raw = self.min_spin.get_text().strip()
        if not h_raw.isdigit() or not m_raw.isdigit():
            return None
        hh = int(h_raw)
        mm = int(m_raw)
        max_h = 24 if self.allow_2400 else 23
        if not (0 <= hh <= max_h and 0 <= mm <= 59):
            return None
        if hh == 24 and mm != 0:
            return None
        return hh * 60 + mm

    def get_text(self) -> str:
        m = self.get_minute()
        return format_clock_minute(m) if m is not None else f"{self.hour_spin.get_text()}:{self.min_spin.get_text()}"
