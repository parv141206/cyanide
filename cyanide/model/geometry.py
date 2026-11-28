"""Tiny immutable geometry helpers. All coordinates are PDF points in the
page's *unrotated* space with the origin at the top-left (PyMuPDF convention).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True, slots=True)
class Point:
    x: float
    y: float

    def moved(self, dx: float, dy: float) -> "Point":
        return Point(self.x + dx, self.y + dy)

    def to_list(self) -> list[float]:
        return [self.x, self.y]

    @staticmethod
    def from_list(v: Sequence[float]) -> "Point":
        if len(v) != 2:
            raise ValueError(f"point needs 2 numbers, got {v!r}")
        return Point(_num(v[0]), _num(v[1]))


@dataclass(frozen=True, slots=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    @staticmethod
    def from_points(a: Point, b: Point) -> "Rect":
        return Rect(min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y))

    @staticmethod
    def bounding(points: Iterable[Point]) -> "Rect":
        xs: list[float] = []
        ys: list[float] = []
        for p in points:
            xs.append(p.x)
            ys.append(p.y)
        if not xs:
            return Rect(0, 0, 0, 0)
        return Rect(min(xs), min(ys), max(xs), max(ys))

    @staticmethod
    def union_all(rects: Iterable["Rect"]) -> "Rect":
        rects = list(rects)
        if not rects:
            return Rect(0, 0, 0, 0)
        return Rect(
            min(r.x0 for r in rects),
            min(r.y0 for r in rects),
            max(r.x1 for r in rects),
            max(r.y1 for r in rects),
        )

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    def normalized(self) -> "Rect":
        return Rect(min(self.x0, self.x1), min(self.y0, self.y1),
                    max(self.x0, self.x1), max(self.y0, self.y1))

    def moved(self, dx: float, dy: float) -> "Rect":
        return Rect(self.x0 + dx, self.y0 + dy, self.x1 + dx, self.y1 + dy)

    def inflated(self, d: float) -> "Rect":
        return Rect(self.x0 - d, self.y0 - d, self.x1 + d, self.y1 + d)

    def contains(self, p: Point) -> bool:
        return self.x0 <= p.x <= self.x1 and self.y0 <= p.y <= self.y1

    def contains_rect(self, r: "Rect") -> bool:
        return self.x0 <= r.x0 and self.y0 <= r.y0 and r.x1 <= self.x1 and r.y1 <= self.y1

    def intersects(self, r: "Rect") -> bool:
        return not (r.x1 < self.x0 or r.x0 > self.x1 or r.y1 < self.y0 or r.y0 > self.y1)

    def map_point(self, p: Point, target: "Rect") -> Point:
        """Map a point from this rect's frame into ``target``'s frame."""
        sx = target.width / self.width if self.width else 1.0
        sy = target.height / self.height if self.height else 1.0
        return Point(target.x0 + (p.x - self.x0) * sx, target.y0 + (p.y - self.y0) * sy)

    def map_rect(self, r: "Rect", target: "Rect") -> "Rect":
        a = self.map_point(Point(r.x0, r.y0), target)
        b = self.map_point(Point(r.x1, r.y1), target)
        return Rect.from_points(a, b)

    def to_list(self) -> list[float]:
        return [self.x0, self.y0, self.x1, self.y1]

    @staticmethod
    def from_list(v: Sequence[float]) -> "Rect":
        if len(v) != 4:
            raise ValueError(f"rect needs 4 numbers, got {v!r}")
        return Rect(_num(v[0]), _num(v[1]), _num(v[2]), _num(v[3]))


def _num(v: object) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"expected a number, got {v!r}")
    f = float(v)
    if not math.isfinite(f):
        raise ValueError(f"non-finite number {v!r}")
    return f


def distance_to_segment(p: Point, a: Point, b: Point) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    if dx == 0 and dy == 0:
        return math.hypot(p.x - a.x, p.y - a.y)
    t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy))
