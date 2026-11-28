"""Drawing annotations with cairo, in page coordinates (PDF points).

Two passes per page:
* **marker** pass (highlights, highlighter ink) — composited onto the page
  with a *multiply* blend, so text stays black under the colour like a real
  highlighter pen;
* **normal** pass — everything else, drawn on top.
"""

from __future__ import annotations

import math
from typing import Callable, Iterable

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

from ..model.annotations import (Annotation, ImageAnnot, InkAnnot, MarkupAnnot, ShapeAnnot,
                                 TextAnnot, hex_to_rgb)
from ..model.geometry import Point, Rect  # noqa: F401
from ..model.ink import smooth_path  # noqa: E402
from .layout import PageSpec  # noqa: E402

ImageLoader = Callable[[str], "cairo.ImageSurface | None"]
TEXT_PAD = 2.0  # points between a text box's edge and its text


def is_marker(a: Annotation) -> bool:
    return (isinstance(a, MarkupAnnot) and a.style == "highlight") or (
        isinstance(a, InkAnnot) and a.highlighter)


def page_matrix(spec: PageSpec, x0: float, y0: float, scale: float) -> cairo.Matrix:
    """Unrotated page points → canvas pixels (page shown at x0, y0)."""
    w, h, r = spec.width, spec.height, spec.rotation
    if r == 90:
        m = cairo.Matrix(0, 1, -1, 0, h, 0)
    elif r == 180:
        m = cairo.Matrix(-1, 0, 0, -1, w, h)
    elif r == 270:
        m = cairo.Matrix(0, -1, 1, 0, 0, w)
    else:
        m = cairo.Matrix()
    return m.multiply(cairo.Matrix(scale, 0, 0, scale, x0, y0))


def _rgba(cr: cairo.Context, color: str, alpha: float) -> None:
    r, g, b = hex_to_rgb(color)
    cr.set_source_rgba(r, g, b, alpha)


def _path(cr: cairo.Context, pts: tuple[Point, ...]) -> None:
    cr.move_to(pts[0].x, pts[0].y)
    if len(pts) == 1:
        cr.line_to(pts[0].x + 0.01, pts[0].y)
        return
    for c1, c2, end in smooth_path(pts):
        cr.curve_to(c1.x, c1.y, c2.x, c2.y, end.x, end.y)


def draw(cr: cairo.Context, a: Annotation, spec: PageSpec, images: ImageLoader | None = None,
         alpha_scale: float = 1.0) -> None:
    """Draw ``a`` with ``cr`` already transformed to page space (page_matrix)."""
    cr.save()
    # Start clean: a path or current point left by the previous annotation
    # (e.g. after drawing text) would otherwise be joined onto this one.
    cr.new_path()
    alpha = a.opacity * alpha_scale
    if isinstance(a, MarkupAnnot):
        _rgba(cr, a.color, alpha)
        for r in a.rects:
            h = r.height
            if a.style == "highlight":
                _round_rect(cr, r.x0 - 0.5, r.y0 - 0.5, r.width + 1, h + 1, min(2.0, h / 5))
                cr.fill()
            else:
                t = max(0.6, h / 14)
                y = r.y1 - h * 0.1 if a.style == "underline" else (r.y0 + r.y1) / 2 + h * 0.05
                cr.rectangle(r.x0, y - t / 2, r.width, t)
                cr.fill()
    elif isinstance(a, InkAnnot):
        _rgba(cr, a.color, alpha)
        cr.set_line_width(a.width)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for s in a.drawn_strokes():
            _path(cr, s)
            cr.stroke()
    elif isinstance(a, ShapeAnnot):
        draw_shape(cr, a.shape, a.start, a.end, a.width, a.color, alpha, a.fill, a.fill_opacity)
    elif isinstance(a, TextAnnot):
        _upright(cr, spec, a.rect)
        x, y, w, h = _upright_rect(spec, a.rect)
        layout = text_layout(cr, a.text, a.font_size, a.font_family, w)
        _rgba(cr, a.color, alpha)
        cr.move_to(x + TEXT_PAD, y + TEXT_PAD)
        PangoCairo.show_layout(cr, layout)
        cr.new_path()
    elif isinstance(a, ImageAnnot):
        _upright(cr, spec, a.rect)
        x, y, w, h = _upright_rect(spec, a.rect)
        surf = images(a.image_ref) if images else None
        if surf is None:
            cr.rectangle(x, y, w, h)
            cr.set_source_rgba(0.5, 0.5, 0.5, 0.25 * alpha_scale)
            cr.fill()
        else:
            sw, sh = surf.get_width(), surf.get_height()
            cr.translate(x, y)
            cr.scale(w / max(sw, 1), h / max(sh, 1))
            cr.set_source_surface(surf, 0, 0)
            cr.get_source().set_filter(cairo.FILTER_GOOD)
            cr.paint_with_alpha(alpha)
    cr.restore()


