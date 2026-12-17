"""Estilos CSS GTK 4 centralizados respeitando a paleta escura, espaçamentos e acessibilidade."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from progress.constants import FONT_PT_BODY, FONT_PT_SUBTITLE, FONT_PT_TITLE, PALETTE


def build_css() -> str:
    return f"""
    @define-color accent_color {PALETTE["accent"]};
    @define-color accent_bg_color {PALETTE["accent"]};
    @define-color accent_fg_color {PALETTE["black"]};
    @define-color theme_selected_bg_color {PALETTE["muted"]};
    @define-color theme_selected_fg_color {PALETTE["white"]};

    window, .progress-root {{
        background-color: {PALETTE["background"]};
        background-image: none;
        color: {PALETTE["text_primary"]};
        font-size: {FONT_PT_BODY};
    }}

    headerbar {{
        background-color: {PALETTE["background"]};
        background-image: none;
        box-shadow: none;
        color: {PALETTE["text_primary"]};
        border-bottom: 1px solid {PALETTE["border"]};
    }}

    .workspace-titlebar {{
        background-color: {PALETTE["surface"]};
        min-height: 34px;
    }}

    headerbar windowcontrols button {{
        background-color: transparent;
        background-image: none;
        box-shadow: none;
        border-color: transparent;
        color: {PALETTE["text_primary"]};
    }}

    windowcontrols button.minimize {{ color: {PALETTE["window_minimize"]}; }}
    windowcontrols button.maximize {{ color: {PALETTE["window_maximize"]}; }}
    windowcontrols button.close {{ color: {PALETTE["window_close"]}; }}
    windowcontrols button > image {{
        background: transparent;
        box-shadow: none;
        color: inherit;
    }}
    windowcontrols button:hover {{ background: {PALETTE["border"]}; }}

    textview text, entry text, spinbutton text {{
        background: {PALETTE["background"]};
        color: {PALETTE["text_primary"]};
    }}
    selection {{
        background: {PALETTE["muted"]};
        color: {PALETTE["white"]};
    }}
    switch, checkbutton check {{
        background: {PALETTE["surface_elevated"]};
        border: 1px solid {PALETTE["muted"]};
        box-shadow: none;
    }}
    switch slider {{ background: {PALETTE["text_primary"]}; box-shadow: none; }}
    switch:checked {{ background: {PALETTE["success"]}; color: {PALETTE["black"]}; }}
    switch:checked slider {{ background: {PALETTE["black"]}; }}

    .sidebar {{
        background-color: {PALETTE["surface"]};
        background-image: none;
        border-right: 1px solid {PALETTE["border"]};
        padding: 10px 7px;
    }}

    .workspace-paned > separator {{
        background: transparent;
        box-shadow: none;
        min-width: 3px;
        margin: 0;
        padding: 0;
    }}

    .workspace-paned > separator:hover {{
        background-color: {PALETTE["muted"]};
    }}

    .sidebar-header {{
        margin-bottom: 8px;
    }}

    .sidebar-brand {{
        font-weight: 700;
        margin-left: 8px;
    }}

    .sidebar-btn {{
        background-color: transparent;
        background-image: none;
        box-shadow: none;
        text-shadow: none;
        color: {PALETTE["text_secondary"]};
        border: 1px solid transparent;
        border-radius: 9px;
        padding: 4px 9px;
        min-height: 32px;
    }}

    .sidebar-btn:hover {{
        background-color: {PALETTE["surface_elevated"]};
        background-image: none;
        color: {PALETTE["text_primary"]};
    }}

    .sidebar-btn.active {{
        background-color: {PALETTE["surface_elevated"]};
        background-image: none;
        color: {PALETTE["text_primary"]};
        border-left: 2px solid {PALETTE["text_secondary"]};
        padding-left: 8px;
        font-weight: 700;
    }}

    .surface-card, .timer-card {{
        background-color: {PALETTE["surface"]};
        background-image: none;
        border: 1px solid {PALETTE["border"]};
        border-radius: 14px;
        padding: 16px;
    }}

    .desktop-checklist .surface-card {{
        padding: 10px 12px;
    }}

    .desktop-checklist button {{
        min-height: 24px;
        padding: 4px 8px;
    }}

    .desktop-checklist:focus-visible,
    .desktop-checklist scrolledwindow:focus-visible,
    .desktop-checklist .surface-card:focus-visible {{
        outline: none;
    }}

    .item-card {{
        background-color: {PALETTE["background"]};
        background-image: none;
        border: 1px solid {PALETTE["border"]};
        border-radius: 14px;
        padding: 10px 12px;
    }}

    .item-card:hover {{
        border-color: {PALETTE["muted"]};
    }}

    .page-heading {{
        padding: 6px 0 13px;
        border-bottom: 1px solid {PALETTE["border"]};
    }}

    .section-toolbar {{
        padding: 1px 0;
    }}

    .header-clock, .xp-summary {{
        background-color: {PALETTE["surface"]};
        border-radius: 8px;
        padding: 6px 10px;
    }}

    .header-clock {{
        color: {PALETTE["text_secondary"]};
        font-weight: 600;
    }}

    button.icon-button {{
        min-width: 28px;
        min-height: 28px;
        padding: 4px;
    }}

    .page-title {{
        font-size: {FONT_PT_TITLE};
        font-weight: 700;
        color: {PALETTE["text_primary"]};
    }}

    .section-title {{
        font-size: {FONT_PT_SUBTITLE};
        font-weight: 600;
        color: {PALETTE["text_primary"]};
    }}

    .muted {{
        color: {PALETTE["text_secondary"]};
    }}

    .mono-num {{
        font-variant-numeric: tabular-nums;
    }}

    .divider-line {{
        background-color: {PALETTE["border"]};
        min-height: 1px;
    }}

    button, button.toggle {{
        background-color: {PALETTE["surface"]};
        background-image: none;
        box-shadow: none;
        text-shadow: none;
        color: {PALETTE["text_primary"]};
        border: 1px solid {PALETTE["border"]};
        border-radius: 8px;
        padding: 4px 11px;
        min-height: 30px;
    }}

    button:hover, button.toggle:hover {{
        background-color: {PALETTE["surface_elevated"]};
        background-image: none;
    }}

    button.toggle:checked {{
        font-weight: 700;
        background-color: {PALETTE["surface_elevated"]};
        background-image: none;
        border-color: {PALETTE["success"]};
        color: {PALETTE["success"]};
    }}

    button.toggle:checked:disabled {{
        border-color: {PALETTE["muted"]};
        color: {PALETTE["text_secondary"]};
    }}

    checkbutton check:checked:not(:indeterminate) {{
        -gtk-icon-source: -gtk-icontheme("object-select-symbolic");
        -gtk-icon-style: symbolic;
        background-color: {PALETTE["success"]};
        background-image: none;
        border-radius: 4px;
        color: {PALETTE["background"]};
    }}

    checkbutton check:checked:disabled:not(:indeterminate) {{
        background-color: {PALETTE["muted"]};
        color: {PALETTE["text_primary"]};
    }}

    button.primary-action {{
        background-color: {PALETTE["text_primary"]};
        background-image: none;
        box-shadow: none;
        color: {PALETTE["black"]};
        border: 1px solid transparent;
        font-weight: 600;
    }}

    button.primary-action:hover {{
        background-color: {PALETTE["white"]};
    }}

    button.primary-action:disabled {{
        background-color: {PALETTE["surface_elevated"]};
        color: {PALETTE["text_secondary"]};
    }}

    button.flat {{
        background-color: transparent;
        background-image: none;
        box-shadow: none;
        border-color: transparent;
    }}

    button.flat:hover {{
        background-color: {PALETTE["surface_elevated"]};
        background-image: none;
    }}

    entry, textview, spinbutton, dropdown > button, combobox button {{
        background-color: {PALETTE["background"]};
        background-image: none;
        box-shadow: none;
        color: {PALETTE["text_primary"]};
        border: 1px solid {PALETTE["muted"]};
        border-radius: 9px;
        padding: 4px 8px;
        min-height: 32px;
    }}

    dropdown {{
        background-color: transparent;
        border: none;
        padding: 0;
    }}

    list, listview, flowbox, flowboxchild {{
        background-color: transparent;
        background-image: none;
        color: {PALETTE["text_primary"]};
    }}

    row {{
        border-radius: 9px;
        padding: 6px 8px;
    }}

    row:selected {{
        background-color: {PALETTE["surface_elevated"]};
    }}

    *:focus-visible {{
        outline: 2px solid {PALETTE["white"]};
        outline-offset: 2px;
    }}

    .feedback-bar {{
        background-color: {PALETTE["surface_elevated"]};
        background-image: none;
        border: 1px solid {PALETTE["muted"]};
        border-radius: 9px;
        padding: 8px 16px;
    }}

    .badge-pill {{
        background-color: {PALETTE["surface_elevated"]};
        background-image: none;
        border: 1px solid {PALETTE["border"]};
        border-radius: 9px;
        padding: 4px 8px;
    }}

    progressbar trough,
    progressbar > trough {{
        background-color: {PALETTE["border"]};
        background-image: none;
        border: none;
        border-radius: 4px;
        margin: 0;
        padding: 0;
        min-height: 8px;
    }}

    progressbar progress,
    progressbar.horizontal > trough > progress,
    progressbar.vertical > trough > progress {{
        background-color: {PALETTE["accent"]};
        background-image: none;
        border: none;
        border-radius: 4px;
        margin: 0;
        padding: 0;
        min-width: 0;
        min-height: 8px;
    }}

    progressbar > trough.empty > progress {{
        margin: 0;
        padding: 0;
        border: none;
        min-width: 0;
    }}

    .calendar-cell {{
        background-color: {PALETTE["surface"]};
        background-image: none;
        border: 1px solid {PALETTE["border"]};
        border-radius: 9px;
        padding: 6px;
    }}

    .calendar-cell.today {{
        border: 1px solid {PALETTE["text_primary"]};
    }}

    .calendar-cell.selected {{
        background-color: {PALETTE["surface_elevated"]};
        background-image: none;
        border: 1px solid {PALETTE["white"]};
    }}

    .timer-card {{
        background-color: {PALETTE["surface_elevated"]};
        padding: 12px 16px;
    }}

    .timer-card button.toggle:checked {{
        border-color: {PALETTE["muted"]};
        background-color: {PALETTE["border"]};
        color: {PALETTE["text_primary"]};
    }}

    .timer-display {{
        font-size: 28pt;
        font-weight: 700;
        font-variant-numeric: tabular-nums;
        color: {PALETTE["text_primary"]};
    }}

    .running {{
        color: {PALETTE["accent"]};
        font-weight: 700;
    }}

    .summary-strip {{
        background-color: {PALETTE["surface"]};
        background-image: none;
        border: 1px solid {PALETTE["border"]};
        border-radius: 9px;
        padding: 10px 14px;
    }}

    .block-row {{
        background-color: transparent;
        background-image: none;
        border: 1px solid {PALETTE["border"]};
        border-radius: 8px;
        padding: 6px 8px;
    }}

    .active-block {{
        background-color: {PALETTE["surface_elevated"]};
        border-color: {PALETTE["muted"]};
        border-left: 3px solid {PALETTE["text_primary"]};
    }}

    .active-block.in-progress {{
        border-left-color: {PALETTE["accent"]};
    }}

    .compact-dropdown > button {{
        padding: 2px 8px;
        min-height: 28px;
    }}

    .mini-timer-bar {{
        background-color: {PALETTE["surface"]};
        background-image: none;
        border: 1px solid {PALETTE["muted"]};
        border-radius: 9px;
        padding: 4px 10px;
    }}

    .study-dot-swatch {{
        border-radius: 3px;
        min-width: 12px;
        min-height: 12px;
    }}

    paned > separator {{
        background-color: {PALETTE["border"]};
        min-width: 4px;
        min-height: 4px;
    }}

    paned > separator:hover {{
        background-color: {PALETTE["muted"]};
    }}

    .period-col {{
        padding: 4px 8px;
    }}

    .period-divider {{
        border-left: 1px solid {PALETTE["border"]};
        padding-left: 12px;
    }}

    .checklist-cell {{
        min-width: 44px;
        min-height: 44px;
    }}

    popover contents {{
        background-color: {PALETTE["surface"]};
        background-image: none;
        color: {PALETTE["text_primary"]};
        border: 1px solid {PALETTE["muted"]};
        border-radius: 9px;
        padding: 8px;
    }}
    """


def apply_theme(display: Gdk.Display | None = None) -> Gtk.CssProvider:
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-decoration-layout", ":minimize,maximize,close")
        settings.set_property("gtk-application-prefer-dark-theme", True)

    provider = Gtk.CssProvider()
    provider.load_from_data(build_css().encode("utf-8"))
    target_display = display or Gdk.Display.get_default()
    if target_display is not None:
        Gtk.StyleContext.add_provider_for_display(
            target_display,
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_USER,
        )
    return provider
