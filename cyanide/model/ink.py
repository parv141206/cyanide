"""Stroke processing for freehand input. Pure Python.

Mouse and touchpad input is jittery, so strokes go through three stages:

1. ``Stabilizer`` — a light "lazy brush": the pen trails the pointer and
   ignores tiny wobbles. Applied live, so what you see while drawing is
   already smooth.
2. ``simplify`` — Ramer–Douglas–Peucker removes redundant points on commit
   (smaller files, same shape).
3. ``smooth_path`` — Catmull-Rom → cubic Bézier segments for rendering, so
   corners between samples are curves, not kinks.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

from .geometry import Point, distance_to_segment


def arrow_head(stroke: Sequence[Point], width: float) -> tuple[Point, Point, Point] | None:
    """Open arrowhead (left wing, tip, right wing) at the end of a freehand
    stroke. The direction comes from a point about one head-length back
    along the stroke, so end-of-stroke wobble doesn't swing the head."""
    if len(stroke) < 2:
        return None
    tip = stroke[-1]
    head = max(8.0, width * 4.0)
    back = stroke[0]
    walked = 0.0
    for a, b in zip(reversed(stroke[:-1]), reversed(stroke[1:])):
        walked += math.hypot(b.x - a.x, b.y - a.y)
        if walked >= head * 0.8:
            back = a
            break
    dx, dy = tip.x - back.x, tip.y - back.y
    if math.hypot(dx, dy) < 1e-6:
        return None
    ang = math.atan2(dy, dx)
    spread = math.radians(28)
    wings = [Point(tip.x - head * math.cos(ang + s), tip.y - head * math.sin(ang + s))
             for s in (spread, -spread)]
    return wings[0], tip, wings[1]


class Stabilizer:
    """Exponential smoothing with a small dead zone.

    ``strength`` in [0, 1): 0 = raw input, ~0.5 = gentle, 0.8 = very smooth.
    The dead zone is in page points (independent of zoom).
    """

    def __init__(self, strength: float = 0.5, dead_zone: float = 0.35) -> None:
        self.strength = max(0.0, min(0.95, strength))
        self.dead_zone = dead_zone
        self.points: list[Point] = []
        self._pos: Point | None = None

    def add(self, p: Point) -> Point | None:
        if self._pos is None:
            self._pos = p
            self.points.append(p)
            return p
        dx, dy = p.x - self._pos.x, p.y - self._pos.y
        if math.hypot(dx, dy) < self.dead_zone:
            return None
        k = 1.0 - self.strength
        self._pos = Point(self._pos.x + dx * k, self._pos.y + dy * k)
        self.points.append(self._pos)
        return self._pos

    def finish(self, last: Point | None) -> list[Point]:
        """Pull the trailing pen onto the final pointer position."""
        if last is not None and self._pos is not None:
            if math.hypot(last.x - self._pos.x, last.y - self._pos.y) > 0.01:
                self.points.append(last)
        return self.points


def simplify(points: Sequence[Point], tolerance: float = 0.25) -> list[Point]:
    """Ramer–Douglas–Peucker, iterative (no recursion limit on long strokes)."""
    n = len(points)
    if n < 3:
        return list(points)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        a, b = points[i], points[j]
        best, idx = -1.0, -1
        for k in range(i + 1, j):
            d = distance_to_segment(points[k], a, b)
            if d > best:
                best, idx = d, k
        if best > tolerance:
            keep[idx] = True
            stack.append((i, idx))
            stack.append((idx, j))
    return [p for p, k in zip(points, keep) if k]


def smooth_path(points: Sequence[Point]) -> list[tuple[Point, Point, Point]]:
    """Catmull-Rom spline through ``points`` as cubic Bézier segments
    ``(c1, c2, end)``; the path starts at ``points[0]``."""
    n = len(points)
    if n < 2:
        return []
    if n == 2:
        a, b = points
        return [(a, b, b)]
    out = []
    for i in range(n - 1):
        p0 = points[i - 1] if i > 0 else points[i]
        p1, p2 = points[i], points[i + 1]
        p3 = points[i + 2] if i + 2 < n else p2
        c1 = Point(p1.x + (p2.x - p0.x) / 6, p1.y + (p2.y - p0.y) / 6)
        c2 = Point(p2.x - (p3.x - p1.x) / 6, p2.y - (p3.y - p1.y) / 6)
        out.append((c1, c2, p2))
    return out


def polyline_distance(p: Point, pts: Iterable[Point]) -> float:
    best = float("inf")
    prev = None
    for q in pts:
        if prev is None:
            best = math.hypot(p.x - q.x, p.y - q.y)
        else:
            best = min(best, distance_to_segment(p, prev, q))
        prev = q
    return best
