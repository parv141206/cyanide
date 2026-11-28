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
        provider = Gtk.CssProvider()
        provider.load_from_path(str(Path(__file__).with_name("style.css")))
        self._dark_css = Gtk.CssProvider()
        self._dark_css.load_from_path(str(Path(__file__).with_name("style-dark.css")))
        # One above user CSS (~/.config/gtk-4.0/gtk.css) so a global theme
        # can't leave the header/popovers clashing with the self-painted canvas.
        # Set CYANIDE_FOLLOW_GTK_THEME=1 to let the user theme win instead.
        priority = (Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                    if os.environ.get("CYANIDE_FOLLOW_GTK_THEME")
                    else Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        display = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(display, provider, priority)
        self._css_priority = priority

        # Toggle the dark sheet from libadwaita's state (covers system *and*
        # forced schemes, which the CSS media query does not).
        sm = Adw.StyleManager.get_default()

        def sync(*_a: object) -> None:
            if sm.get_dark():
                Gtk.StyleContext.add_provider_for_display(display, self._dark_css, priority + 1)
            else:
                Gtk.StyleContext.remove_provider_for_display(display, self._dark_css)
        sm.connect("notify::dark", sync)
        sync()


def run(argv: list[str]) -> int:
    logging.basicConfig(level=os.environ.get("CYANIDE_LOG", "WARNING").upper(),
                        format="%(levelname)s %(name)s: %(message)s")
    log.info("Cyanide %s", __version__)
    return Application().run(argv)
