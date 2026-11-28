"""Import a PDF's own annotations into the model so they become editable.

Supported: Highlight, Underline, StrikeOut, Ink, Line (incl. arrows), Square,
Circle, FreeText. Anything else (links, form fields, stamps, sticky notes…)
stays part of the page and keeps rendering as before.

Once a document's annotations are imported (``Document.pdf_annots_imported``)
the originals of these types are hidden when rendering and removed when
exporting — the model is the single source of truth, so nothing doubles up.
The original PDF itself is never modified.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pymupdf

from ..model.annotations import (Annotation, InkAnnot, MarkupAnnot, ShapeAnnot, TextAnnot,
                                 new_id, now, rgb_to_hex)
from ..model.geometry import Point, Rect

log = logging.getLogger(__name__)

IMPORTED_TYPES = {"Highlight", "Underline", "StrikeOut", "Ink", "Line", "Square", "Circle",
                  "FreeText"}
_ARROWS = {pymupdf.PDF_ANNOT_LE_OPEN_ARROW, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW,
           pymupdf.PDF_ANNOT_LE_R_OPEN_ARROW, pymupdf.PDF_ANNOT_LE_R_CLOSED_ARROW}
_DA_SIZE = re.compile(r"/[\w.+-]+\s+([\d.]+)\s+Tf")
_DA_RGB = re.compile(r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+rg")
_DA_GRAY = re.compile(r"([\d.]+)\s+g(?:\s|$)")


def _color(rgb, default: str = "#000000") -> str:
    try:
        if rgb and len(rgb) == 3:
            return rgb_to_hex(*rgb)
        if rgb and len(rgb) == 1:
            return rgb_to_hex(rgb[0], rgb[0], rgb[0])
        if rgb and len(rgb) == 4:  # CMYK → RGB (rough)
            c, m, y, k = rgb
            return rgb_to_hex((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    except (TypeError, ValueError):
        pass
    return default


def _opacity(a: pymupdf.Annot) -> float:
    o = a.opacity
    return 1.0 if o is None or o < 0 else max(0.0, min(1.0, float(o)))


def _quads_to_rects(vertices) -> tuple[Rect, ...]:
    pts = [Point(float(x), float(y)) for x, y in vertices or []]
    rects = []
    for k in range(0, len(pts) - 3, 4):
        r = Rect.bounding(pts[k:k + 4])
        if r.width > 0 and r.height > 0:
            rects.append(r)
    return tuple(rects)


def convert(pdf: pymupdf.Document, a: pymupdf.Annot, page_id: str) -> Annotation | None:
    kind = a.type[1]
    colors = a.colors or {}
    stroke = _color(colors.get("stroke"))
    width = float((a.border or {}).get("width") or 1.0)
    width = width if width > 0 else 1.0
    common = dict(id=new_id(), page_id=page_id, opacity=_opacity(a), created=now(),
                  modified=now(), source_xref=a.xref)
    info = a.info or {}
    if kind in ("Highlight", "Underline", "StrikeOut"):
        rects = _quads_to_rects(a.vertices) or ((Rect(*a.rect),) if not a.rect.is_empty else ())
        if not rects:
            return None
        style = {"Highlight": "highlight", "Underline": "underline", "StrikeOut": "strikeout"}[kind]
        default = "#ffff00" if style == "highlight" else "#ff0000"
        opacity = common.pop("opacity")
        if style == "highlight" and opacity >= 0.99:
            opacity = 0.5  # viewers draw highlights multiplied; we do too
        return MarkupAnnot(style=style, rects=rects, color=_color(colors.get("stroke"), default),
                           opacity=opacity, text=info.get("content", "") or "", **common)
    if kind == "Ink":
        strokes = tuple(tuple(Point(float(x), float(y)) for x, y in s)
                        for s in (a.vertices or []) if s)
        if not strokes:
            return None
        return InkAnnot(strokes=strokes, width=width, color=stroke, **common)
    if kind == "Line":
        v = a.vertices or []
        if len(v) < 2:
            return None
        p1, p2 = Point(*map(float, v[0])), Point(*map(float, v[1]))
        ends = a.line_ends or (0, 0)
        shape = "line"
        if ends[1] in _ARROWS:
            shape = "arrow"
        elif ends[0] in _ARROWS:
            shape, p1, p2 = "arrow", p2, p1
        return ShapeAnnot(shape=shape, start=p1, end=p2, width=width, color=stroke, **common)
    if kind in ("Square", "Circle"):
        r = Rect(*a.rect).inflated(-width / 2)
        if r.width <= 0 or r.height <= 0:
            return None
        fill = colors.get("fill")
        return ShapeAnnot(shape="rect" if kind == "Square" else "ellipse",
                          start=Point(r.x0, r.y0), end=Point(r.x1, r.y1), width=width,
                          color=stroke, fill=_color(fill) if fill else None, fill_opacity=1.0,
                          **common)
    if kind == "FreeText":
        text = (info.get("content") or "").replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            return None
        _, da = pdf.xref_get_key(a.xref, "DA")
        size_m = _DA_SIZE.search(da or "")
        size = float(size_m.group(1)) if size_m and float(size_m.group(1)) > 0 else 12.0
        color = "#000000"
        if m := _DA_RGB.search(da or ""):
            color = rgb_to_hex(*(float(x) for x in m.groups()))
        elif m := _DA_GRAY.search(da or ""):
            g = float(m.group(1))
            color = rgb_to_hex(g, g, g)
        return TextAnnot(rect=Rect(*a.rect), text=text, font_size=size, color=color,
                         font_family="Sans", **common)
    return None


def import_annotations(pdf_path: Path | str, page_ids: dict[int, str]) -> list[Annotation]:
    """Model annotations for every supported annotation on the given source
    pages (``{source_index: page_id}``). Unreadable ones are skipped, never fatal."""
    out: list[Annotation] = []
    with pymupdf.open(str(pdf_path)) as pdf:
        for src, page_id in page_ids.items():
            if not 0 <= src < pdf.page_count:
                continue
            for a in pdf[src].annots() or []:
                if a.type[1] not in IMPORTED_TYPES:
                    continue
                if ((a.info or {}).get("id") or "").startswith("cyanide:"):
                    continue  # our own (shouldn't be in a base, but never double)
                try:
                    conv = convert(pdf, a, page_id)
                except Exception as e:  # noqa: BLE001 — skip one odd annotation, keep the rest
                    log.warning("skipping %s annotation on page %d: %s", a.type[1], src + 1, e)
                    continue
                if conv is not None:
                    out.append(conv)
    return out
