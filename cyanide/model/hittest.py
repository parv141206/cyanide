"""Which annotation is under a point / inside a rubber band. Pure Python."""

from __future__ import annotations

import math
from typing import Iterable

from .annotations import (Annotation, ImageAnnot, InkAnnot, MarkupAnnot, ShapeAnnot,
                          TextAnnot)
from .geometry import Point, Rect, distance_to_segment
from .ink import polyline_distance


def hit(a: Annotation, p: Point, tol: float) -> bool:
    """``tol`` is the pick radius in page points (≈ a few screen pixels)."""
    if not a.bbox().inflated(tol).contains(p):
        return False
    if isinstance(a, MarkupAnnot):
        return any(r.inflated(tol / 2).contains(p) for r in a.rects)
    if isinstance(a, InkAnnot):
        reach = a.width / 2 + tol
        return any(polyline_distance(p, s) <= reach for s in a.drawn_strokes())
    if isinstance(a, ShapeAnnot):
        reach = a.width / 2 + tol
        if a.shape in ("line", "arrow"):
            return distance_to_segment(p, a.start, a.end) <= reach
        r = Rect.from_points(a.start, a.end)
        if a.shape == "rect":
            if a.fill is not None and r.contains(p):
                return True
            edges = [(Point(r.x0, r.y0), Point(r.x1, r.y0)), (Point(r.x1, r.y0), Point(r.x1, r.y1)),
                     (Point(r.x1, r.y1), Point(r.x0, r.y1)), (Point(r.x0, r.y1), Point(r.x0, r.y0))]
            return any(distance_to_segment(p, u, v) <= reach for u, v in edges)
        # ellipse: compare normalised radius
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        rx, ry = max(r.width / 2, 1e-6), max(r.height / 2, 1e-6)
        d = math.hypot((p.x - cx) / rx, (p.y - cy) / ry)
        if a.fill is not None and d <= 1:
            return True
        return abs(d - 1) * min(rx, ry) <= reach
    if isinstance(a, (TextAnnot, ImageAnnot)):
        return a.rect.inflated(tol).contains(p)
    return a.bbox().contains(p)


def topmost(annots: Iterable[Annotation], p: Point, tol: float) -> Annotation | None:
    """Last-drawn (top) annotation under ``p``."""
    found = None
    for a in annots:
        if hit(a, p, tol):
            found = a
    return found


def in_band(annots: Iterable[Annotation], band: Rect) -> list[Annotation]:
    """Annotations touched by a rubber-band rectangle (like Preview: touching selects)."""
    band = band.normalized()
    out = []
    for a in annots:
        bb = a.bbox()
        if not band.intersects(bb):
            continue
        if isinstance(a, InkAnnot):
            if any(band.contains(q) for s in a.strokes for q in s):
                out.append(a)
        elif isinstance(a, MarkupAnnot):
            if any(band.intersects(r) for r in a.rects):
                out.append(a)
        else:
            out.append(a)
    return out
