"""GPU-side drawing helpers (GSK paths and primitives) for things that change
every frame — live stroke previews, selection outlines, search matches.

Unlike cairo nodes these need no CPU raster surface, so a preview costs the
same at 400 % zoom as at 50 %.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

import gi

gi.require_version("Gsk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Graphene, Gsk  # noqa: E402

from ..model.annotations import hex_to_rgb  # noqa: E402
from ..model.ink import smooth_path  # noqa: E402

KAPPA = 0.5522847498


def rgba(color: str, alpha: float = 1.0) -> Gdk.RGBA:
    r, g, b = hex_to_rgb(color)
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = r, g, b, alpha
    return c


def with_alpha(c: Gdk.RGBA, a: float) -> Gdk.RGBA:
    out = c.copy()
    out.alpha = a
    return out


def pt(x: float, y: float) -> Graphene.Point:
    return Graphene.Point().init(x, y)


def rect(x: float, y: float, w: float, h: float) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, w, h)


def rounded(x: float, y: float, w: float, h: float, r: float) -> Gsk.RoundedRect:
    rr = Gsk.RoundedRect()
    rr.init_from_rect(rect(x, y, w, h), r)
    return rr


def smooth_polyline(points: Sequence[tuple[float, float]]) -> Gsk.Path:
    """Catmull-Rom smoothed path through canvas points."""
    from ..model.geometry import Point
    b = Gsk.PathBuilder.new()
    if not points:
        return b.to_path()
    b.move_to(*points[0])
    if len(points) == 1:
        b.line_to(points[0][0] + 0.01, points[0][1])
        return b.to_path()
    for c1, c2, end in smooth_path([Point(x, y) for x, y in points]):
        b.cubic_to(c1.x, c1.y, c2.x, c2.y, end.x, end.y)
    return b.to_path()


def stroke(snapshot, path: Gsk.Path, width: float, color: Gdk.RGBA, round_caps: bool = True,
           ) -> None:
    s = Gsk.Stroke.new(max(0.1, width))
    if round_caps:
        s.set_line_cap(Gsk.LineCap.ROUND)
        s.set_line_join(Gsk.LineJoin.ROUND)
    snapshot.append_stroke(path, s, color)


def fill(snapshot, path: Gsk.Path, color: Gdk.RGBA) -> None:
    snapshot.append_fill(path, Gsk.FillRule.WINDING, color)


def ellipse_path(cx: float, cy: float, rx: float, ry: float) -> Gsk.Path:
    b = Gsk.PathBuilder.new()
    kx, ky = rx * KAPPA, ry * KAPPA
    b.move_to(cx + rx, cy)
    b.cubic_to(cx + rx, cy + ky, cx + kx, cy + ry, cx, cy + ry)
    b.cubic_to(cx - kx, cy + ry, cx - rx, cy + ky, cx - rx, cy)
    b.cubic_to(cx - rx, cy - ky, cx - kx, cy - ry, cx, cy - ry)
    b.cubic_to(cx + kx, cy - ry, cx + rx, cy - ky, cx + rx, cy)
    b.close()
    return b.to_path()


def poly_path(points: Iterable[tuple[float, float]], close: bool = False) -> Gsk.Path:
    b = Gsk.PathBuilder.new()
    first = True
    for x, y in points:
        if first:
            b.move_to(x, y)
            first = False
        else:
            b.line_to(x, y)
    if close:
        b.close()
    return b.to_path()


def shape(snapshot, kind: str, s: tuple[float, float], e: tuple[float, float], width: float,
          color: Gdk.RGBA, fill_color: Gdk.RGBA | None = None) -> None:
    """Line / arrow / rect / ellipse in canvas coordinates (live preview)."""
    if kind in ("line", "arrow"):
        ex, ey = e
        if kind == "arrow":
            ang = math.atan2(e[1] - s[1], e[0] - s[0])
            head = max(9.0, width * 4.5)
            spread = math.radians(24)
            back = head * math.cos(spread) * 0.85
            ex, ey = e[0] - back * math.cos(ang), e[1] - back * math.sin(ang)
            tip = [e, (e[0] - head * math.cos(ang + spread), e[1] - head * math.sin(ang + spread)),
                   (e[0] - head * math.cos(ang - spread), e[1] - head * math.sin(ang - spread))]
            fill(snapshot, poly_path(tip, close=True), color)
        stroke(snapshot, poly_path([s, (ex, ey)]), width, color)
        return
    x0, y0 = min(s[0], e[0]), min(s[1], e[1])
    w, h = abs(e[0] - s[0]), abs(e[1] - s[1])
    if kind == "rect":
        path = poly_path([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)], close=True)
    else:
        path = ellipse_path(x0 + w / 2, y0 + h / 2, max(w / 2, 0.01), max(h / 2, 0.01))
    if fill_color is not None:
        fill(snapshot, path, fill_color)
    stroke(snapshot, path, width, color)


def outline_box(snapshot, x: float, y: float, w: float, h: float, radius: float,
                color: Gdk.RGBA, width: float = 1.5, fill_color: Gdk.RGBA | None = None) -> None:
    rr = rounded(x, y, w, h, radius)
    if fill_color is not None:
        snapshot.push_rounded_clip(rr)
        snapshot.append_color(fill_color, rect(x, y, w, h))
        snapshot.pop()
    snapshot.append_border(rr, [width] * 4, [color] * 4)


def handle(snapshot, x: float, y: float, r: float, ring: Gdk.RGBA) -> None:
    path = ellipse_path(x, y, r, r)
    white = Gdk.RGBA()
    white.red = white.green = white.blue = white.alpha = 1.0
    fill(snapshot, path, white)
    stroke(snapshot, path, 1.5, ring, round_caps=False)
