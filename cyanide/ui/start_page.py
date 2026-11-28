"""Start screen: a friendly empty state plus recent documents as cards."""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango  # noqa: E402

from .. import APP_ID  # noqa: E402
from . import recent  # noqa: E402

log = logging.getLogger(__name__)
THUMB_W = 168
MAX_CARDS = 8


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(base) / "cyanide" / "thumbs"


def thumb_path(pdf: Path) -> Path:
    try:
        st = pdf.stat()
        key = f"{pdf}|{st.st_mtime_ns}|{st.st_size}"
    except OSError:
        key = str(pdf)
    return cache_dir() / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".png")


def make_thumbnail(pdf: Path, out: Path) -> bool:
    """First page, small (annotations included for .cyanide.pdf files)."""
    import pymupdf
    try:
        with pymupdf.open(str(pdf)) as d:
            if d.needs_pass or d.page_count == 0:
                return False
            page = d[0]
            scale = THUMB_W * 2 / max(page.rect.width, 1)  # 2x for HiDPI
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".tmp.png")
            pix.save(str(tmp))
            os.replace(tmp, out)
            return True
    except Exception as e:  # noqa: BLE001 — a thumbnail is never worth an error
        log.info("thumbnail for %s failed: %s", pdf, e)
        return False


def when(ts: float) -> str:
    d = time.time() - ts
    if d < 90:
        return "Just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 86400 * 2:
        return "Yesterday"
    if d < 86400 * 30:
        return f"{int(d // 86400)} days ago"
    return time.strftime("%d %b %Y", time.localtime(ts))


class Thumb(Gtk.Widget):
    """Fixed-size page preview (a Gtk.Picture would ask for its full size)."""
    __gtype_name__ = "CyanideStartThumb"

    def __init__(self) -> None:
        super().__init__()
        self.paintable: Gdk.Paintable | None = None
        self.add_css_class("recent-thumb")
        self.set_overflow(Gtk.Overflow.HIDDEN)

    def do_measure(self, orientation, for_size):
        size = THUMB_W if orientation == Gtk.Orientation.HORIZONTAL else int(THUMB_W * 1.3)
        return size, size, -1, -1

    def do_snapshot(self, snapshot) -> None:
        if self.paintable is None:
            return
        w, h = self.get_width(), self.get_height()
        pw = self.paintable.get_intrinsic_width() or w
        ph = self.paintable.get_intrinsic_height() or h
        scale = w / pw  # fit width, crop the bottom (pages are tall)
        self.paintable.snapshot(snapshot, w, ph * scale)


class RecentCard(Gtk.Button):
    __gtype_name__ = "CyanideRecentCard"

    def __init__(self, item: dict, on_open, on_forget) -> None:
        super().__init__(halign=Gtk.Align.CENTER)
        self.add_css_class("recent-card")
        self.path = Path(item["path"])
        name = self.path.name
        if name.lower().endswith(".cyanide.pdf"):
            name = name[:-len(".cyanide.pdf")]
        elif name.lower().endswith(".pdf"):
            name = name[:-4]
        self.set_tooltip_text(str(self.path))

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        overlay = Gtk.Overlay(halign=Gtk.Align.CENTER)
        self.thumb = Thumb()
        overlay.set_child(self.thumb)
        forget = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="Remove from Recent",
                            halign=Gtk.Align.END, valign=Gtk.Align.START)
        forget.add_css_class("circular")
        forget.add_css_class("recent-forget")
        forget.connect("clicked", lambda *_: on_forget(self.path))
        overlay.add_overlay(forget)
        box.append(overlay)

        title = Gtk.Label(label=name, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE,
                          max_width_chars=18)
        title.add_css_class("recent-title")
        sub = Gtk.Label(label=f"{when(item.get('opened', 0))} · {self.path.parent.name}",
                        xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=18)
        sub.add_css_class("caption")
        sub.add_css_class("dim-label")
        box.append(title)
        box.append(sub)
        self.set_child(box)
        self.connect("clicked", lambda *_: on_open(self.path))

    def set_thumbnail(self, png: Path) -> None:
        try:
            self.thumb.paintable = Gdk.Texture.new_from_filename(str(png))
            self.thumb.queue_draw()
        except GLib.Error:
            pass


class StartPage(Gtk.ScrolledWindow):
    __gtype_name__ = "CyanideStartPage"

    def __init__(self, on_open) -> None:
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.add_css_class("start-page")
        self.on_open = on_open
        clamp = Adw.Clamp(maximum_size=980, tightening_threshold=700)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=48,
                        margin_bottom=48, margin_start=24, margin_end=24,
                        valign=Gtk.Align.CENTER, vexpand=True)
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER)
        icon = Gtk.Image(icon_name=APP_ID, pixel_size=112)
        icon.add_css_class("start-icon")
        title = Gtk.Label(label="Cyanide")
        title.add_css_class("title-1")
        sub = Gtk.Label(label="Open a PDF to start annotating. Your notes save themselves — "
                              "the original is never changed.",
                        wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=48)
        sub.add_css_class("dim-label")
        btn = Gtk.Button(label="Open PDF…", halign=Gtk.Align.CENTER, action_name="win.open")
        btn.add_css_class("pill")
        btn.add_css_class("suggested-action")
        hint = Gtk.Label(label="or drop a PDF or Xournal++ file here")
        hint.add_css_class("caption")
        hint.add_css_class("dim-label")
        for w in (icon, title, sub, btn, hint):
            hero.append(w)
        outer.append(hero)

        self.recent_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        heading = Gtk.Label(label="Recent", xalign=0, margin_start=10)
        heading.add_css_class("heading")
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                max_children_per_line=4, min_children_per_line=1,
                                column_spacing=12, row_spacing=12)
        self.recent_box.append(heading)
        self.recent_box.append(self.flow)
        outer.append(self.recent_box)
        clamp.set_child(outer)
        self.set_child(clamp)
        self.refresh()

    def refresh(self) -> None:
        child = self.flow.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.flow.remove(child)
            child = nxt
        items = recent.existing()[:MAX_CARDS]
        self.recent_box.set_visible(bool(items))
        cards = []
        for item in items:
            card = RecentCard(item, self.on_open, self._forget)
            self.flow.append(card)
            cards.append(card)
        self._load_thumbnails(cards)

    def _forget(self, path: Path) -> None:
        recent.remove(path)
        self.refresh()

    def _load_thumbnails(self, cards: list[RecentCard]) -> None:
        todo = []
        for c in cards:
            tp = thumb_path(c.path)
            if tp.exists():
                c.set_thumbnail(tp)
            else:
                todo.append((c, tp))
        if not todo:
            return

        def work() -> None:
            for card, tp in todo:
                if make_thumbnail(card.path, tp):
                    GLib.idle_add(lambda c=card, t=tp: (c.set_thumbnail(t), False)[1])
        threading.Thread(target=work, daemon=True, name="cyanide-thumbs").start()
