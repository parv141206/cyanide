"""JSON (de)serialisation of the model, with strict validation and migrations.

Everything that comes off disk goes through here, and anything malformed
raises :class:`SchemaError` — never a half-built document.
"""

from __future__ import annotations

from typing import Any, Callable

from .annotations import (ANNOTATION_TYPES, Annotation, ImageAnnot, InkAnnot, MarkupAnnot,
                          ShapeAnnot, TextAnnot)
from .document import Document, Page
from .geometry import Point, Rect

SCHEMA_VERSION = 2


class SchemaError(ValueError):
    pass


# --- annotations ---------------------------------------------------------

def annot_to_dict(a: Annotation) -> dict[str, Any]:
    d: dict[str, Any] = {
        "type": a.kind,
        "id": a.id,
        "page_id": a.page_id,
        "color": a.color,
        "opacity": a.opacity,
        "created": a.created,
        "modified": a.modified,
    }
    if a.source_xref is not None:
        d["source_xref"] = a.source_xref
    if isinstance(a, MarkupAnnot):
        d.update(style=a.style, rects=[r.to_list() for r in a.rects], text=a.text)
    elif isinstance(a, InkAnnot):
        d.update(strokes=[[c for p in s for c in (p.x, p.y)] for s in a.strokes],
                 width=a.width, highlighter=a.highlighter)
        if a.arrow:
            d["arrow"] = True
    elif isinstance(a, ShapeAnnot):
        d.update(shape=a.shape, start=a.start.to_list(), end=a.end.to_list(),
                 width=a.width, fill=a.fill, fill_opacity=a.fill_opacity)
    elif isinstance(a, TextAnnot):
        d.update(rect=a.rect.to_list(), text=a.text, font_size=a.font_size,
                 font_family=a.font_family)
    elif isinstance(a, ImageAnnot):
        d.update(rect=a.rect.to_list(), image_ref=a.image_ref)
    else:  # pragma: no cover
        raise SchemaError(f"cannot serialise {type(a).__name__}")
    return d


def _req(d: dict, key: str, typ: type | tuple[type, ...]) -> Any:
    if key not in d:
        raise SchemaError(f"missing field {key!r}")
    v = d[key]
    types = typ if isinstance(typ, tuple) else (typ,)
    if float in types:
        types = types + (int,)
    # bool is a subclass of int; only accept it where bool is asked for
    if isinstance(v, bool) and bool not in types:
        raise SchemaError(f"field {key!r} has wrong type bool")
    if not isinstance(v, types):
        raise SchemaError(f"field {key!r} has wrong type {type(v).__name__}")
    return v


def _opt(d: dict, key: str, typ: type | tuple[type, ...], default: Any) -> Any:
    if key not in d or d[key] is None:
        return default
    return _req(d, key, typ)


def _points(flat: list) -> tuple[Point, ...]:
    if len(flat) % 2:
        raise SchemaError("stroke has odd number of coordinates")
    return tuple(Point.from_list(flat[i:i + 2]) for i in range(0, len(flat), 2))


def annot_from_dict(d: Any) -> Annotation:
    if not isinstance(d, dict):
        raise SchemaError("annotation must be an object")
    kind = _req(d, "type", str)
    if kind not in ANNOTATION_TYPES:
        raise SchemaError(f"unknown annotation type {kind!r}")
    common = dict(
        id=_req(d, "id", str),
        page_id=_req(d, "page_id", str),
        color=_req(d, "color", str),
        opacity=float(_req(d, "opacity", float)),
        created=float(_opt(d, "created", float, 0.0)),
        modified=float(_opt(d, "modified", float, 0.0)),
        source_xref=_opt(d, "source_xref", int, None),
    )
    try:
        if kind == "markup":
            return MarkupAnnot(style=_req(d, "style", str),
                               rects=tuple(Rect.from_list(r) for r in _req(d, "rects", list)),
                               text=_opt(d, "text", str, ""), **common)
        if kind == "ink":
            return InkAnnot(strokes=tuple(_points(s) for s in _req(d, "strokes", list)),
                            width=float(_req(d, "width", float)),
                            highlighter=bool(_opt(d, "highlighter", bool, False)),
                            arrow=bool(_opt(d, "arrow", bool, False)), **common)
        if kind == "shape":
            return ShapeAnnot(shape=_req(d, "shape", str),
                              start=Point.from_list(_req(d, "start", list)),
                              end=Point.from_list(_req(d, "end", list)),
                              width=float(_req(d, "width", float)),
                              fill=_opt(d, "fill", str, None),
                              fill_opacity=float(_opt(d, "fill_opacity", float, 0.25)), **common)
        if kind == "text":
            return TextAnnot(rect=Rect.from_list(_req(d, "rect", list)),
                             text=_req(d, "text", str),
                             font_size=float(_req(d, "font_size", float)),
                             font_family=_opt(d, "font_family", str, "sans-serif"), **common)
        if kind == "image":
            return ImageAnnot(rect=Rect.from_list(_req(d, "rect", list)),
                              image_ref=_req(d, "image_ref", str), **common)
    except SchemaError:
        raise
    except (ValueError, TypeError) as e:
        raise SchemaError(f"invalid {kind} annotation: {e}") from e
    raise SchemaError(f"unhandled type {kind!r}")  # pragma: no cover


