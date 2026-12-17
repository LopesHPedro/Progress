"""Widget de retorno discreto, desfazer e marco opcional respeitando redução de movimento."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402


class FeedbackBanner(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.add_css_class("feedback-bar")
        self.set_visible(False)

        self.label = Gtk.Label(xalign=0.0)
        self.label.set_hexpand(True)
        self.label.set_wrap(True)
        self.append(self.label)

        self.undo_btn = Gtk.Button(label="Desfazer")
        self.undo_btn.set_visible(False)
        self.undo_btn.connect("clicked", self._on_undo)
        self.append(self.undo_btn)

        self.close_btn = Gtk.Button(label="Fechar")
        self.close_btn.add_css_class("flat")
        self.close_btn.connect("clicked", lambda *_: self.dismiss())
        self.append(self.close_btn)

        self._undo_cb: Callable[[], None] | None = None
        self._timer_id: int | None = None

    def show_message(
        self,
        text: str,
        undo_cb: Callable[[], None] | None = None,
        timeout_ms: int = 5500,
    ) -> None:
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None
        self.label.set_text(text)
        self._undo_cb = undo_cb
        self.undo_btn.set_visible(undo_cb is not None)
        self.set_visible(True)
        if timeout_ms > 0:
            self._timer_id = GLib.timeout_add(timeout_ms, self._auto_hide)

    def _auto_hide(self) -> bool:
        self._timer_id = None
        self.dismiss()
        return False

    def _on_undo(self, _btn: Gtk.Button) -> None:
        cb = self._undo_cb
        self.dismiss()
        if cb:
            cb()

    def dismiss(self) -> None:
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None
        self._undo_cb = None
        self.set_visible(False)