def draw_shape(cr: cairo.Context, shape: str, s: Point, e: Point, width: float, color: str,
               alpha: float, fill: str | None = None, fill_opacity: float = 0.25) -> None:
    cr.set_line_width(width)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    if shape in ("line", "arrow"):
        ex, ey = e.x, e.y
        if shape == "arrow":
            ang = math.atan2(e.y - s.y, e.x - s.x)
            head = max(9.0, width * 4.5)
            spread = math.radians(24)
            back = head * math.cos(spread)
            ex, ey = e.x - back * math.cos(ang) * 0.85, e.y - back * math.sin(ang) * 0.85
        _rgba(cr, color, alpha)
        cr.move_to(s.x, s.y)
        cr.line_to(ex, ey)
        cr.stroke()
        if shape == "arrow":
            cr.move_to(e.x, e.y)
            for side in (spread, -spread):
                cr.line_to(e.x - head * math.cos(ang + side), e.y - head * math.sin(ang + side))
            cr.close_path()
            cr.fill()
        return
    x0, y0 = min(s.x, e.x), min(s.y, e.y)
    w, h = abs(e.x - s.x), abs(e.y - s.y)
    if shape == "rect":
        cr.rectangle(x0, y0, w, h)
    else:
        cr.save()
        cr.translate(x0 + w / 2, y0 + h / 2)
        cr.scale(max(w, 0.01) / 2, max(h, 0.01) / 2)
        cr.new_sub_path()  # never connect the arc to an earlier point
        cr.arc(0, 0, 1, 0, 2 * math.pi)
        cr.close_path()
        cr.restore()
    if fill is not None:
        _rgba(cr, fill, alpha * fill_opacity)
        cr.fill_preserve()
    _rgba(cr, color, alpha)
    cr.stroke()


def text_layout(cr: cairo.Context, text: str, size: float, family: str,
                width: float) -> Pango.Layout:
    layout = PangoCairo.create_layout(cr)
    PangoCairo.context_set_resolution(layout.get_context(), 72)  # 1 unit = 1 point
    desc = Pango.FontDescription.from_string(f"{_family(family)} {size:g}")
    layout.set_font_description(desc)
    layout.set_width(max(1, int((width - 2 * TEXT_PAD) * Pango.SCALE)))
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_text(text or "", -1)
    return layout


def measure_text_height(text: str, size: float, family: str, width: float) -> float:
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    cr = cairo.Context(surf)
    layout = text_layout(cr, text or " ", size, family, width)
    _, logical = layout.get_extents()
    return logical.height / Pango.SCALE + 2 * TEXT_PAD


def _family(f: str) -> str:
    from ..fonts import canonical
    return canonical(f)


def _upright_rect(spec: PageSpec, r: Rect) -> tuple[float, float, float, float]:
    """``r`` (page space) as an axis-aligned rect in *display* space."""
    a = spec.to_display(Point(r.x0, r.y0))
    b = spec.to_display(Point(r.x1, r.y1))
    return min(a.x, b.x), min(a.y, b.y), abs(b.x - a.x), abs(b.y - a.y)


def _upright(cr: cairo.Context, spec: PageSpec, _r: Rect) -> None:
    """Undo the page rotation so text and images read upright (matches the
    PDF export, which rotates FreeText/images with the page)."""
    if spec.rotation == 0:
        return
    # current matrix = page→canvas; switch to display→canvas
    inv = page_matrix(spec, 0, 0, 1)
    inv.invert()
    cr.transform(inv)


def _round_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w / 2, h / 2))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def draw_all(cr: cairo.Context, annots: Iterable[Annotation], spec: PageSpec,
             images: ImageLoader | None = None) -> None:
    for a in annots:
        draw(cr, a, spec, images)
