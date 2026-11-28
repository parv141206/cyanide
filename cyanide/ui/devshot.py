"""Developer aid: render a window to PNG and quit (used for visual checks).

    CYANIDE_SNAPSHOT=/tmp/shot.png [CYANIDE_SNAPSHOT_DELAY=2500] \
    [CYANIDE_SCHEME=dark] python -m cyanide file.pdf
"""

from __future__ import annotations

import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402


def install(app: Adw.Application) -> None:
    path = os.environ.get("CYANIDE_SNAPSHOT")
    scheme = os.environ.get("CYANIDE_SCHEME")
    if scheme:
        Adw.StyleManager.get_default().set_color_scheme(
            Adw.ColorScheme.FORCE_DARK if scheme == "dark" else Adw.ColorScheme.FORCE_LIGHT)
    if not path:
        return
    delay = int(os.environ.get("CYANIDE_SNAPSHOT_DELAY", "2500"))

    def shoot() -> bool:
        win = app.get_active_window() or (app.get_windows() or [None])[0]
        script = os.environ.get("CYANIDE_TEST_SCRIPT")
        if win is not None and script:
            # Developer/e2e aid: run a scripted interaction inside the live app.
            ns = {"app": app, "win": win, "view": win.view, "GLib": GLib}
            exec(compile(open(script).read(), script, "exec"), ns)
            GLib.timeout_add(int(os.environ.get("CYANIDE_SCRIPT_SETTLE", "800")),
                             lambda: (save(win), ns.get("after", lambda: None)(),
                                      app.quit_all()) and False)
            return False
        if win is not None:
            hook = os.environ.get("CYANIDE_SNAPSHOT_HOOK")
            if hook:  # e.g. "zoom_in" — call a canvas method before shooting
                view = getattr(win, "view", None)
                if view is not None or hook.startswith("app:"):
                    for item in hook.split(","):
                        name, _, arg = item.partition(":")
                        if name == "app":
                            app.activate_action(arg, None)
                            continue
                        getattr(view.canvas, name)(*([int(arg)] if arg else []))
                GLib.timeout_add(600, lambda: (save(win), app.quit_all()) and False)
                return False
            save(win)
        app.quit_all()
        return False

    def save(win: Gtk.Window) -> None:
        w, h = win.get_width(), win.get_height()
        paintable = Gtk.WidgetPaintable.new(win)
        snap = Gtk.Snapshot()
        # the paintable skips the toplevel's own background; approximate it
        from gi.repository import Gdk, Graphene
        bg = Gdk.RGBA()
        bg.parse("#2c2927" if Adw.StyleManager.get_default().get_dark() else "#f9f7f3")
        snap.append_color(bg, Graphene.Rect().init(0, 0, w, h))
        paintable.snapshot(snap, w, h)
        node = snap.to_node()
        if node is None:
            return
        tex = win.get_renderer().render_texture(node, None)
        tex.save_to_png(path)

    GLib.timeout_add(delay, shoot)
