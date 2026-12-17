"""Painel lateral / detalhe de qualquer data com edição e correção retroativa."""

from __future__ import annotations

from datetime import date
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from progress.constants import WORKOUT_MODALITY_LABELS
from progress.domain.dates import format_date_br, format_int_br, format_minutes_hm
from progress.services.container import AppContainer


class DayDetailDialog(Gtk.Window):
    """Janela/painel de consulta e correção de registros de uma data específica."""

    def __init__(
        self,
        parent: Gtk.Window,
        container: AppContainer,
        target_date: date,
        on_changed: Callable[[], None],
    ) -> None:
        super().__init__(title=f"Dia {format_date_br(target_date)}", transient_for=parent, modal=True)
        self.set_default_size(620, 560)
        self.container = container
        self.target_date = target_date
        self.on_changed = on_changed

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key)
        self.add_controller(key_ctrl)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        outer.set_margin_top(16)
        outer.set_margin_bottom(16)
        outer.set_margin_start(16)
        outer.set_margin_end(16)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_lbl = Gtk.Label(label=f"Registros de {format_date_br(target_date)}", xalign=0.0)
        title_lbl.add_css_class("page-title")
        title_lbl.set_hexpand(True)
        header.append(title_lbl)

        close_btn = Gtk.Button(label="Fechar")
        close_btn.connect("clicked", lambda *_: self.close())
        header.append(close_btn)
        outer.append(header)

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        self.body_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll.set_child(self.body_box)
        outer.append(scroll)

        self.set_child(outer)
        self.refresh()

    def _on_key(self, _ctrl, keyval: int, _keycode: int, _state) -> bool:
        from gi.repository import Gdk
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def refresh(self) -> None:
        while True:
            child = self.body_box.get_first_child()
            if child is None:
                break
            self.body_box.remove(child)

        overview = self.container.today.get_day_overview(self.target_date)
        _, breakdown = self.container.game.compute_xp_and_level()
        day_xp = [b for b in breakdown if b.local_date == self.target_date]

        # Resumo de XP e sono/descanso
        xp_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        xp_box.add_css_class("surface-card")
        xp_total = sum(b.xp for b in day_xp)
        xp_title = Gtk.Label(label=f"XP no dia: +{xp_total} XP", xalign=0.0)
        xp_title.add_css_class("section-title")
        xp_box.append(xp_title)
        if day_xp:
            for b in day_xp:
                xp_box.append(Gtk.Label(label=f"• {b.area_label}: +{b.xp} XP ({b.reason})", xalign=0.0))
        else:
            xp_box.append(Gtk.Label(label="Sem pontos de XP neste dia.", xalign=0.0))

        sleep_mins = sum(int(s["duration_minutes"]) for s in overview["sleep_logs"])
        rest_conf = any(r["kind"] == "planned_rest" and r["confirmed"] for r in overview["rest_logs"])
        xp_box.append(
            Gtk.Label(
                label=f"Sono atribuído: {format_minutes_hm(sleep_mins)} · Descanso planejado: {'Confirmado' if rest_conf else 'Não registrado'}",
                xalign=0.0,
            )
        )
        self.body_box.append(xp_box)

        # Estudo
        study_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        study_card.add_css_class("surface-card")
        s_hdr = Gtk.Label(
            label=f"Estudos ({format_minutes_hm(overview['study_actual_minutes'])} realizados)",
            xalign=0.0,
        )
        s_hdr.add_css_class("section-title")
        study_card.append(s_hdr)
        if not overview["study_sessions"]:
            study_card.append(Gtk.Label(label="Nenhuma sessão de estudo registrada.", xalign=0.0))
        for s in overview["study_sessions"]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            act = s.get("activity_name") or "Sem atividade"
            subj = f" · {s['subject']}" if s.get("subject") else ""
            lbl = Gtk.Label(
                label=f"{format_minutes_hm(int(s['duration_minutes']))} — {act}{subj}",
                xalign=0.0,
            )
            lbl.set_hexpand(True)
            lbl.set_wrap(True)
            row.append(lbl)

            del_btn = Gtk.Button(label="Remover")
            del_btn.connect("clicked", lambda _b, sid=int(s["id"]): self._delete_study(sid))
            row.append(del_btn)
            study_card.append(row)
        self.body_box.append(study_card)

        # Hidratação & Alimentação
        body_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        body_card.add_css_class("surface-card")
        b_hdr = Gtk.Label(
            label=f"Hidratação ({format_int_br(overview['water_total_ml'])} ml) e Alimentação ({len(overview['meal_logs'])})",
            xalign=0.0,
        )
        b_hdr.add_css_class("section-title")
        body_card.append(b_hdr)

        for w in overview["water_logs"]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl = Gtk.Label(label=f"Água: {w['amount_ml']} ml", xalign=0.0)
            lbl.set_hexpand(True)
            row.append(lbl)
            del_btn = Gtk.Button(label="Remover")
            del_btn.connect("clicked", lambda _b, wid=int(w["id"]): self._delete_water(wid))
            row.append(del_btn)
            body_card.append(row)

        for m in overview["meal_logs"]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            desc = f" — {m['description']}" if m.get("description") else ""
            lbl = Gtk.Label(label=f"Refeição: {m['name']}{desc}", xalign=0.0)
            lbl.set_hexpand(True)
            row.append(lbl)
            del_btn = Gtk.Button(label="Remover")
            del_btn.connect("clicked", lambda _b, mid=int(m["id"]): self._delete_meal(mid))
            row.append(del_btn)
            body_card.append(row)

        self.body_box.append(body_card)

        # Treinos
        wk_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        wk_card.add_css_class("surface-card")
        w_hdr = Gtk.Label(label="Treinos", xalign=0.0)
        w_hdr.add_css_class("section-title")
        wk_card.append(w_hdr)
        marks = list(overview.get("workout_marks") or [])
        if not marks:
            wk_card.append(Gtk.Label(label="Nenhum treino registrado neste dia.", xalign=0.0))
        for mod in marks:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl = Gtk.Label(
                label=WORKOUT_MODALITY_LABELS.get(mod, mod),
                xalign=0.0,
            )
            lbl.set_hexpand(True)
            row.append(lbl)
            del_btn = Gtk.Button(label="Remover")
            del_btn.connect("clicked", lambda _b, m=mod: self._delete_workout_mark(m))
            row.append(del_btn)
            wk_card.append(row)
        self.body_box.append(wk_card)

    def _delete_study(self, sid: int) -> None:
        self.container.study.delete_session(sid)
        self.refresh()
        self.on_changed()

    def _delete_water(self, wid: int) -> None:
        self.container.body.delete_water(wid)
        self.refresh()
        self.on_changed()

    def _delete_meal(self, mid: int) -> None:
        self.container.body.delete_meal(mid)
        self.refresh()
        self.on_changed()

    def _delete_workout_mark(self, modality: str) -> None:
        self.container.body.toggle_workout_modality(self.target_date, modality, False)
        self.refresh()
        self.on_changed()
