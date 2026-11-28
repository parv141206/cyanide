"""Annotation tools. Each tool turns pointer input into model commands.

Tools work in *page space* (PDF points, unrotated) via the Editor, and draw
their live previews themselves; nothing touches the document until a
gesture ends, so one gesture = one undo step.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import TYPE_CHECKING

import cairo
import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from ..model.annotations import (Annotation, InkAnnot, MarkupAnnot, ShapeAnnot, TextAnnot,
                                 now)  # noqa: E402
from ..model.commands import AddAnnots, RemoveAnnots, UpdateAnnots  # noqa: E402
from ..model.geometry import Point, Rect  # noqa: E402
from ..model.hittest import in_band, topmost  # noqa: E402
from ..model.ink import Stabilizer, arrow_head, simplify  # noqa: E402
from ..pdf.textsnap import Selection, select_words, word_index_at  # noqa: E402
from . import annot_render, gpu_draw  # noqa: E402

if TYPE_CHECKING:
    from .editor import Editor

# Xournal++'s default palette — the user's choice.
PALETTE = ["#000000", "#008000", "#00c0ff", "#00ff00", "#3333cc", "#808080",
           "#ff0000", "#ff00ff", "#ff8000", "#ffff00", "#ffffff"]

DEFAULTS: dict[str, dict] = {
    "select": {},
    "highlight": {"color": "#ffff00", "opacity": 0.5, "snap": True, "width": 14.0},
    "underline": {"color": "#ff0000", "style": "underline"},
    "pen": {"color": "#000000", "width": 2.0, "smoothing": 0.5, "arrow": False},
    "shapes": {"color": "#ff0000", "width": 2.0, "shape": "rect", "fill": False},
    "text": {"color": "#000000", "size": 14.0, "font": "Excalifont"},
    "textselect": {},
    "eraser": {},
}

HANDLE_R = 5.0     # px, resize handle radius
PICK_PX = 6.0      # px, pick tolerance


class Ptr:
    """A pointer event in widget coordinates."""

    def __init__(self, x: float, y: float, state: Gdk.ModifierType) -> None:
        self.x, self.y, self.state = x, y, state

    @property
    def shift(self) -> bool:
        return bool(self.state & Gdk.ModifierType.SHIFT_MASK)

    @property
    def ctrl(self) -> bool:
        return bool(self.state & Gdk.ModifierType.CONTROL_MASK)


class Tool:
    name = ""
    label = ""
    cursor = "default"

    def __init__(self, ed: "Editor") -> None:
        self.ed = ed

    @property
    def opts(self) -> dict:
        return self.ed.tool_options(self.name)

    def press(self, p: Ptr) -> None: ...
    def drag(self, p: Ptr) -> None: ...
    def release(self, p: Ptr) -> None: ...
    def double_click(self, p: Ptr) -> None: ...

    def motion(self, p: Ptr) -> None:
        self.ed.set_cursor(self.cursor)

    def cancel(self) -> None: ...
    def activate(self) -> None: ...

    def deactivate(self) -> None:
        self.cancel()

    def key(self, keyval: int, state: Gdk.ModifierType) -> bool:
        return False

    def paint(self, snapshot: Gtk.Snapshot) -> None: ...

    @property
    def busy(self) -> bool:
        return False


# ---------------------------------------------------------------- freehand

class _Stroke:
    def __init__(self, page: int, start: Point, strength: float) -> None:
        self.page = page
        self.stab = Stabilizer(strength)
        self.stab.add(start)
        self.start = start
        self.last = start

    def points(self) -> list[Point]:
        pts = list(self.stab.points)
        if pts and pts[-1] != self.last:
            pts.append(self.last)
        return pts


class PenTool(Tool):
    name, label, cursor = "pen", "Pen", "crosshair"
    highlighter = False

    def __init__(self, ed: "Editor") -> None:
        super().__init__(ed)
        self.stroke: _Stroke | None = None

    @property
    def busy(self) -> bool:
        return self.stroke is not None

    def _width(self) -> float:
        return float(self.opts.get("width", 2.0))

    def _strength(self) -> float:
        return float(self.opts.get("smoothing", 0.5))

    def press(self, p: Ptr) -> None:
        i = self.ed.page_at(p)
        if i is None:
            return
        self.stroke = _Stroke(i, self.ed.clamp(i, self.ed.to_page(i, p)), self._strength())
        self.ed.redraw()

    def drag(self, p: Ptr) -> None:
        s = self.stroke
        if s is None:
            return
        pt = self.ed.clamp(s.page, self.ed.to_page(s.page, p))
        if p.shift:  # straight line from the start
            s.stab = Stabilizer(0)
            s.stab.add(s.start)
            s.last = pt
        else:
            s.stab.add(pt)
            s.last = pt
        self.ed.redraw()

    def _make(self, pts: list[Point]) -> InkAnnot:
        return InkAnnot(page_id=self.ed.page_id(self.stroke.page), strokes=(tuple(pts),),
                        width=self._width(), color=self.opts["color"],
                        opacity=float(self.opts.get("opacity", 1.0)) if self.highlighter else 1.0,
                        highlighter=self.highlighter,
                        arrow=bool(self.opts.get("arrow", False)) and not self.highlighter)

    def release(self, p: Ptr) -> None:
        s = self.stroke
        if s is None:
            return
        pts = s.points() if p.shift else s.stab.finish(s.last)
        pts = simplify(pts, 0.12 if not self.highlighter else 0.3)
        if len(pts) == 1:
            pts = [pts[0], Point(pts[0].x + 0.01, pts[0].y)]  # a dot
        self.ed.execute(AddAnnots((self._make(pts),),
                                  label="Highlight" if self.highlighter else "Draw"))
        self.stroke = None
        self.ed.redraw()

    def cancel(self) -> None:
        self.stroke = None
        self.ed.redraw()

    def paint(self, snapshot: Gtk.Snapshot) -> None:
        """Live stroke as a GPU path (no raster surface, cheap at any zoom)."""
        s = self.stroke
        if s is None:
            return
        pts = s.points()
        if not pts:
            return
        canvas_pts = [self.ed.to_canvas(s.page, p) for p in pts]
        alpha = float(self.opts.get("opacity", 0.5)) if self.highlighter else 1.0
        color = gpu_draw.rgba(self.opts["color"], alpha)
        width = self._width() * self.ed.scale
        gpu_draw.stroke(snapshot, gpu_draw.smooth_polyline(canvas_pts), width, color)
        if self.opts.get("arrow") and not self.highlighter:
            head = arrow_head(pts, self._width())
            if head:
                wing = [self.ed.to_canvas(s.page, q) for q in head]
                gpu_draw.stroke(snapshot, gpu_draw.poly_path(wing),
                                width, color)


# ---------------------------------------------------------- text markup

class MarkupTool(Tool):
    """Highlight (snapped to text, or freehand where there's no text / snap
    off) and underline/strikeout (always snapped)."""
    name, label, cursor = "highlight", "Highlight", "text"

    def __init__(self, ed: "Editor") -> None:
        super().__init__(ed)
        self.mode: str | None = None  # "text" | "free"
        self.page = -1
        self.start = Point(0, 0)
        self.sel: Selection | None = None
        self.free = PenTool(ed)
        self.free.highlighter = True
        self.free.name = self.name  # share options (colour, width) with this tool

    @property
    def style(self) -> str:
        return "highlight" if self.name == "highlight" else self.opts.get("style", "underline")

    @property
    def busy(self) -> bool:
        return self.mode is not None

    def _words(self, i: int):
        src = self.ed.source_index(i)
        return self.ed.text.words(src) if src is not None else []

    def _snap(self) -> bool:
        return self.name != "highlight" or bool(self.opts.get("snap", True))

    def motion(self, p: Ptr) -> None:
        i = self.ed.page_at(p)
        over_text = False
        if i is not None and self._snap():
            over_text = word_index_at(self._words(i), self.ed.to_page(i, p), exact=True,
                                      slop=2.5) is not None
        if over_text:
            self.ed.set_cursor("text")
        else:
            self.ed.set_cursor("crosshair" if self.name == "highlight" else "default")

    def press(self, p: Ptr) -> None:
        i = self.ed.page_at(p)
        if i is None:
            return
        pt = self.ed.to_page(i, p)
        words = self._words(i)
        if self._snap() and word_index_at(words, pt, exact=True, slop=2.5) is not None:
            self.mode, self.page, self.start = "text", i, pt
            self.sel = select_words(words, pt, pt)
        elif self.name == "highlight":
            self.mode = "free"
            self.free.press(p)
        else:
            self.ed.hint("Underline and strikeout snap to text — start on a word")
        self.ed.redraw()

    def drag(self, p: Ptr) -> None:
        if self.mode == "text":
            self.sel = select_words(self._words(self.page), self.start,
                                    self.ed.to_page(self.page, p)) or self.sel
            self.ed.redraw()
        elif self.mode == "free":
            self.free.drag(p)

    def release(self, p: Ptr) -> None:
        if self.mode == "text" and self.sel is not None:
            opacity = float(self.opts.get("opacity", 0.5)) if self.style == "highlight" else 1.0
            a = MarkupAnnot(page_id=self.ed.page_id(self.page), style=self.style,
                            rects=self.sel.rects, text=self.sel.text, color=self.opts["color"],
                            opacity=opacity)
            self.ed.execute(AddAnnots((a,), label=self.style.capitalize()))
        elif self.mode == "free":
            self.free.release(p)
        self.mode, self.sel = None, None
        self.ed.redraw()

    def cancel(self) -> None:
        self.free.cancel()
        self.mode, self.sel = None, None
        self.ed.redraw()

    def paint(self, snapshot: Gtk.Snapshot) -> None:
        if self.mode == "text" and self.sel is not None:
            opacity = float(self.opts.get("opacity", 0.5)) if self.style == "highlight" else 1.0
            color = gpu_draw.rgba(self.opts["color"], opacity)
            L = self.ed.canvas.layout
            for r in self.sel.rects:
                c = L.rect_from_page(self.page, r)
                if self.style == "highlight":
                    snapshot.append_color(color, gpu_draw.rect(c.x0, c.y0, c.width, c.height))
                else:
                    t = max(1.0, c.height / 14)
                    y = c.y1 - c.height * 0.1 if self.style == "underline" else \
                        (c.y0 + c.y1) / 2 + c.height * 0.05
                    snapshot.append_color(color, gpu_draw.rect(c.x0, y - t / 2, c.width, t))
        elif self.mode == "free":
            self.free.paint(snapshot)


class UnderlineTool(MarkupTool):
    name, label = "underline", "Underline"


# ------------------------------------------------------------ select text

class TextSelectTool(Tool):
    """Plain text selection, like any PDF viewer. Ctrl+C copies; the dock
    offers one-click highlight / underline / strikeout of the selection."""
    name, label, cursor = "textselect", "Select Text", "text"

    def __init__(self, ed: "Editor") -> None:
        super().__init__(ed)
        self.page = -1
        self.start = Point(0, 0)
        self.dragging = False

    @property
    def busy(self) -> bool:
        return self.dragging

    def _words(self, i: int):
        src = self.ed.source_index(i)
        return self.ed.text.words(src) if src is not None else []

    def motion(self, p: Ptr) -> None:
        i = self.ed.page_at(p)
        over = i is not None and word_index_at(self._words(i), self.ed.to_page(i, p),
                                               exact=True, slop=2.5) is not None
        self.ed.set_cursor("text" if over else "default")

    def press(self, p: Ptr) -> None:
        i = self.ed.page_at(p)
        self.ed.set_text_selection(None)
        if i is None:
            return
        self.page, self.start = i, self.ed.to_page(i, p)
        self.dragging = True

    def drag(self, p: Ptr) -> None:
        if not self.dragging:
            return
        words = self._words(self.page)
        if word_index_at(words, self.start, exact=False) is None:
            return
        sel = select_words(words, self.start, self.ed.to_page(self.page, p))
        self.ed.set_text_selection((self.page, sel) if sel else None, notify=False)

    def release(self, p: Ptr) -> None:
        self.dragging = False
        self.ed.set_text_selection(self.ed.text_selection)  # announce the final selection

    def double_click(self, p: Ptr) -> None:
        i = self.ed.page_at(p)
        if i is None:
            return
        pt = self.ed.to_page(i, p)
        words = self._words(i)
        k = word_index_at(words, pt, exact=True, slop=2.5)
        if k is not None:
            w = words[k]
            self.ed.set_text_selection((i, Selection((w.rect,), w.text)))

    def cancel(self) -> None:
        self.dragging = False

    def deactivate(self) -> None:
        self.dragging = False
        self.ed.set_text_selection(None)


# ----------------------------------------------------------------- shapes

def constrain(shape: str, s: Point, e: Point) -> Point:
    dx, dy = e.x - s.x, e.y - s.y
    if shape in ("line", "arrow"):
        ang = math.atan2(dy, dx)
        snap = round(ang / (math.pi / 4)) * (math.pi / 4)
        d = math.hypot(dx, dy)
        return Point(s.x + d * math.cos(snap), s.y + d * math.sin(snap))
    m = max(abs(dx), abs(dy))
    return Point(s.x + math.copysign(m, dx or 1), s.y + math.copysign(m, dy or 1))


class ShapeTool(Tool):
    name, label, cursor = "shapes", "Shapes", "crosshair"

    def __init__(self, ed: "Editor") -> None:
        super().__init__(ed)
        self.page = -1
        self.start: Point | None = None
        self.end: Point | None = None

    @property
    def busy(self) -> bool:
        return self.start is not None

    def press(self, p: Ptr) -> None:
        i = self.ed.page_at(p)
        if i is None:
            return
        self.page = i
        self.start = self.end = self.ed.to_page(i, p)

    def drag(self, p: Ptr) -> None:
        if self.start is None:
            return
        e = self.ed.clamp(self.page, self.ed.to_page(self.page, p))
        self.end = constrain(self.opts["shape"], self.start, e) if p.shift else e
        self.ed.redraw()

    def _make(self) -> ShapeAnnot:
        o = self.opts
        return ShapeAnnot(page_id=self.ed.page_id(self.page), shape=o["shape"],
                          start=self.start, end=self.end, width=float(o["width"]),
                          color=o["color"], fill=o["color"] if o.get("fill") else None,
                          fill_opacity=0.22)

    def release(self, p: Ptr) -> None:
        if self.start is None:
            return
        if math.hypot(self.end.x - self.start.x, self.end.y - self.start.y) * self.ed.scale > 4:
            self.ed.execute(AddAnnots((self._make(),), label=self.opts["shape"].capitalize()))
        self.start = self.end = None
        self.ed.redraw()

    def cancel(self) -> None:
        self.start = self.end = None
        self.ed.redraw()

    def paint(self, snapshot: Gtk.Snapshot) -> None:
        if self.start is None or self.end is None or self.start == self.end:
            return
        o = self.opts
        color = gpu_draw.rgba(o["color"])
        fill = gpu_draw.rgba(o["color"], 0.22) if o.get("fill") else None
        gpu_draw.shape(snapshot, o["shape"], self.ed.to_canvas(self.page, self.start),
                       self.ed.to_canvas(self.page, self.end), float(o["width"]) * self.ed.scale,
                       color, fill)


# ------------------------------------------------------------------- text

class TextTool(Tool):
    name, label, cursor = "text", "Text", "text"

    def motion(self, p: Ptr) -> None:
        hit = self.ed.annot_at(p, kinds=("text",))
        self.ed.set_cursor("pointer" if hit else "text")

    def press(self, p: Ptr) -> None:
        hit = self.ed.annot_at(p, kinds=("text",))
        if hit is not None:
            self.ed.edit_text(hit, is_new=False)
            return
        i = self.ed.page_at(p)
        if i is None:
            return
        pt = self.ed.to_page(i, p)
        size = float(self.opts.get("size", 12.0))
        spec = self.ed.spec(i)
        width = max(80.0, min(240.0, spec.width - pt.x - 12))
        top = pt.y - size * 0.75
        height = annot_render.measure_text_height("", size, self.opts.get("font", "Excalifont"), width)
        a = TextAnnot(page_id=self.ed.page_id(i),
                      rect=Rect(pt.x - annot_render.TEXT_PAD, top, pt.x + width, top + height),
                      text="", font_size=size, color=self.opts["color"],
                      font_family=self.opts.get("font", "Excalifont"))
        self.ed.edit_text(a, is_new=True)


# ----------------------------------------------------------------- eraser

class EraserTool(Tool):
    """Object eraser: anything you touch while dragging disappears."""
    name, label, cursor = "eraser", "Eraser", "crosshair"

    def __init__(self, ed: "Editor") -> None:
        super().__init__(ed)
        self.doomed: list[str] = []
        self.active = False

    @property
    def busy(self) -> bool:
        return self.active

    def press(self, p: Ptr) -> None:
        self.active = True
        self.doomed = []
        self.drag(p)

    def drag(self, p: Ptr) -> None:
        if not self.active:
            return
        a = self.ed.annot_at(p, slop=2.0)
        if a is not None and a.id not in self.doomed:
            self.doomed.append(a.id)
            self.ed.layer.set_hidden(set(self.doomed))
            self.ed.redraw()

    def release(self, p: Ptr) -> None:
        ids = [i for i in self.doomed if i in self.ed.doc]
        self.ed.layer.set_hidden(set())
        if ids:
            self.ed.execute(RemoveAnnots.of(self.ed.doc, ids, label="Erase"))
        self.cancel()

    def cancel(self) -> None:
        self.active = False
        self.doomed = []
        self.ed.layer.set_hidden(set())
        self.ed.redraw()


# ----------------------------------------------------------------- select

class SelectTool(Tool):
    name, label, cursor = "select", "Select", "default"

    def __init__(self, ed: "Editor") -> None:
        super().__init__(ed)
        self.mode: str | None = None  # "move" | "resize" | "band"
        self.page = -1
        self.start = Point(0, 0)
        self.cur = Point(0, 0)
        self.handle = -1
        self.band_start = (0.0, 0.0)
        self.band_end = (0.0, 0.0)
        self.preview: list[Annotation] = []
        self.target_page = -1

    @property
    def busy(self) -> bool:
        return self.mode is not None

    # -- helpers
    def _selected(self) -> list[Annotation]:
        return [self.ed.doc.get(i) for i in self.ed.selection if i in self.ed.doc]

    def _handles(self) -> list[tuple[float, float]]:
        """Canvas positions of the 8 resize handles of a single selection."""
        sel = self._selected()
        if len(sel) != 1 or not sel[0].resizable:
            return []
        a = sel[0]
        i = self.ed.page_index_of(a.page_id)
        if i is None:
            return []
        b = a.bbox()
        xm, ym = (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2
        pts = [(b.x0, b.y0), (xm, b.y0), (b.x1, b.y0), (b.x1, ym),
               (b.x1, b.y1), (xm, b.y1), (b.x0, b.y1), (b.x0, ym)]
        out = []
        for x, y in pts:
            c = self.ed.canvas.layout.from_page(i, Point(x, y))
            out.append((c.x, c.y))
        return out

    def _handle_at(self, p: Ptr) -> int:
        cx, cy = self.ed.content(p)
        for k, (hx, hy) in enumerate(self._handles()):
            if math.hypot(cx - hx, cy - hy) <= HANDLE_R + 3:
                return k
        return -1

    def _handle_cursor(self, k: int) -> str:
        hs = self._handles()
        if not hs:
            return "default"
        cx = sum(h[0] for h in hs) / len(hs)
        cy = sum(h[1] for h in hs) / len(hs)
        dx, dy = hs[k][0] - cx, hs[k][1] - cy
        if abs(dx) < 1:
            return "ns-resize"
        if abs(dy) < 1:
            return "ew-resize"
        return "nwse-resize" if (dx > 0) == (dy > 0) else "nesw-resize"

    # -- input
    def motion(self, p: Ptr) -> None:
        k = self._handle_at(p)
        if k >= 0:
            self.ed.set_cursor(self._handle_cursor(k))
            self.ed.set_hover(None)
            return
        a = self.ed.annot_at(p)
        self.ed.set_hover(a.id if a else None)
        if a is None:
            self.ed.set_cursor("default")
        elif a.id in self.ed.selection and a.movable:
            self.ed.set_cursor("move")
        else:
            self.ed.set_cursor("pointer")

    def press(self, p: Ptr) -> None:
        self.ed.canvas.grab_focus()
        k = self._handle_at(p)
        if k >= 0:
            a = self._selected()[0]
            self.mode, self.handle = "resize", k
            self.page = self.ed.page_index_of(a.page_id)
            self.start = self.cur = self.ed.to_page(self.page, p)
            self.ed.layer.set_hidden({a.id})
            return
        a = self.ed.annot_at(p)
        if a is not None:
            if p.shift:
                sel = list(self.ed.selection)
                if a.id in sel:
                    sel.remove(a.id)
                else:
                    sel.append(a.id)
                self.ed.set_selection(sel)
                return
            if a.id not in self.ed.selection:
                self.ed.set_selection([a.id])
            self.mode = "move"
            self.page = self.ed.page_index_of(a.page_id)
            self.start = self.cur = self.ed.to_page(self.page, p)
            self.target_page = self.page
            return
        if not p.shift:
            self.ed.set_selection([])
        self.mode = "band"
        self.band_start = self.band_end = self.ed.content(p)

    def drag(self, p: Ptr) -> None:
        if self.mode == "band":
            self.band_end = self.ed.content(p)
            self.ed.redraw()
        elif self.mode == "move":
            movable = [a for a in self._selected() if a.movable]
            if not movable:
                return
            self.ed.layer.set_hidden({a.id for a in movable})
            target = self.ed.page_at(p)
            pages = {a.page_id for a in movable}
            if target is None or len(pages) > 1:
                target = self.page
            self.target_page = target
            # Pointer position in the target page's coordinates. Measuring the delta
            # from the press point keeps the annotation at the same spot under the
            # pointer, and lands it at the same relative spot on another page.
            here = self.ed.to_page(target, p)
            dx, dy = here.x - self.start.x, here.y - self.start.y
            if p.shift:  # constrain to the dominant axis
                if abs(dx) > abs(dy):
                    dy = 0.0
                else:
                    dx = 0.0
            self.preview = []
            for a in movable:
                b = a.moved(dx, dy)
                if target != self.page:
                    b = b.on_page(self.ed.page_id(target))
                self.preview.append(b)
            self.ed.redraw()
        elif self.mode == "resize":
            a = self._selected()[0]
            self.cur = self.ed.to_page(self.page, p)
            nb = self._resized_bbox(a, self.cur, keep_aspect=p.shift or a.kind == "image")
            if nb is not None:
                self.preview = [a.resized(nb)]
            self.ed.redraw()

    def _resized_bbox(self, a: Annotation, pt: Point, keep_aspect: bool) -> Rect | None:
        b = a.bbox()
        x0, y0, x1, y1 = b.x0, b.y0, b.x1, b.y1
        k = self.handle
        if k in (0, 6, 7):
            x0 = pt.x
        if k in (2, 3, 4):
            x1 = pt.x
        if k in (0, 1, 2):
            y0 = pt.y
        if k in (4, 5, 6):
            y1 = pt.y
        if keep_aspect and b.width > 0 and b.height > 0 and k in (0, 2, 4, 6):
            ratio = b.width / b.height
            w, h = abs(x1 - x0), abs(y1 - y0)
            if w / max(h, 1e-6) > ratio:
                h = w / ratio
            else:
                w = h * ratio
            if k in (0, 6):
                x0 = x1 - w
            else:
                x1 = x0 + w
            if k in (0, 2):
                y0 = y1 - h
            else:
                y1 = y0 + h
        nb = Rect.from_points(Point(x0, y0), Point(x1, y1))
        min_size = 4.0
        if nb.width < min_size or nb.height < min_size:
            return None
        return nb

    def release(self, p: Ptr) -> None:
        if self.mode == "band":
            sx, sy = self.band_start
            ex, ey = self.band_end
            band_c = Rect.from_points(Point(sx, sy), Point(ex, ey))
            hits: list[str] = list(self.ed.selection) if p.shift else []
            L = self.ed.canvas.layout
            for i in L.visible(band_c.y0, band_c.y1):
                pr = L.rects[i]
                if not pr.intersects(band_c):
                    continue
                a = L.to_page(i, band_c.x0, band_c.y0)
                b = L.to_page(i, band_c.x1, band_c.y1)
                band = Rect.from_points(a, b)
                for an in in_band(self.ed.doc.annotations_on(self.ed.page_id(i)), band):
                    if an.id not in hits:
                        hits.append(an.id)
            self.ed.set_selection(hits)
        elif self.mode in ("move", "resize") and self.preview:
            old = tuple(self.ed.doc.get(a.id) for a in self.preview)
            new = tuple(replace(a, modified=now()) for a in self.preview)
            if old != new:
                label = "Move" if self.mode == "move" else "Resize"
                self.ed.execute(UpdateAnnots(old, new, label=label))
        self._end()

    def _end(self) -> None:
        self.mode = None
        self.preview = []
        self.ed.layer.set_hidden(set())
        self.ed.redraw()

    def cancel(self) -> None:
        self._end()

    def deactivate(self) -> None:
        self._end()
        self.ed.set_hover(None)

    def double_click(self, p: Ptr) -> None:
        a = self.ed.annot_at(p, kinds=("text",))
        if a is not None:
            self.ed.edit_text(a, is_new=False)

    def key(self, keyval: int, state: Gdk.ModifierType) -> bool:
        sel = self._selected()
        if keyval in (Gdk.KEY_Delete, Gdk.KEY_BackSpace, Gdk.KEY_KP_Delete) and sel:
            self.ed.delete_selection()
            return True
        if keyval == Gdk.KEY_Escape and sel:
            self.ed.set_selection([])
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and len(sel) == 1 and sel[0].kind == "text":
            self.ed.edit_text(sel[0], is_new=False)
            return True
        arrows = {Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0),
                  Gdk.KEY_Up: (0, -1), Gdk.KEY_Down: (0, 1)}
        if keyval in arrows and sel:
            step = 10.0 if state & Gdk.ModifierType.SHIFT_MASK else 1.0
            dx, dy = arrows[keyval]
            movable = [a for a in sel if a.movable]
            if movable:
                self.ed.execute(UpdateAnnots(tuple(movable),
                                             tuple(a.moved(dx * step, dy * step) for a in movable),
                                             label="Nudge"))
            return True
        return False

    # -- drawing
    def paint(self, snapshot: Gtk.Snapshot) -> None:
        ed = self.ed
        L = ed.canvas.layout
        hover = ed.hover if ed.hover not in ed.selection else None
        h_annot = ed.doc.get(hover) if hover and hover in ed.doc else None
        boxes = self.preview or self._selected()
        if not (self.preview or boxes or h_annot or self.mode == "band"):
            return  # nothing to draw: add nothing to the frame
        accent = ed.canvas.theme.accent
        for a in self.preview:  # moved/resized copies, raster limited to their bounds
            i = ed.page_index_of(a.page_id)
            if i is not None:
                ed.paint_on_page(snapshot, i,
                                 lambda cr, spec, a=a: annot_render.draw(cr, a, spec),
                                 bounds=a.bbox().inflated(4))

        def bbox_canvas(a: Annotation) -> Rect | None:
            i = ed.page_index_of(a.page_id)
            if i is None or i >= len(L.rects):
                return None
            return L.rect_from_page(i, a.bbox()).inflated(4)

        if h_annot is not None and self.mode is None:
            r = bbox_canvas(h_annot)
            if r is not None:
                gpu_draw.outline_box(snapshot, r.x0, r.y0, r.width, r.height, 6,
                                     gpu_draw.with_alpha(accent, 0.45), 1,
                                     gpu_draw.with_alpha(accent, 0.10))
        for a in boxes:
            r = bbox_canvas(a)
            if r is not None:
                gpu_draw.outline_box(snapshot, r.x0, r.y0, r.width, r.height, 6,
                                     gpu_draw.with_alpha(accent, 0.9), 1.5)
        if self.mode is None:
            for hx, hy in self._handles():
                gpu_draw.handle(snapshot, hx, hy, HANDLE_R, accent)
        if self.mode == "band":
            r = Rect.from_points(Point(*self.band_start), Point(*self.band_end))
            gpu_draw.outline_box(snapshot, r.x0, r.y0, max(r.width, 1), max(r.height, 1), 4,
                                 gpu_draw.with_alpha(accent, 0.8), 1,
                                 gpu_draw.with_alpha(accent, 0.12))


def _rrect(cr: cairo.Context, r: Rect, rad: float) -> None:
    annot_render._round_rect(cr, r.x0, r.y0, r.width, r.height, rad)


TOOL_CLASSES = [SelectTool, TextSelectTool, MarkupTool, UnderlineTool, PenTool, ShapeTool,
                TextTool, EraserTool]
TOOL_KEYS = {"select": "v", "textselect": "x", "highlight": "h", "underline": "u", "pen": "p",
             "shapes": "s", "text": "t", "eraser": "e"}

__all__ = ["PALETTE", "DEFAULTS", "TOOL_CLASSES", "TOOL_KEYS", "Ptr", "Tool", "topmost"]
