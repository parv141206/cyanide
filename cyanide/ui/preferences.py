"""Preferences dialog."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ..settings import APPEARANCES, STORAGE_MODES, STYLES  # noqa: E402

STORAGE_LABELS = {
    "bundle": "Single PDF",
    "sidecar": "Separate Files",
}
STYLE_LABELS = {"system": "System", "light": "Light", "dark": "Dark"}
APPEARANCE_LABELS = {
    "system": "System",
    "warm": "Warm",
}


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, app) -> None:
        super().__init__(title="Preferences", search_enabled=False)
        self.app = app
        s = app.settings
        page = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")
        self.add(page)

        saving = Adw.PreferencesGroup(
            title="Saving",
            description="Notes are always saved automatically and your original PDF is never "
                        "changed. Existing documents keep the mode they were created with.")
        page.add(saving)
        self.storage = Adw.ComboRow(
            title="New Documents",
            subtitle=_storage_subtitle(s.storage_mode),
            model=Gtk.StringList.new([STORAGE_LABELS[m] for m in STORAGE_MODES]))
        self.storage.set_selected(STORAGE_MODES.index(s.storage_mode))
        self.storage.connect("notify::selected", self._on_storage)
        saving.add(self.storage)

        look = Adw.PreferencesGroup(title="Appearance")
        page.add(look)
        self.style = Adw.ComboRow(
            title="Style", subtitle="Light, dark, or follow the system setting",
            model=Gtk.StringList.new([STYLE_LABELS[x] for x in STYLES]))
        self.style.set_selected(STYLES.index(s.style))
        self.style.connect("notify::selected", self._on_style)
        look.add(self.style)
        self.appearance = Adw.ComboRow(
            title="Colours",
            subtitle="Your GTK theme’s colours, or Cyanide’s warm paper-on-a-desk palette",
            model=Gtk.StringList.new([APPEARANCE_LABELS[a] for a in APPEARANCES]))
        self.appearance.set_selected(APPEARANCES.index(s.appearance))
        self.appearance.connect("notify::selected", self._on_appearance)
        look.add(self.appearance)

        pages = Adw.PreferencesGroup(title="Pages")
        page.add(pages)
        self.blank = Adw.ComboRow(title="Blank Pages",
                                  subtitle="Background for pages you insert",
                                  model=Gtk.StringList.new(["Plain", "Lined", "Grid"]))
        self.blank.set_selected(["plain", "lined", "grid"].index(s.blank_background))
        self.blank.connect("notify::selected", self._on_blank)
        pages.add(self.blank)

        nav = Adw.PreferencesGroup(title="Scrolling")
        page.add(nav)
        row = Adw.ActionRow(title="Scroll Speed",
                            subtitle="Scrolling also speeds up automatically when zoomed out")
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.5, 3.0, 0.1)
        scale.set_value(s.scroll_speed)
        scale.set_draw_value(False)
        scale.set_size_request(180, -1)
        scale.set_valign(Gtk.Align.CENTER)
        for mark in (1.0, 2.0):
            scale.add_mark(mark, Gtk.PositionType.BOTTOM, None)
        scale.connect("value-changed", self._on_scroll_speed)
        row.add_suffix(scale)
        nav.add(row)

    def _on_storage(self, row: Adw.ComboRow, _p) -> None:
        mode = STORAGE_MODES[row.get_selected()]
        self.app.settings.storage_mode = mode
        row.set_subtitle(_storage_subtitle(mode))
        self.app.save_settings()

    def _on_blank(self, row: Adw.ComboRow, _p) -> None:
        self.app.settings.blank_background = ["plain", "lined", "grid"][row.get_selected()]
        self.app.save_settings()

    def _on_style(self, row: Adw.ComboRow, _p) -> None:
        self.app.settings.style = STYLES[row.get_selected()]
        self.app.save_settings()
        self.app.apply_style()

    def _on_scroll_speed(self, scale: Gtk.Scale) -> None:
        self.app.settings.scroll_speed = round(scale.get_value(), 2)
        self.app.save_settings()
        self.app.apply_scroll_speed()

    def _on_appearance(self, row: Adw.ComboRow, _p) -> None:
        self.app.settings.appearance = APPEARANCES[row.get_selected()]
        self.app.save_settings()
        self.app.apply_appearance()


def _storage_subtitle(mode: str) -> str:
    if mode == "bundle":
        return ("Saved as “name.cyanide.pdf” next to the original — opens anywhere, "
                "stays editable in Cyanide")
    return "Saved as “name.pdf.annot.json” plus a folder next to the PDF"
