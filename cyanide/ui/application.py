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
    "window.close": ["<Control>w"],
    "app.quit": ["<Control>q"],
    "app.new-window": ["<Control>n"],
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
        self._load_css()
        for name, cb in (("quit", lambda *_: self.quit_all()),
                         ("new-window", lambda *_: self.new_window().present())):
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
        for w in self.windows():
            if w.pdf_path == path:
                w.present()
                return
        if from_window is not None and from_window.is_empty:
            target = from_window
        else:
            target = next((w for w in self.windows() if w.is_empty), None) or self.new_window()
        target.present()
        target.load(path)

    # ------------------------------------------------------------ durability
    def save_all(self, close: bool = False) -> None:
        for w in self.windows():
            try:
                if close:
                    w.close_document()
                elif w.view is not None:
                    w.view.save_now(force_backup=True)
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
        # Optional Warm palette, applied above user CSS so it fully wins.
        self._warm = Gtk.CssProvider()
        self._warm.load_from_path(str(here / "warm.css"))
        self._warm_dark = Gtk.CssProvider()
        self._warm_dark.load_from_path(str(here / "warm-dark.css"))
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.apply_appearance())
        self.apply_appearance()

    def apply_appearance(self) -> None:
        display = Gdk.Display.get_default()
        warm = self.settings.appearance == "warm"
        dark = Adw.StyleManager.get_default().get_dark()
        prio = Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
        for provider, on in ((self._warm, warm), (self._warm_dark, warm and dark)):
            Gtk.StyleContext.remove_provider_for_display(display, provider)
            if on:
                Gtk.StyleContext.add_provider_for_display(
                    display, provider, prio + (1 if provider is self._warm_dark else 0))
        for w in self.windows():
            w.queue_draw()


def run(argv: list[str]) -> int:
    logging.basicConfig(level=os.environ.get("CYANIDE_LOG", "WARNING").upper(),
                        format="%(levelname)s %(name)s: %(message)s")
    log.info("Cyanide %s", __version__)
    return Application().run(argv)
