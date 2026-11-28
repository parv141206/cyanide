"""An open document: canvas + overlays + the project that persists it.

Owns autosave: every change is journaled immediately by the session; the
sidecar is saved ~1 s after the last change (never later than 5 s after the
first unsaved one). In single-file mode the ``.cyanide.pdf`` is regenerated
in a background process a little later (see BundleWriter). The window also
saves on focus loss and on close.
"""

from __future__ import annotations

import logging
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, GObject, Gtk  # noqa: E402

from ..model.commands import Command  # noqa: E402
from ..persistence import SaveError  # noqa: E402
from ..project import BUNDLE, Project  # noqa: E402
from .bundle_writer import BundleWriter  # noqa: E402
from .annot_layer import AnnotationLayer, ImageCache  # noqa: E402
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
        "bundle-written": (GObject.SignalFlags.RUN_FIRST, None, (bool, str)),
        "page-changed": (GObject.SignalFlags.RUN_FIRST, None, (int, int)),
    }

    def __init__(self, project: Project, app) -> None:
        super().__init__()
        self.app = app
        self.set_layout_manager(Gtk.BinLayout())
        self.project = project
        self.session = project.session
        self.info = project.info
        self._save_timer = 0
        self._first_unsaved: float | None = None
        self._save_error_shown = False
        self._closed = False
        self.bundle_writer: BundleWriter | None = None
        if project.mode == BUNDLE:
            self.bundle_writer = BundleWriter(
                project, lambda ok, msg: self.emit("bundle-written", ok, msg))

        self.renderer = RenderService(str(project.render_path),
                                      show_pdf_annots=not self.session.doc.pdf_annots_imported)
        self.canvas = DocumentCanvas()
        self.canvas.scroll_multiplier = app.settings.scroll_speed
        self.images = ImageCache(self.session.image_path)
        self.layer = AnnotationLayer(self.session, self.images)
        self.canvas.layer = self.layer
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

        from .editor import Editor
        from .text_edit import TextEditor
        from .toolbar import Toolbar
        self.editor = Editor(self, app.settings, app.save_settings)
        self.text_editor = TextEditor(self)
        self.toolbar = Toolbar(self.editor, app)
        self.overlay.add_overlay(self.toolbar)
        self.set_focusable(True)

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
                                        p.source_index, page_id=p.id))
            elif p.source_index is not None:
                # PDF lost pages since annotating: show an empty placeholder sheet
                pages.append(CanvasPage(PageSpec(595, 842), None, page_id=p.id))
            else:
                pages.append(CanvasPage(PageSpec(p.width, p.height), None, p.background,
                                        page_id=p.id))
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
        if self.bundle_writer is not None:
            self.bundle_writer.schedule()
        return True

    def flush(self) -> None:
        """Save everything promptly (window lost focus, logout…)."""
        self.save_now()
        if self.bundle_writer is not None:
            self.bundle_writer.write_soon()

    def close(self) -> None:
        """Final save + bundle write + release everything. Safe to call twice."""
        if self._closed:
            return
        self._closed = True
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = 0
        try:
            self.text_editor.commit()
            self.editor.close()
        except Exception as e:  # noqa: BLE001
            log.error("closing editor failed: %s", e)
        try:
            if self.bundle_writer is not None:
                self.bundle_writer.finish()
            self.project.close()
        except Exception as e:  # noqa: BLE001 — journal/workdir keep the data
            log.error("final save failed: %s", e)
        finally:
            if self.bundle_writer is not None:
                self.bundle_writer.shutdown()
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
