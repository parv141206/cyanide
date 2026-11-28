"""Build a PDF from the model: the base pages in model order, inserted blank
pages, and every annotation as a *real* PDF annotation.

Modes
-----
* ``annotated`` — markup/ink/shapes/text become editable PDF annotations;
  images are drawn into the page content.
* ``bundle``    — like annotated, but images are Stamp annotations and the
  Cyanide project (JSON + images) is embedded, so the file can be reopened
  in Cyanide with everything editable. Every annotation we write carries
  ``/NM (cyanide:<id>)`` so it can be stripped again.
* ``flattened`` — everything baked into page content (max compatibility).

The base PDF is opened read-only; output is written atomically.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Callable, Literal

import pymupdf

from ..model.annotations import (Annotation, ImageAnnot, InkAnnot, MarkupAnnot, ShapeAnnot,
                                 TextAnnot, hex_to_rgb)
from ..model.document import Document, Page
from ..persistence.atomic import atomic_write

Mode = Literal["annotated", "bundle", "flattened"]

EMBED_PROJECT = "cyanide-project.json"
EMBED_IMAGE_PREFIX = "cyanide-image-"
NM_PREFIX = "cyanide:"
AUTHOR = "Cyanide"
FALLBACK_SIZE = (595.0, 842.0)


class ExportError(Exception):
    pass


def _blend_with_white(rgb: tuple[float, float, float], alpha: float) -> tuple[float, ...]:
    return tuple(c * alpha + (1 - alpha) for c in rgb)


def assemble_pages(doc: Document, base: pymupdf.Document) -> list[int]:
    """Arrange ``base`` (in place) to follow ``doc.pages``. Returns, for every
    output page, the source index it came from (-1 for inserted/blank)."""
    n = base.page_count
    sources = [p.source_index for p in doc.pages
               if p.source_index is not None and p.source_index < n]
    if sources != list(range(n)):
        if sources:
            base.select(sources)
        else:
            base.delete_pages(0, n - 1)
    out_sources: list[int] = []
    for j, p in enumerate(doc.pages):
        if p.source_index is not None and p.source_index < n:
            out_sources.append(p.source_index)
            continue
        w, h = (p.width, p.height) if p.inserted else FALLBACK_SIZE
        base.new_page(pno=j, width=w, height=h)
        if p.inserted:
            _draw_background(base[j], p)
        out_sources.append(-1)
    return out_sources


def _draw_background(page: pymupdf.Page, p: Page) -> None:
    if p.background == "plain":
        return
    color = (0.62, 0.68, 0.78)
    shape = page.new_shape()
    w, h = p.width, p.height
    if p.background == "lined":
        y = 72.0
        while y < h - 36:
            shape.draw_line((36, y), (w - 36, y))
            y += 24.0
    else:
        step = 14.17
        x = step
        while x < w:
            shape.draw_line((x, 0), (x, h))
            x += step
        y = step
        while y < h:
            shape.draw_line((0, y), (w, y))
            y += step
    shape.finish(color=color, width=0.5)
    shape.commit(overlay=False)


def _embed_font_appearance(pdf: pymupdf.Document, annot: pymupdf.Annot, a: TextAnnot) -> None:
    """Replace the FreeText's appearance with one drawn in the *actual* font
    (embedded), so other viewers show e.g. Excalifont instead of Helvetica.
    The annotation stays a real, editable FreeText; if a viewer regenerates
    the appearance it simply falls back to its default font."""
    from .. import fonts
    ff = fonts.font_file(a.font_family)
    if ff is None:
        return
    w, h = a.rect.width, a.rect.height
    if w <= 1 or h <= 1:
        return
    body = "<br/>".join(html.escape(line) for line in a.text.split("\n")) or "&#8203;"
    css = (f"@font-face {{font-family: cyfont; src: url({ff.name});}} "
           f"p {{font-family: cyfont, sans-serif; font-size: {a.font_size:g}pt; "
           f"color: {a.color}; margin: 0; line-height: 1.25;}}")
    try:
        tmp = pymupdf.open()
        pad = 2.0
        room = h + 40 * a.font_size  # generous: measure first, then size the box
        tp = tmp.new_page(width=w, height=room)
        spare, _scale = tp.insert_htmlbox(pymupdf.Rect(pad, pad, w - pad, room),
                                          f"<p>{body}</p>", css=css,
                                          archive=pymupdf.Archive(str(ff.parent)), scale_low=1)
        used = (room - pad) - max(spare, 0) + pad
        if used > h:  # the PDF's text layout needs more room: grow the annotation
            h = used
            r = annot.rect
            annot.set_rect(pymupdf.Rect(r.x0, r.y0, r.x1, r.y0 + h))
            annot.update()
        # The text sits at the *top* of the tall scratch page; in PDF space
        # (origin bottom-left) that is the band y ∈ [room - h, room].
        band = (room - h, room)
        src = pymupdf.open("pdf", tmp.tobytes())
        tmp.close()
        pdf.insert_pdf(src)
        src.close()
        last = pdf.page_count - 1
        scratch = pdf[last]
        contents = scratch.read_contents()
        kind, res = pdf.xref_get_key(scratch.xref, "Resources")
        kind_ap, ap = pdf.xref_get_key(annot.xref, "AP/N")
        if kind_ap != "xref" or kind not in ("xref", "dict"):
            pdf.delete_page(last)
            return
        nx = int(ap.split()[0])
        pdf.update_stream(nx, contents)
        pdf.xref_set_key(nx, "Resources", res)
        pdf.xref_set_key(nx, "BBox", f"[0 {band[0]:g} {w:g} {band[1]:g}]")
        pdf.xref_set_key(nx, "Matrix", "[1 0 0 1 0 0]")
        pdf.delete_page(last)
    except Exception:  # noqa: BLE001 — keep the standard appearance on any failure
        if pdf.page_count and "scratch" in locals():
            try:
                if pdf[pdf.page_count - 1].xref == scratch.xref:
                    pdf.delete_page(pdf.page_count - 1)
            except Exception:  # noqa: BLE001
                pass


def _css_family(family: str) -> str:
    """Map any font to a generic family MuPDF can always render."""
    f = (family or "").lower()
    if "mono" in f or "code" in f or "courier" in f:
        return "monospace"
    if "serif" in f and "sans" not in f:
        return "serif"
    return "sans-serif"


def _tag(pdf: pymupdf.Document, annot: pymupdf.Annot, a: Annotation) -> None:
    pdf.xref_set_key(annot.xref, "NM", pymupdf.get_pdf_str(NM_PREFIX + a.id))


def _finish(pdf: pymupdf.Document, annot: pymupdf.Annot, a: Annotation, info: str = "") -> None:
    annot.set_info(title=AUTHOR, content=info)
    annot.update()
    _tag(pdf, annot, a)


def add_annotation(pdf: pymupdf.Document, page: pymupdf.Page, a: Annotation, mode: Mode,
                   image_path: Callable[[str], Path]) -> None:
    rgb = hex_to_rgb(a.color)
    rot = page.rotation
    if isinstance(a, MarkupAnnot):
        quads = [pymupdf.Rect(*r.to_list()).quad for r in a.rects]
        adder = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
                 "strikeout": page.add_strikeout_annot}[a.style]
        annot = adder(quads=quads)
        annot.set_colors(stroke=rgb)
        annot.set_opacity(a.opacity)
        _finish(pdf, annot, a, a.text)
    elif isinstance(a, InkAnnot):
        annot = page.add_ink_annot([[(p.x, p.y) for p in s] for s in a.drawn_strokes()])
        annot.set_colors(stroke=rgb)
        annot.set_border(width=a.width)
        annot.set_opacity(a.opacity)
        if a.highlighter:
            annot.set_blendmode(pymupdf.PDF_BM_Multiply)
        _finish(pdf, annot, a)
    elif isinstance(a, ShapeAnnot):
        s, e = (a.start.x, a.start.y), (a.end.x, a.end.y)
        fill = None
        if a.fill is not None:
            fill = _blend_with_white(hex_to_rgb(a.fill), a.fill_opacity)
        if a.shape in ("line", "arrow"):
            annot = page.add_line_annot(s, e)
            if a.shape == "arrow":
                annot.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
                fill = rgb
        else:
            r = pymupdf.Rect(s, e).normalize()
            r = r + (-a.width / 2, -a.width / 2, a.width / 2, a.width / 2)
            annot = page.add_rect_annot(r) if a.shape == "rect" else page.add_circle_annot(r)
        annot.set_border(width=a.width)
        annot.set_colors(stroke=rgb, fill=fill)
        annot.set_opacity(a.opacity)
        _finish(pdf, annot, a)
    elif isinstance(a, TextAnnot):
        body = "<br/>".join(html.escape(line) for line in a.text.split("\n")) or "&#8203;"
        style = (f"font-family: {_css_family(a.font_family)}; font-size: {a.font_size:g}pt; "
                 f"color: {a.color}; line-height: 1.25;")
        annot = page.add_freetext_annot(pymupdf.Rect(*a.rect.to_list()),
                                        f'<p style="{style}">{body}</p>',
                                        fontsize=a.font_size, richtext=True,
                                        opacity=a.opacity, rotate=rot)
        annot.set_info(title=AUTHOR, content=a.text)
        annot.update()
        if rot == 0:
            _embed_font_appearance(pdf, annot, a)
        _tag(pdf, annot, a)
    elif isinstance(a, ImageAnnot):
        data = image_path(a.image_ref).read_bytes()
        rect = pymupdf.Rect(*a.rect.to_list())
        if mode == "bundle":
            annot = page.add_stamp_annot(rect, stamp=data)
            annot.set_opacity(a.opacity)
            _finish(pdf, annot, a)
        else:
            page.insert_image(rect, stream=data, keep_proportion=False, rotate=rot)
    else:  # pragma: no cover
        raise ExportError(f"cannot export {type(a).__name__}")


def build(doc: Document, base_path: Path | str, image_path: Callable[[str], Path], *,
          mode: Mode = "annotated", embed: bytes | None = None) -> pymupdf.Document:
    """Return an in-memory PDF. ``embed`` (bundle mode) is the project envelope."""
    pdf = pymupdf.open(str(base_path))
    if pdf.needs_pass:
        raise ExportError("the base PDF is password protected")
    assemble_pages(doc, pdf)

    # Remove annotations the model already represents: ours (from an earlier
    # write) and, once imported, the PDF's own editable-type annotations.
    from .import_annots import IMPORTED_TYPES
    page_index = {p.id: j for j, p in enumerate(doc.pages)}
    for j in range(pdf.page_count):
        page = pdf[j]
        for annot in list(page.annots() or []):
            nm = (annot.info or {}).get("id") or ""
            if nm.startswith(NM_PREFIX) or (doc.pdf_annots_imported
                                            and annot.type[1] in IMPORTED_TYPES):
                page.delete_annot(annot)

    for a in doc.annotations():
        j = page_index.get(a.page_id)
        if j is None:
            continue
        add_annotation(pdf, pdf[j], a, mode, image_path)

    if mode == "flattened":
        pdf.bake(annots=True, widgets=False)
    if mode == "bundle":
        for name in list(pdf.embfile_names()):
            if name.startswith("cyanide-"):
                pdf.embfile_del(name)
        if embed is None:
            raise ExportError("bundle mode needs the project data to embed")
        pdf.embfile_add(EMBED_PROJECT, embed, filename=EMBED_PROJECT,
                        desc="Cyanide annotations — reopen this PDF in Cyanide to edit them")
        for ref in sorted(doc.image_refs()):
            pdf.embfile_add(EMBED_IMAGE_PREFIX + ref, image_path(ref).read_bytes(),
                            filename=ref, desc="Cyanide image")
    return pdf


def write(doc: Document, base_path: Path | str, image_path: Callable[[str], Path],
          out_path: Path | str, *, mode: Mode = "annotated", embed: bytes | None = None) -> None:
    out_path = Path(out_path)
    if out_path.resolve() == Path(base_path).resolve():
        raise ExportError("refusing to overwrite the original PDF")
    pdf = build(doc, base_path, image_path, mode=mode, embed=embed)
    try:
        data = pdf.tobytes(garbage=1, deflate=True)
    finally:
        pdf.close()
    atomic_write(out_path, data)