# --- pages ---------------------------------------------------------------

def page_to_dict(p: Page) -> dict[str, Any]:
    if p.source_index is not None:
        return {"id": p.id, "source_index": p.source_index}
    return {"id": p.id, "source_index": None, "width": p.width, "height": p.height,
            "background": p.background}


def page_from_dict(d: Any) -> Page:
    if not isinstance(d, dict):
        raise SchemaError("page must be an object")
    try:
        return Page(id=_req(d, "id", str),
                    source_index=_opt(d, "source_index", int, None),
                    width=float(_opt(d, "width", float, 0.0)),
                    height=float(_opt(d, "height", float, 0.0)),
                    background=_opt(d, "background", str, "plain"))
    except SchemaError:
        raise
    except (ValueError, TypeError) as e:
        raise SchemaError(f"invalid page: {e}") from e


# --- document ------------------------------------------------------------

def document_to_dict(doc: Document) -> dict[str, Any]:
    return {
        "pdf": {"sha256": doc.pdf_sha256, "filename": doc.pdf_filename},
        "project_id": doc.project_id,
        "seq": doc.seq,
        "pdf_annots_imported": doc.pdf_annots_imported,
        "pages": [page_to_dict(p) for p in doc.pages],
        "annotations": [annot_to_dict(a) for a in doc.annotations()],
    }


def document_from_dict(d: Any) -> Document:
    if not isinstance(d, dict):
        raise SchemaError("document must be an object")
    pdf = _req(d, "pdf", dict)
    doc = Document(pdf_sha256=_req(pdf, "sha256", str),
                   pdf_filename=_opt(pdf, "filename", str, ""),
                   seq=_req(d, "seq", int),
                   project_id=_req(d, "project_id", str),
                   pdf_annots_imported=bool(_opt(d, "pdf_annots_imported", bool, False)))
    seen: set[str] = set()
    for pd in _req(d, "pages", list):
        p = page_from_dict(pd)
        if p.id in seen:
            raise SchemaError(f"duplicate page id {p.id!r}")
        seen.add(p.id)
        doc.pages.append(p)
    from .document import DocumentError
    for ad in _req(d, "annotations", list):
        try:
            doc.add(annot_from_dict(ad))
        except DocumentError as e:
            raise SchemaError(str(e)) from e
    return doc


# --- migrations ----------------------------------------------------------
# MIGRATIONS[n] upgrades an envelope from schema n to n+1.
def _v1_to_v2(env: dict) -> dict:
    """v2 adds a stable ``project_id``. Derived deterministically from the
    v1 content so every copy of the same v1 file gets the same id."""
    import hashlib
    import json
    doc = dict(env["document"])
    if "project_id" not in doc:
        blob = json.dumps(doc.get("pdf"), sort_keys=True).encode()
        doc["project_id"] = hashlib.sha256(b"cyanide-v1:" + blob).hexdigest()[:32]
    return {**env, "schema_version": 2, "document": doc}


MIGRATIONS: dict[int, Callable[[dict], dict]] = {1: _v1_to_v2}


def migrate(envelope: dict) -> dict:
    v = envelope.get("schema_version")
    if not isinstance(v, int) or isinstance(v, bool):
        raise SchemaError("missing schema_version")
    if v > SCHEMA_VERSION:
        raise SchemaError(f"sidecar was written by a newer Cyanide (schema {v}); "
                          f"this version understands up to {SCHEMA_VERSION}")
    while v < SCHEMA_VERSION:
        if v not in MIGRATIONS:
            raise SchemaError(f"no migration from schema {v}")
        envelope = MIGRATIONS[v](envelope)
        v = envelope["schema_version"]
    return envelope
