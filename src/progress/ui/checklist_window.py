"""Compact view of today's food, water and workouts."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
from collections.abc import Callable

import gi

from gi.repository import Gdk, GLib, Gtk

from progress.constants import DEFAULT_WATER_SHORTCUTS_ML, WORKOUT_MODALITIES
from progress.domain.dates import format_int_br
from progress.services.container import AppContainer


class ChecklistWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, container: AppContainer, on_changed: Callable[[], None]) -> None:
        super().__init__(application=app, title="Checklist de hoje — Progress")
        self.container = container
        self.on_changed = on_changed
        self.day = container.routine.today()
        self.syncing = False
        self.meals: dict[tuple[str, str, str], Gtk.CheckButton] = {}
        self.workouts: dict[str, Gtk.CheckButton] = {}
        self.add_css_class("progress-root")
        self.add_css_class("desktop-checklist")
        self.set_default_size(354, 558)

        header = Gtk.HeaderBar()
        header.set_decoration_layout(":close")
        header.set_title_widget(Gtk.Label(label="Checklist de hoje"))
        self.set_titlebar(header)
        close = Gtk.ShortcutController()
        close.add_shortcut(
            Gtk.Shortcut.new(Gtk.KeyvalTrigger.new(Gdk.KEY_Escape, 0), Gtk.CallbackAction.new(self._escape))
        )
        self.add_controller(close)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for edge in ("top", "bottom", "start", "end"):
            getattr(body, f"set_margin_{edge}")(12)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(body)
        self.set_child(scroll)

        hydration = self._section(body, "Água")
        self.water_amount = Gtk.Label(xalign=0)
        self.water_amount.add_css_class("mono-num")
        hydration.append(self.water_amount)
        self.water_bar = Gtk.ProgressBar()
        hydration.append(self.water_bar)
        self.water_button = Gtk.Button()
        self.water_button.connect("clicked", self._add_water)
        hydration.append(self.water_button)

        food = self._section(body, "Alimentação")
        self.meal_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        food.append(self.meal_list)
        self.meal_count = Gtk.Label(xalign=0)
        self.meal_count.add_css_class("muted")
        food.append(self.meal_count)

        workout = self._section(body, "Treino")
        workout_grid = Gtk.Grid(column_spacing=8, row_spacing=2, column_homogeneous=True)
        workout.append(workout_grid)
        for index, (key, name) in enumerate(WORKOUT_MODALITIES):
            check = Gtk.CheckButton(label=name)
            check.connect("toggled", self._toggle_workout, key)
            workout_grid.attach(check, index % 2, index // 2, 1, 1)
            self.workouts[key] = check

        self.feedback = Gtk.Label(xalign=0, wrap=True)
        self.feedback.set_visible(False)
        self.feedback.add_css_class("muted")
        body.append(self.feedback)
        self.connect("notify::is-active", self._on_focus)
        self.connect("map", self._on_map)

    @staticmethod
    def _section(parent: Gtk.Box, title: str) -> Gtk.Box:
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        section.add_css_class("surface-card")
        label = Gtk.Label(label=title, xalign=0)
        label.add_css_class("section-title")
        section.append(label)
        parent.append(section)
        return section

    def _escape(self, *_args) -> bool:
        self.close()
        return True

    def _on_focus(self, *_args) -> None:
        if self.is_active():
            self.refresh()

    def _on_map(self, *_args) -> None:
        GLib.timeout_add(120, self._place_near_card)

    def _place_near_card(self) -> bool:
        surface = self.get_surface()
        manager = shutil.which("wmctrl")
        if not self.get_mapped() or not manager:
            return GLib.SOURCE_REMOVE
        try:
            gi.require_version("GdkX11", "4.0")
            from gi.repository import GdkX11
            if not isinstance(surface, GdkX11.X11Surface):
                return GLib.SOURCE_REMOVE
            windows = subprocess.check_output([manager, "-lGx"], text=True, timeout=1)
            for line in windows.splitlines():
                row = line.split(None, 8)
                if len(row) == 9 and row[6] == "Conky.Conky" and row[8] == "ProgressConky":
                    x, y, width = map(int, row[2:5])
                    subprocess.run(
                        [manager, "-ir", hex(surface.get_xid()), "-e", f"0,{x + width + 12},{y},-1,-1"],
                        timeout=1, check=False,
                    )
                    break
        except (ImportError, OSError, ValueError, subprocess.SubprocessError):
            pass
        return GLib.SOURCE_REMOVE

    def refresh(self) -> None:
        self.day = self.container.routine.today()
        overview = self.container.today.get_day_overview(self.day)
        preferences = self.container.routine.get_preferences()
        shortcuts = preferences.get("water_shortcuts_ml") or DEFAULT_WATER_SHORTCUTS_ML
        self.cup_ml = int(shortcuts[0])
        self.water_button.set_label(f"+1 copo · {format_int_br(self.cup_ml)} ml")
        total, goal = int(overview["water_total_ml"]), int(overview["hydration_goal_ml"])
        suffix = f" / {format_int_br(goal)} ml" if goal > 0 else " ml"
        self.water_amount.set_text(format_int_br(total) + suffix)
        self.water_bar.set_fraction(min(1.0, total / goal) if goal > 0 else 0.0)
        self.water_bar.set_visible(goal > 0)

        slots = overview["meal_slots"]
        keys = [(slot["key"], slot["name"], slot["time"]) for slot in slots]
        self.syncing = True
        try:
            if keys != list(self.meals):
                for check in self.meals.values():
                    self.meal_list.remove(check)
                self.meals.clear()
                for key, name, time in keys:
                    check = Gtk.CheckButton(label=f"{time} · {name}" if time else name)
                    check.connect("toggled", self._toggle_meal, key, name)
                    self.meals[(key, name, time)] = check
                    self.meal_list.append(check)
            for key, slot in zip(keys, slots):
                self.meals[key].set_active(slot["checked"])
            self.meal_count.set_text(f"{len(overview['meal_logs'])} / {overview['nutrition_goal']} refeições")
            for key, check in self.workouts.items():
                check.set_active(key in overview["workout_marks"])
        finally:
            self.syncing = False

    def _show_feedback(self, text: str) -> None:
        self.feedback.set_label(text)
        self.feedback.set_visible(True)

    def _update_day(self, change: Callable[[], None], message: str) -> None:
        if self.syncing:
            return
        if self.day != self.container.routine.today():
            self.refresh()
            self._show_feedback("O dia mudou. Confira o checklist de hoje.")
            return
        try:
            change()
        except (OSError, sqlite3.Error, ValueError):
            self.container.logger.exception("Falha ao registrar uma ação no checklist")
            self.refresh()
            self._show_feedback("Não foi possível salvar. Tente novamente.")
        else:
            self.refresh()
            self.on_changed()
            self._show_feedback(message)

    def _add_water(self, _button: Gtk.Button) -> None:
        self._update_day(lambda: self.container.body.log_water(self.cup_ml, self.day), "Copo registrado.")

    def _toggle_meal(self, check: Gtk.CheckButton, key: str, name: str) -> None:
        self._update_day(
            lambda: self.container.today.toggle_meal_slot(self.day, key, name, check.get_active()),
            "Alimentação atualizada.",
        )

    def _toggle_workout(self, check: Gtk.CheckButton, key: str) -> None:
        self._update_day(
            lambda: self.container.body.toggle_workout_modality(self.day, key, check.get_active()),
            "Treino atualizado.",
        )
