"""The Adw.Application: windows, shortcuts, styling, and clean shutdown."""

from __future__ import annotations

import logging
import os
import signal
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .. import APP_ID, __version__  # noqa: E402
from ..settings import Settings  # noqa: E402
from .window import Window  # noqa: E402

log = logging.getLogger(__name__)

ACCELS = {
    "win.open": ["<Control>o"],
    "win.zoom-in": ["<Control>plus", "<Control>equal", "<Control>KP_Add"],
    "win.zoom-out": ["<Control>minus", "<Control>KP_Subtract"],
    "win.zoom-reset": ["<Control>0", "<Control>KP_0"],
    "win.zoom-fit": ["<Control>9"],
    "win.save": ["<Control>s"],
    "win.toggle-sidebar": ["F9"],
    "win.find": ["<Control>f"],
    "win.save-as": ["<Control><Shift>s"],
    "win.undo": ["<Control>z"],
    "win.redo": ["<Control><Shift>z", "<Control>y"],
    "window.close": ["<Control>w"],
    "app.quit": ["<Control>q"],
    "app.new-window": ["<Control>n"],
    "app.preferences": ["<Control>comma"],
    "app.shortcuts": ["<Control>question"],
}


class Application(Adw.Application):
    def __init__(self) -> None:
        flags = Gio.ApplicationFlags.HANDLES_OPEN
        if os.environ.get("CYANIDE_SNAPSHOT"):
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        GLib.set_application_name("Cyanide")
        self.settings = Settings.load()

    # ------------------------------------------------------------ lifecycle
    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        from ..fonts import register_bundled_fonts
        from ..pdf.render_worker import sweep_stale_segments
        register_bundled_fonts()
        sweep_stale_segments()
        self._load_css()
        self.apply_style()
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        theme.add_search_path(str(Path(__file__).parent / "icons"))
        # app icon when running from the source tree (installed copies use ~/.local)
        dev_icons = Path(__file__).resolve().parent.parent.parent / "data" / "icons"
        if dev_icons.is_dir():
            theme.add_search_path(str(dev_icons))
        Gtk.Window.set_default_icon_name(APP_ID)
        for name, cb in (("quit", lambda *_: self.quit_all()),
                         ("new-window", lambda *_: self.new_window().present()),
                         ("preferences", lambda *_: self.show_preferences()),
                         ("about", lambda *_: self.show_about()),
                         ("shortcuts", lambda *_: self.show_shortcuts())):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)
        for action, accels in ACCELS.items():
            self.set_accels_for_action(action, accels)
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, self._on_unix_signal)
        self.connect("query-end", lambda *_: self.save_all())
        if os.environ.get("CYANIDE_SNAPSHOT") or os.environ.get("CYANIDE_SCHEME"):
            from . import devshot
            devshot.install(self)

    def do_activate(self) -> None:
        win = self.get_active_window() or self.new_window()
        win.present()

    def do_open(self, files: list[Gio.File], _n: int, _hint: str) -> None:
        for f in files:
            if f.get_path():
                self.open_path(Path(f.get_path()))

    def do_shutdown(self) -> None:
        self.save_all(close=True)
        Adw.Application.do_shutdown(self)

    # -------------------------------------------------------------- windows
    def new_window(self) -> Window:
        return Window(self)

    def windows(self) -> list[Window]:
        return [w for w in self.get_windows() if isinstance(w, Window)]

    def open_path(self, path: Path, from_window: Window | None = None) -> None:
        path = path.expanduser().resolve()
        from ..project import bundle_target
        candidates = {path, bundle_target(path)}
        for w in self.windows():
            if candidates & w.identities():
                w.present()
                return
        if from_window is not None and from_window.is_empty:
            target = from_window
        else:
            target = next((w for w in self.windows() if w.is_empty), None) or self.new_window()
        target.present()
        target.load(path)

    # ----------------------------------------------------------- dialogs
    def show_preferences(self) -> None:
        from .preferences import PreferencesDialog
        PreferencesDialog(self).present(self.get_active_window())

    def show_about(self) -> None:
        about = Adw.AboutDialog(
            application_name="Cyanide", application_icon=APP_ID, version=__version__,
            developer_name="Cyanide contributors",
            comments="A calm, reliable PDF annotator.\nYour original PDF is never modified.",
            license_type=Gtk.License.MIT_X11 if hasattr(Gtk.License, "MIT_X11") else Gtk.License.UNKNOWN)
        about.present(self.get_active_window())

    def show_shortcuts(self) -> None:
        dlg = Adw.ShortcutsDialog()
        groups = [
            ("Tools", [("Select", "v"), ("Select Text", "x"), ("Highlight", "h"),
                       ("Underline / Strikeout", "u"), ("Pen", "p"), ("Shapes", "s"),
                       ("Text", "t"), ("Eraser", "e"), ("Insert Image", "i"),
                       ("Back to Select / Clear", "Escape")]),
            ("Editing", [("Undo", "<Control>z"), ("Redo", "<Control><Shift>z"),
                         ("Delete Selection", "Delete"), ("Nudge Selection", "Left Right Up Down"),
                         ("Select All on Page", "<Control>a"), ("Copy Selected Text", "<Control>c"),
                         ("Paste Image or Text", "<Control>v"),
                         ("Straight Line / Square / Circle", "Shift"),
                         ("Finish Text Box", "Escape")]),
            ("Viewing", [("Zoom In", "<Control>plus"), ("Zoom Out", "<Control>minus"),
                         ("Actual Size", "<Control>0"), ("Fit Width", "<Control>9"),
                         ("Pages, Outline & Find", "F9"), ("Find", "<Control>f"),
                         ("Next / Previous Match", "Return <Shift>Return")]),
            ("Files", [("Open", "<Control>o"), ("Save Now", "<Control>s"),
                       ("Save As", "<Control><Shift>s"), ("New Window", "<Control>n"),
                       ("Preferences", "<Control>comma"), ("Close Window", "<Control>w"),
                       ("Quit", "<Control>q")]),
        ]
        for title, items in groups:
            sec = Adw.ShortcutsSection(title=title)
            for label, accel in items:
                sec.add(Adw.ShortcutsItem.new(label, accel))
            dlg.add(sec)
        dlg.present(self.get_active_window())

    def save_settings(self) -> None:
        try:
            self.settings.save()
        except OSError as e:
            log.error("could not save settings: %s", e)

    # ------------------------------------------------------------ durability
    def save_all(self, close: bool = False) -> None:
        for w in self.windows():
            try:
                if close:
                    w.close_document()
                elif w.view is not None:
                    w.view.save_now(force_backup=True)
                    w.view.flush()
            except Exception:  # noqa: BLE001 — never let one window block the others
                log.exception("saving window failed")

    def quit_all(self) -> None:
        self.save_all(close=True)
        self.quit()

    def _on_unix_signal(self) -> bool:
        log.info("signal received: saving and quitting")
        self.quit_all()
        return GLib.SOURCE_REMOVE

    # ---------------------------------------------------------------- style
    def _load_css(self) -> None:
        here = Path(__file__).parent
        display = Gdk.Display.get_default()
        # Structure (spacing, radii, motion) — colours come from the theme.
        base = Gtk.CssProvider()
        base.load_from_path(str(here / "style.css"))
        Gtk.StyleContext.add_provider_for_display(
            display, base, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._palettes: dict[str, Gtk.CssProvider] = {}
        for name in ("warm", "warm-dark", "neutral", "neutral-dark"):
            prov = Gtk.CssProvider()
            prov.load_from_path(str(here / f"{name}.css"))
            self._palettes[name] = prov
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.apply_appearance())

    def apply_style(self) -> None:
        schemes = {"system": Adw.ColorScheme.DEFAULT, "light": Adw.ColorScheme.FORCE_LIGHT,
                   "dark": Adw.ColorScheme.FORCE_DARK}
        Adw.StyleManager.get_default().set_color_scheme(schemes[self.settings.style])
        self.apply_appearance()

    def apply_scroll_speed(self) -> None:
        for w in self.windows():
            if w.view is not None:
                w.view.canvas.scroll_multiplier = self.settings.scroll_speed

    def apply_appearance(self) -> None:
        """Pick which colour palette sits above the user's GTK CSS:

        * Warm palette chosen → warm (light or dark variant);
        * Light/Dark forced   → plain libadwaita colours, so the choice shows
          even with a custom theme that hard-codes its colours;
        * System + System     → nothing: the user's theme wins untouched.
        """
        display = Gdk.Display.get_default()
        dark = Adw.StyleManager.get_default().get_dark()
        wanted: list[str] = []
        if self.settings.appearance == "warm":
            wanted = ["warm"] + (["warm-dark"] if dark else [])
        elif self.settings.style != "system":
            wanted = ["neutral-dark" if dark else "neutral"]
        prio = Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
        for name, prov in self._palettes.items():
            Gtk.StyleContext.remove_provider_for_display(display, prov)
        for k, name in enumerate(wanted):
            Gtk.StyleContext.add_provider_for_display(display, self._palettes[name], prio + k)
        for w in self.windows():
            w.queue_draw()
            if w.view is not None:
                w.view.canvas.queue_draw()


def run(argv: list[str]) -> int:
    logging.basicConfig(level=os.environ.get("CYANIDE_LOG", "WARNING").upper(),
                        format="%(levelname)s %(name)s: %(message)s")
    log.info("Cyanide %s", __version__)
    return Application().run(argv)
