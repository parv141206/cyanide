"""Continuous-scroll page layout and coordinate transforms. Pure Python (no
GTK) so it can be unit-tested.

Spaces:
* **page space** — PDF points on the *unrotated* page (the model's space);
* **display space** — points on the page as shown (after /Rotate);
* **canvas space** — logical pixels in the scrollable canvas.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from ..model.geometry import Point, Rect

PX_PER_PT = 96 / 72  # zoom 1.0 ("100 %") shows a page at physical size on a 96 dpi screen
MIN_ZOOM = 0.25
MAX_ZOOM = 5.0
GAP = 24.0
PAD = 32.0


@dataclass(frozen=True)
class PageSpec:
    width: float   # unrotated, points
    height: float
    rotation: int = 0  # 0/90/180/270 clockwise

    @property
    def display_size(self) -> tuple[float, float]:
        if self.rotation in (90, 270):
            return self.height, self.width
        return self.width, self.height

    def to_display(self, p: Point) -> Point:
        w, h, r = self.width, self.height, self.rotation
        if r == 90:
            return Point(h - p.y, p.x)
        if r == 180:
            return Point(w - p.x, h - p.y)
        if r == 270:
            return Point(p.y, w - p.x)
        return p

    def from_display(self, p: Point) -> Point:
        w, h, r = self.width, self.height, self.rotation
        if r == 90:
            return Point(p.y, h - p.x)
        if r == 180:
            return Point(w - p.x, h - p.y)
        if r == 270:
            return Point(w - p.y, p.x)
        return p


def clamp_zoom(z: float) -> float:
    return max(MIN_ZOOM, min(MAX_ZOOM, z))


class Layout:
    """Vertical stack of pages, centred horizontally."""

    def __init__(self, specs: list[PageSpec], zoom: float, viewport_width: float,
                 gap: float = GAP, pad: float = PAD) -> None:
        self.specs = specs
        self.zoom = zoom
        self.scale = zoom * PX_PER_PT  # canvas px per point
        self.gap = gap
        self.pad = pad
        widest = max((s.display_size[0] for s in specs), default=0.0) * self.scale
        self.content_width = max(viewport_width, widest + 2 * pad)
        self.rects: list[Rect] = []
        y = pad
        for s in specs:
            dw, dh = s.display_size
            w, h = dw * self.scale, dh * self.scale
            x = (self.content_width - w) / 2
            self.rects.append(Rect(x, y, x + w, y + h))
            y += h + gap
        self.content_height = (y - gap + pad) if specs else 2 * pad
        self._tops = [r.y0 for r in self.rects]

    @staticmethod
    def fit_width_zoom(specs: list[PageSpec], viewport_width: float, pad: float = PAD) -> float:
        widest = max((s.display_size[0] for s in specs), default=0.0)
        if widest <= 0:
            return 1.0
        return clamp_zoom((viewport_width - 2 * pad) / (widest * PX_PER_PT))

    def visible(self, y0: float, y1: float) -> range:
        """Indices of pages intersecting the vertical span [y0, y1]."""
        if not self.rects:
            return range(0)
        start = max(0, bisect_right(self._tops, y0) - 1)
        while start < len(self.rects) and self.rects[start].y1 < y0:
            start += 1
        end = start
        while end < len(self.rects) and self.rects[end].y0 <= y1:
            end += 1
        return range(start, end)

    def page_at(self, x: float, y: float, slack: float = 0.0) -> int | None:
        for i in self.visible(y - slack, y + slack):
            if self.rects[i].inflated(slack).contains(Point(x, y)):
                return i
        return None

    def nearest_page(self, y: float) -> int:
        """Page whose vertical extent is closest to ``y`` (for drags off-page)."""
        if not self.rects:
            return 0
        best, dist = 0, float("inf")
        for i in self.visible(y - 2000, y + 2000) or range(len(self.rects)):
            r = self.rects[i]
            d = 0 if r.y0 <= y <= r.y1 else min(abs(y - r.y0), abs(y - r.y1))
            if d < dist:
                best, dist = i, d
        return best

    def to_page(self, index: int, x: float, y: float) -> Point:
        r = self.rects[index]
        disp = Point((x - r.x0) / self.scale, (y - r.y0) / self.scale)
        return self.specs[index].from_display(disp)

    def from_page(self, index: int, p: Point) -> Point:
        r = self.rects[index]
        d = self.specs[index].to_display(p)
        return Point(r.x0 + d.x * self.scale, r.y0 + d.y * self.scale)

    def rect_from_page(self, index: int, rect: Rect) -> Rect:
        a = self.from_page(index, Point(rect.x0, rect.y0))
        b = self.from_page(index, Point(rect.x1, rect.y1))
        return Rect.from_points(a, b)

    def current_page(self, y0: float, y1: float) -> int:
        """The page covering most of the viewport."""
        best, area = 0, -1.0
        for i in self.visible(y0, y1):
            r = self.rects[i]
            cover = min(r.y1, y1) - max(r.y0, y0)
            if cover > area:
                best, area = i, cover
        return best


def scroll_speed(zoom: float, user: float = 1.0) -> float:
    """Scroll multiplier. A brisk base (2x GTK's default), more when zoomed in
    (pages are bigger, so each pixel covers less text) and much more when
    zoomed out (sweep through small pages). ``user`` is the preference."""
    base = 2.0
    if zoom >= 1.0:
        k = base * zoom ** 0.5
    elif zoom >= 0.9:
        k = base
    else:
        k = base * (0.9 / zoom) ** 1.15
    return k * user
