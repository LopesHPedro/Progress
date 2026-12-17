"""Widget editor e visualizador passivo de Markdown com confirmação explícita para links."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from progress.domain.markdown_parser import extract_external_links, parse_markdown_blocks, strip_inline_markup_preview


class MarkdownNotePanel(Gtk.Box):
    def __init__(
        self,
        on_save: Callable[[str, str], None],
        parent_window_getter: Callable[[], Gtk.Window | None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.on_save = on_save
        self.parent_window_getter = parent_window_getter
        self._autosave_id: int | None = None
        self._loading = False

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.title_entry = Gtk.Entry()
        self.title_entry.set_placeholder_text("Título da nota")
        self.title_entry.set_hexpand(True)
        self.title_entry.connect("changed", self._schedule_autosave)
        top.append(self.title_entry)

        self.mode_btn = Gtk.ToggleButton(label="Visualizar")
        self.mode_btn.connect("toggled", self._on_toggle_preview)
        top.append(self.mode_btn)

        self.save_btn = Gtk.Button(label="Salvar")
        self.save_btn.add_css_class("primary-action")
        self.save_btn.connect("clicked", lambda *_: self.trigger_save())
        top.append(self.save_btn)
        self.append(top)

        self.status_lbl = Gtk.Label(label="Salvo", xalign=0.0)
        self.status_lbl.add_css_class("muted")

        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status_row.append(self.status_lbl)
        self.copy_pending_btn = Gtk.Button(label="Copiar texto pendente")
        self.copy_pending_btn.set_visible(False)
        self.copy_pending_btn.connect("clicked", self._on_copy_pending)
        status_row.append(self.copy_pending_btn)
        self.append(status_row)

        self.stack = Gtk.Stack()
        self.stack.set_vexpand(True)

        edit_scroll = Gtk.ScrolledWindow()
        edit_scroll.set_vexpand(True)
        self.text_view = Gtk.TextView()
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.text_view.set_monospace(False)
        self.text_view.get_buffer().connect("changed", self._schedule_autosave)
        edit_scroll.set_child(self.text_view)
        self.stack.add_named(edit_scroll, "edit")

        prev_scroll = Gtk.ScrolledWindow()
        prev_scroll.set_vexpand(True)
        self.preview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.preview_box.set_margin_top(8)
        self.preview_box.set_margin_bottom(8)
        self.preview_box.set_margin_start(8)
        self.preview_box.set_margin_end(8)
        prev_scroll.set_child(self.preview_box)
        self.stack.add_named(prev_scroll, "preview")

        self.append(self.stack)

    def load_note(self, title: str, body_markdown: str) -> None:
        self._loading = True
        try:
            self.cancel_pending_autosave()
            self.title_entry.set_text(title)
            self.text_view.get_buffer().set_text(body_markdown)
            self.status_lbl.set_text("Salvo")
            self.copy_pending_btn.set_visible(False)
            if self.mode_btn.get_active():
                self._render_preview()
        finally:
            self._loading = False

    def get_values(self) -> tuple[str, str]:
        buf = self.text_view.get_buffer()
        start, end = buf.get_bounds()
        return self.title_entry.get_text(), buf.get_text(start, end, True)

    def cancel_pending_autosave(self) -> None:
        if self._autosave_id is not None:
            GLib.source_remove(self._autosave_id)
            self._autosave_id = None

    def flush_pending(self) -> None:
        if self._autosave_id is not None:
            self.cancel_pending_autosave()
            self.trigger_save()

    def _schedule_autosave(self, *_args) -> None:
        if self._loading:
            return
        self.status_lbl.set_text("Editando...")
        self.cancel_pending_autosave()
        self._autosave_id = GLib.timeout_add(700, self._on_autosave_timer)

    def _on_autosave_timer(self) -> bool:
        self._autosave_id = None
        self.trigger_save()
        return False

    def trigger_save(self) -> None:
        title, body = self.get_values()
        if not title.strip():
            self.status_lbl.set_text("Erro: informe um título antes de salvar.")
            return
        self.status_lbl.set_text("Salvando...")
        try:
            self.on_save(title, body)
            self.status_lbl.set_text("Salvo")
            self.copy_pending_btn.set_visible(False)
        except Exception as exc:
            self.status_lbl.set_text(f"Erro ao salvar: {exc}")
            self.copy_pending_btn.set_visible(True)

    def _on_copy_pending(self, _btn: Gtk.Button) -> None:
        title, body = self.get_values()
        clipboard = self.get_clipboard()
        clipboard.set(f"# {title}\n\n{body}")
        self.status_lbl.set_text("Texto pendente copiado para a área de transferência.")

    def _on_toggle_preview(self, btn: Gtk.ToggleButton) -> None:
        if btn.get_active():
            self._render_preview()
            self.stack.set_visible_child_name("preview")
        else:
            self.stack.set_visible_child_name("edit")

    def _render_preview(self) -> None:
        while True:
            ch = self.preview_box.get_first_child()
            if ch is None:
                break
            self.preview_box.remove(ch)

        _, body = self.get_values()
        blocks = parse_markdown_blocks(body)
        for blk in blocks:
            if blk.kind in ("h1", "h2", "h3"):
                lbl = Gtk.Label(label=strip_inline_markup_preview(blk.text), xalign=0.0)
                lbl.add_css_class("page-title" if blk.kind == "h1" else "section-title")
                lbl.set_wrap(True)
                self.preview_box.append(lbl)
            elif blk.kind == "code":
                frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                frame.add_css_class("surface-card")
                lbl = Gtk.Label(label=blk.text, xalign=0.0)
                lbl.set_selectable(True)
                lbl.set_wrap(True)
                frame.append(lbl)
                self.preview_box.append(frame)
            elif blk.kind == "checklist":
                mark = "[x]" if blk.checked else "[ ]"
                lbl = Gtk.Label(label=f"{mark} {strip_inline_markup_preview(blk.text)}", xalign=0.0)
                lbl.set_wrap(True)
                self.preview_box.append(lbl)
            elif blk.kind == "bullet":
                lbl = Gtk.Label(label=f"• {strip_inline_markup_preview(blk.text)}", xalign=0.0)
                lbl.set_wrap(True)
                self.preview_box.append(lbl)
            else:
                lbl = Gtk.Label(label=strip_inline_markup_preview(blk.text), xalign=0.0)
                lbl.set_wrap(True)
                self.preview_box.append(lbl)

        # Links externos exigem ação explícita com confirmação
        links = extract_external_links(body)
        if links:
            sep = Gtk.Box()
            sep.add_css_class("divider-line")
            self.preview_box.append(sep)
            self.preview_box.append(Gtk.Label(label="Links externos (abrem somente com confirmação):", xalign=0.0))
            for label_txt, url in links:
                btn = Gtk.Button(label=f"Abrir link: {label_txt} ({url})")
                btn.connect("clicked", lambda _b, u=url: self._confirm_open_link(u))
                self.preview_box.append(btn)

    def _confirm_open_link(self, url: str) -> None:
        win = self.parent_window_getter()
        dlg = Gtk.AlertDialog(
            message="Abrir link externo?",
            detail=f"Deseja abrir no navegador: {url}",
        )
        dlg.set_buttons(["Cancelar", "Abrir link"])
        dlg.set_cancel_button(0)
        dlg.set_default_button(1)

        def on_choice(dialog: Gtk.AlertDialog, res: Gio.AsyncResult) -> None:
            try:
                idx = dialog.choose_finish(res)
            except Exception:
                return
            if idx == 1 and win is not None:
                launcher = Gtk.UriLauncher.new(url)
                launcher.launch(win, None, None, None)

        dlg.choose(win, None, on_choice)
