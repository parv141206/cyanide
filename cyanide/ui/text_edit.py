"""Inline editor for text boxes, floating over the canvas exactly where the
text will be drawn (same font size at the current zoom)."""

from __future__ import annotations

from dataclasses import replace

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from ..model.annotations import TextAnnot, now  # noqa: E402
from ..model.commands import AddAnnots, RemoveAnnots, UpdateAnnots  # noqa: E402
from ..model.geometry import Rect  # noqa: E402
from . import annot_render  # noqa: E402

MIN_WIDTH_PT = 40.0


class TextEditor:
    def __init__(self, view) -> None:
        self.view = view
        self.annot: TextAnnot | None = None
        self.is_new = False
        self.page = -1
        self._committing = False

        self.textview = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        self.textview.add_css_class("cy-text-editor")
        self.frame = Gtk.Box()
        self.frame.add_css_class("cy-text-frame")
        self.frame.append(self.textview)
        self.textview.set_hexpand(True)
        self.frame.set_visible(False)
        self.buffer = self.textview.get_buffer()
        self.tag = self.buffer.create_tag("style")
        self.buffer.connect("changed", self._on_changed)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.textview.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self.commit())
        self.textview.add_controller(focus)

        view.overlay.add_overlay(self.frame)
        view.overlay.connect("get-child-position", self._position)
        c = view.canvas
        c.connect("zoom-changed", lambda *_: self._restyle())
        for adj in (c.hadjustment, c.vadjustment):
            if adj is not None:
                adj.connect("value-changed", lambda *_: self.frame.queue_resize())

    @property
    def active(self) -> bool:
        return self.annot is not None

    # -------------------------------------------------------------- open
    def open(self, annot: TextAnnot, is_new: bool, page: int) -> None:
        self.commit()
        self.annot, self.is_new, self.page = annot, is_new, page
        if not is_new:
            self.view.layer.set_hidden({annot.id}, owner="text-editor")
        self.buffer.set_text(annot.text)
        self._restyle()
        self.frame.set_visible(True)
        self.frame.queue_resize()
        self.textview.grab_focus()
        end = self.buffer.get_end_iter()
        self.buffer.place_cursor(end)

    def _restyle(self) -> None:
        a = self.annot
        if a is None:
            return
        zoom = self.view.canvas.zoom
        rgba = Gdk.RGBA()
        rgba.parse(a.color)
        self.tag.set_property("size-points", a.font_size * zoom)  # 1 pt on the page
        self.tag.set_property("family", annot_render._family(a.font_family))
        self.tag.set_property("foreground-rgba", rgba)
        pad = int(round(annot_render.TEXT_PAD * self.view.canvas.layout.scale))
        for setter in (self.textview.set_left_margin, self.textview.set_right_margin,
                       self.textview.set_top_margin, self.textview.set_bottom_margin):
            setter(pad)
        self._apply_tag()
        self.frame.queue_resize()

    def _apply_tag(self) -> None:
        self.buffer.apply_tag(self.tag, self.buffer.get_start_iter(), self.buffer.get_end_iter())

    def _on_changed(self, _buf) -> None:
        if self.annot is None:
            return
        self._apply_tag()
        self.frame.queue_resize()

    def _current_text(self) -> str:
        return self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), False)

    def _rect_for(self, text: str) -> Rect:
        a = self.annot
        r = a.rect
        width = max(MIN_WIDTH_PT, r.width)
        h = annot_render.measure_text_height(text, a.font_size, a.font_family, width)
        return Rect(r.x0, r.y0, r.x0 + width, r.y0 + max(h, a.font_size * 1.3))

    # ---------------------------------------------------------- placement
    def _position(self, _overlay: Gtk.Overlay, widget: Gtk.Widget,
                  rect: Gdk.Rectangle) -> bool:
        """Overlay asks where to put ``widget``; we fill in ``rect`` for ours."""
        if widget is not self.frame or self.annot is None:
            return False
        L = self.view.canvas.layout
        if self.page >= len(L.rects):
            return False
        r = L.rect_from_page(self.page, self._rect_for(self._current_text()))
        rect.x = int(r.x0 - self.view.canvas.scroll_x)
        rect.y = int(r.y0 - self.view.canvas.scroll_y)
        rect.width = max(24, int(r.width))
        rect.height = max(16, int(r.height))
        return True

    # ------------------------------------------------------------- finish
    def _on_key(self, _ctl, keyval: int, _code: int, state: Gdk.ModifierType) -> bool:
        if keyval == Gdk.KEY_Escape or (
                keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
                and state & Gdk.ModifierType.CONTROL_MASK):
            self.commit()
            self.view.canvas.grab_focus()
            return True
        return False

    def commit(self) -> None:
        if self.annot is None or self._committing:
            return
        self._committing = True
        try:
            a, is_new = self.annot, self.is_new
            text = self._current_text().rstrip()
            self.annot = None
            self.frame.set_visible(False)
            self.view.layer.set_hidden(set(), owner="text-editor")
            ed = self.view.editor
            if not text.strip():
                if not is_new and a.id in ed.doc:
                    ed.execute(RemoveAnnots.of(ed.doc, [a.id], label="Delete text"))
                return
            self.annot = a  # _rect_for needs it
            rect = self._rect_for(text)
            self.annot = None
            new = replace(a, text=text, rect=rect, modified=now())
            if is_new:
                ed.execute(AddAnnots((new,), label="Add text"))
            elif a.id in ed.doc:
                old = ed.doc.get(a.id)
                if (old.text, old.rect) != (new.text, new.rect):
                    ed.execute(UpdateAnnots((old,), (replace(new, color=old.color,
                                                             font_size=old.font_size),),
                                            label="Edit text"))
        finally:
            self._committing = False
            self.view.canvas.queue_draw()
