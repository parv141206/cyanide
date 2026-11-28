"""Shared test helpers: sample PDFs and random annotations."""

from __future__ import annotations

import random
from pathlib import Path

import pymupdf

from cyanide.model import (Document, ImageAnnot, InkAnnot, MarkupAnnot, Point, Rect, ShapeAnnot,
                           TextAnnot)
from cyanide.model.schema import document_to_dict

PALETTE = ["#f3e19a", "#f5c6a5", "#efb8c0", "#cdbfe8", "#b5d3ec", "#c3ddb4", "#b3e0d6", "#e3d3b8"]

# 2x2 grey PNG (valid; generated with PyMuPDF)
TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000002000000020802000000fdd49a73000000097048597300000ec4"
    "00000ec401952b0e1b0000000e49444154789c63d802060c100a003b1e08710ad51aaa0000000049454e44ae426082")


def make_pdf(path: Path, pages: int = 3, size=(595, 842)) -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=size[0], height=size[1])
        page.insert_text((72, 72), f"Page {i + 1}: The quick brown fox jumps over the lazy dog.",
                         fontsize=12)
        page.insert_text((72, 100), "Second line of sample text for highlighting.", fontsize=12)
    doc.save(str(path))
    doc.close()
    return path


def snapshot(doc: Document) -> dict:
    return document_to_dict(doc)


def random_annot(rng: random.Random, page_id: str, image_ref: str | None = None):
    def pt():
        return Point(round(rng.uniform(0, 595), 3), round(rng.uniform(0, 842), 3))

    def rect():
        a, b = pt(), pt()
        return Rect.from_points(a, Point(a.x + abs(b.x - a.x) + 1, a.y + abs(b.y - a.y) + 1))

    ident = "%032x" % rng.getrandbits(128)
    color = rng.choice(PALETTE)
    t = rng.uniform(1e9, 2e9)
    common = dict(id=ident, page_id=page_id, color=color, created=t, modified=t)
    kind = rng.choice(["markup", "ink", "shape", "text"] + (["image"] if image_ref else []))
    if kind == "markup":
        return MarkupAnnot(style=rng.choice(["highlight", "underline", "strikeout"]),
                           rects=tuple(rect() for _ in range(rng.randint(1, 3))),
                           text="some words", opacity=0.5, **common)
    if kind == "ink":
        return InkAnnot(strokes=tuple(tuple(pt() for _ in range(rng.randint(1, 20)))
                                      for _ in range(rng.randint(1, 3))),
                        width=rng.choice([1.0, 2.0, 4.5]), highlighter=rng.random() < 0.2, **common)
    if kind == "shape":
        return ShapeAnnot(shape=rng.choice(["line", "arrow", "rect", "ellipse"]), start=pt(),
                          end=pt(), width=2.0, fill=rng.choice([None, "#ffffff"]), **common)
    if kind == "text":
        return TextAnnot(rect=rect(), text=rng.choice(["note", "ünïcødé ✓", "multi\nline"]),
                         font_size=rng.choice([10.0, 12.0, 18.0]), **common)
    return ImageAnnot(rect=rect(), image_ref=image_ref, **common)
