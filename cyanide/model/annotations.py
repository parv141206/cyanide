"""Annotation value types.

Annotations are immutable; edits produce new instances via ``dataclasses.replace``
(or the helpers below). That makes undo/redo and journaling trivial: a change is
just (old value, new value).
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import ClassVar, Literal

from .geometry import Point, Rect

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

MarkupKind = Literal["highlight", "underline", "strikeout"]
ShapeKind = Literal["line", "arrow", "rect", "ellipse"]
MARKUP_KINDS = ("highlight", "underline", "strikeout")
SHAPE_KINDS = ("line", "arrow", "rect", "ellipse")


def new_id() -> str:
    return uuid.uuid4().hex


def now() -> float:
    return round(time.time(), 3)


def check_color(c: str) -> str:
    if not isinstance(c, str) or not HEX_RE.match(c):
        raise ValueError(f"invalid colour {c!r}, expected #RRGGBB")
    return c.lower()


def hex_to_rgb(c: str) -> tuple[float, float, float]:
    c = check_color(c)
    return (int(c[1:3], 16) / 255, int(c[3:5], 16) / 255, int(c[5:7], 16) / 255)


def rgb_to_hex(r: float, g: float, b: float) -> str:
    def ch(v: float) -> int:
        return max(0, min(255, round(v * 255)))
    return f"#{ch(r):02x}{ch(g):02x}{ch(b):02x}"


@dataclass(frozen=True, slots=True, kw_only=True)
class Annotation:
    kind: ClassVar[str] = "annotation"
    movable: ClassVar[bool] = True
    resizable: ClassVar[bool] = True

    id: str = field(default_factory=new_id)
    page_id: str
    color: str = "#000000"
    opacity: float = 1.0
    created: float = field(default_factory=now)
    modified: float = field(default_factory=now)
    # Set when this annotation was imported from the original PDF, so export
    # can remove the original copy instead of duplicating it.
    source_xref: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "color", check_color(self.color))
        if not (0.0 <= self.opacity <= 1.0):
            raise ValueError(f"opacity out of range: {self.opacity}")

    # --- geometry -----------------------------------------------------
    def bbox(self) -> Rect:
        raise NotImplementedError

    def moved(self, dx: float, dy: float) -> "Annotation":
        return self

    def resized(self, new_bbox: Rect) -> "Annotation":
        return self

    def recolored(self, color: str) -> "Annotation":
        return replace(self, color=color, modified=now())

    def on_page(self, page_id: str) -> "Annotation":
        return replace(self, page_id=page_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class MarkupAnnot(Annotation):
    """Highlight / underline / strikeout snapped to text (one rect per line)."""
    kind: ClassVar[str] = "markup"
    movable: ClassVar[bool] = False
    resizable: ClassVar[bool] = False

    style: MarkupKind = "highlight"
    rects: tuple[Rect, ...] = ()
    text: str = ""

    def __post_init__(self) -> None:
        Annotation.__post_init__(self)
        if self.style not in MARKUP_KINDS:
            raise ValueError(f"bad markup style {self.style!r}")
        if not self.rects:
            raise ValueError("markup needs at least one rect")

    def bbox(self) -> Rect:
        return Rect.union_all(self.rects)


@dataclass(frozen=True, slots=True, kw_only=True)
class InkAnnot(Annotation):
    """Freehand strokes. ``highlighter`` strokes render semi-transparent and
    underneath text-ish content (Xournal++ highlighter)."""
    kind: ClassVar[str] = "ink"

    strokes: tuple[tuple[Point, ...], ...] = ()
    width: float = 2.0
    highlighter: bool = False
    arrow: bool = False       # arrowhead at the end of the last stroke

    def __post_init__(self) -> None:
        Annotation.__post_init__(self)
        if not self.strokes or any(len(s) == 0 for s in self.strokes):
            raise ValueError("ink needs at least one non-empty stroke")
        if self.width <= 0:
            raise ValueError("ink width must be positive")

    def bbox(self) -> Rect:
        return Rect.bounding(p for s in self.drawn_strokes() for p in s).inflated(self.width / 2)

    def drawn_strokes(self) -> tuple[tuple[Point, ...], ...]:
        """The strokes as drawn — including the arrowhead, if any."""
        if not self.arrow:
            return self.strokes
        from .ink import arrow_head
        head = arrow_head(self.strokes[-1], self.width)
        return self.strokes + ((head,) if head else ())

    def moved(self, dx: float, dy: float) -> "InkAnnot":
        return replace(self, strokes=tuple(tuple(p.moved(dx, dy) for p in s) for s in self.strokes),
                       modified=now())

    def resized(self, new_bbox: Rect) -> "InkAnnot":
        old = Rect.bounding(p for s in self.strokes for p in s)
        inner = new_bbox.inflated(-self.width / 2)
        if inner.width <= 0 or inner.height <= 0:
            return self
        if old.width == 0 or old.height == 0:
            # degenerate (dot / straight line): only translate
            return self.moved(inner.x0 - old.x0, inner.y0 - old.y0)
        return replace(self, strokes=tuple(tuple(old.map_point(p, inner) for p in s)
                                           for s in self.strokes), modified=now())


@dataclass(frozen=True, slots=True, kw_only=True)
class ShapeAnnot(Annotation):
    kind: ClassVar[str] = "shape"

    shape: ShapeKind = "rect"
    start: Point = Point(0, 0)
    end: Point = Point(0, 0)
    width: float = 2.0
    fill: str | None = None
    fill_opacity: float = 0.25

    def __post_init__(self) -> None:
        Annotation.__post_init__(self)
        if self.shape not in SHAPE_KINDS:
            raise ValueError(f"bad shape {self.shape!r}")
        if self.fill is not None:
            object.__setattr__(self, "fill", check_color(self.fill))
        if self.width <= 0:
            raise ValueError("shape width must be positive")
        if not (0.0 <= self.fill_opacity <= 1.0):
            raise ValueError("fill_opacity out of range")

    def bbox(self) -> Rect:
        pad = self.width / 2 + (self.width * 2 if self.shape == "arrow" else 0)
        return Rect.from_points(self.start, self.end).inflated(pad)

    def moved(self, dx: float, dy: float) -> "ShapeAnnot":
        return replace(self, start=self.start.moved(dx, dy), end=self.end.moved(dx, dy),
                       modified=now())

    def resized(self, new_bbox: Rect) -> "ShapeAnnot":
        old = self.bbox()
        if old.width == 0 or old.height == 0:
            return self
        return replace(self, start=old.map_point(self.start, new_bbox),
                       end=old.map_point(self.end, new_bbox), modified=now())


@dataclass(frozen=True, slots=True, kw_only=True)
class TextAnnot(Annotation):
    kind: ClassVar[str] = "text"

    rect: Rect = Rect(0, 0, 100, 20)
    text: str = ""
    font_size: float = 12.0
    font_family: str = "sans-serif"

    def __post_init__(self) -> None:
        Annotation.__post_init__(self)
        if self.font_size <= 0:
            raise ValueError("font size must be positive")
        object.__setattr__(self, "rect", self.rect.normalized())

    def bbox(self) -> Rect:
        return self.rect

    def moved(self, dx: float, dy: float) -> "TextAnnot":
        return replace(self, rect=self.rect.moved(dx, dy), modified=now())

    def resized(self, new_bbox: Rect) -> "TextAnnot":
        return replace(self, rect=new_bbox.normalized(), modified=now())


@dataclass(frozen=True, slots=True, kw_only=True)
class ImageAnnot(Annotation):
    """A pasted / inserted image. ``image_ref`` is ``<sha256>.<ext>`` inside the
    project's images folder."""
    kind: ClassVar[str] = "image"

    rect: Rect = Rect(0, 0, 100, 100)
    image_ref: str = ""

    def __post_init__(self) -> None:
        Annotation.__post_init__(self)
        if not re.fullmatch(r"[0-9a-f]{64}\.(png|jpg)", self.image_ref):
            raise ValueError(f"bad image_ref {self.image_ref!r}")
        object.__setattr__(self, "rect", self.rect.normalized())

    def bbox(self) -> Rect:
        return self.rect

    def moved(self, dx: float, dy: float) -> "ImageAnnot":
        return replace(self, rect=self.rect.moved(dx, dy), modified=now())

    def resized(self, new_bbox: Rect) -> "ImageAnnot":
        return replace(self, rect=new_bbox.normalized(), modified=now())


ANNOTATION_TYPES: dict[str, type[Annotation]] = {
    cls.kind: cls for cls in (MarkupAnnot, InkAnnot, ShapeAnnot, TextAnnot, ImageAnnot)
}
