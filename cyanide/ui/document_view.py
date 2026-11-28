"""An open document: canvas + overlays + the session that persists it.

Owns autosave: every change schedules a debounced save (~1 s after the last
change, but never later than 5 s after the first unsaved one). The window
additionally saves on focus loss and on close.
"""

from __future__ import annotations

import logging
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, GObject, Gtk  # noqa: E402

from ..model.commands import Command  # noqa: E402
from ..pdf.info import PdfInfo  # noqa: E402
from ..persistence import SaveError, Session  # noqa: E402
from .canvas import CanvasPage, DocumentCanvas  # noqa: E402
from .layout import PageSpec  # noqa: E402
from .render_service import RenderService  # noqa: E402

log = logging.getLogger(__name__)

SAVE_DEBOUNCE_MS = 1000
SAVE_MAX_DELAY_S = 5.0


class DocumentView(Gtk.Widget):
    __gtype_name__ = "CyanideDocumentView"

    __gsignals__ = {
        "saved": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "save-failed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "page-changed": (GObject.SignalFlags.RUN_FIRST, None, (int, int)),
    }

    def __init__(self, session: Session, info: PdfInfo) -> None:
        super().__init__()
        self.set_layout_manager(Gtk.BinLayout())
        self.session = session
        self.info = info
        self._save_timer = 0
        self._first_unsaved: float | None = None
        self._save_error_shown = False

        self.renderer = RenderService(str(session.paths.pdf),
                                      show_pdf_annots=not session.doc.pdf_annots_imported)
        self.canvas = DocumentCanvas()
        self.scroller = Gtk.ScrolledWindow(child=self.canvas)
        self.scroller.add_css_class("document-scroller")

        self.overlay = Gtk.Overlay(child=self.scroller)
        self.overlay.set_parent(self)

        # zoom pill (bottom-right): shows the zoom, click for options
        self.zoom_button = Gtk.MenuButton(label="100%", direction=Gtk.ArrowType.UP,
                                          halign=Gtk.Align.END, valign=Gtk.Align.END,
                                          tooltip_text="Zoom")
        self.zoom_button.add_css_class("zoom-pill")
        self.zoom_button.add_css_class("floating")
        menu = Gtk.Builder.new_from_string(_ZOOM_MENU, -1).get_object("menu")
        self.zoom_button.set_menu_model(menu)
        self.overlay.add_overlay(self.zoom_button)

        self.canvas.connect("zoom-changed", self._on_zoom_changed)
        self.canvas.connect("current-page-changed",
                            lambda _c, i: self.emit("page-changed", i, len(self.canvas.pages)))
        self.session.listeners.append(self._on_change)
        self.refresh_pages()

    def do_dispose(self) -> None:
        if self.overlay is not None:
            self.overlay.unparent()
            self.overlay = None

    # -------------------------------------------------------------- pages
    def refresh_pages(self) -> None:
        pages = []
        for p in self.session.doc.pages:
            if p.source_index is not None and p.source_index < self.info.page_count:
                w, h = self.info.page_sizes[p.source_index]
                pages.append(CanvasPage(PageSpec(w, h, self.info.rotations[p.source_index]),
                                        p.source_index))
            elif p.source_index is not None:
                # PDF lost pages since annotating: show an empty placeholder sheet
                pages.append(CanvasPage(PageSpec(595, 842), None))
            else:
                pages.append(CanvasPage(PageSpec(p.width, p.height), None, p.background))
        self.canvas.set_pages(pages, self.renderer)

    def _on_zoom_changed(self, _canvas: DocumentCanvas, zoom: float) -> None:
        self.zoom_button.set_label(f"{round(zoom * 100)}%")

    # ----------------------------------------------------------- autosave
    def _on_change(self, cmd: Command) -> None:
        now = time.monotonic()
        if self._first_unsaved is None:
            self._first_unsaved = now
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = 0
        delay = SAVE_DEBOUNCE_MS
        if now - self._first_unsaved >= SAVE_MAX_DELAY_S:
            delay = 0
        self._save_timer = GLib.timeout_add(delay, self._autosave)
        if any(p.inserted for p in self.session.doc.pages) or cmd.op in (
                "insert_page", "remove_page", "batch"):
            if len(self.canvas.pages) != len(self.session.doc.pages):
                self.refresh_pages()
        self.canvas.queue_draw()

    def _autosave(self) -> bool:
        self._save_timer = 0
        self.save_now()
        return False

    def save_now(self, *, force_backup: bool = False) -> bool:
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = 0
        try:
            wrote = self.session.save(force_backup=force_backup)
        except SaveError as e:
            log.error("save failed: %s", e)
            if not self._save_error_shown:
                self._save_error_shown = True
                self.emit("save-failed", str(e))
            # retry later; the journal already has every change
            self._save_timer = GLib.timeout_add_seconds(5, self._autosave)
            return False
        self._first_unsaved = None
        self._save_error_shown = False
        if wrote:
            self.emit("saved")
        return True

    def close(self) -> None:
        """Final save + release everything. Safe to call twice."""
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = 0
        try:
            self.session.close()
        except SaveError as e:  # journal keeps the data; it's replayed next time
            log.error("final save failed: %s", e)
        finally:
            self.renderer.shutdown()


_ZOOM_MENU = """
<interface>
  <menu id="menu">
    <section>
      <item><attribute name="label">Fit Width</attribute>
            <attribute name="action">win.zoom-fit</attribute></item>
      <item><attribute name="label">Actual Size</attribute>
            <attribute name="action">win.zoom-reset</attribute></item>
    </section>
    <section>
      <item><attribute name="label">Zoom In</attribute>
            <attribute name="action">win.zoom-in</attribute></item>
      <item><attribute name="label">Zoom Out</attribute>
            <attribute name="action">win.zoom-out</attribute></item>
    </section>
  </menu>
</interface>
"""
