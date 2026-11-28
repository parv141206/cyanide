"""Reading Cyanide single-file bundles (``name.cyanide.pdf``).

A bundle is an ordinary annotated PDF (see ``export`` mode "bundle") that
also embeds the Cyanide project. Reopening it rebuilds a *clean base* PDF —
our annotations, inserted pages and embedded files removed — so the base
renders exactly like the original and every annotation stays editable.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pymupdf

from ..model.document import Document
from ..persistence.atomic import atomic_write
from .export import EMBED_IMAGE_PREFIX, EMBED_PROJECT, NM_PREFIX


class BundleError(Exception):
    pass


def read_envelope(path: Path | str) -> bytes | None:
    """The embedded project JSON, or None if ``path`` isn't a Cyanide bundle."""
    try:
        with pymupdf.open(str(path)) as pdf:
            if pdf.needs_pass or EMBED_PROJECT not in pdf.embfile_names():
                return None
            return pdf.embfile_get(EMBED_PROJECT)
    except (RuntimeError, ValueError):  # not a PDF / unreadable
        return None


def is_bundle(path: Path | str) -> bool:
    return read_envelope(path) is not None


def reconstruct_base(bundle_path: Path | str, doc: Document, out_path: Path) -> int:
    """Write the clean base PDF for ``doc`` (whose page list is in bundle
    order). Returns the base page count."""
    with pymupdf.open(str(bundle_path)) as pdf:
        if pdf.page_count != len(doc.pages):
            raise BundleError(f"bundle has {pdf.page_count} pages but its data describes "
                              f"{len(doc.pages)}")
        for j in range(pdf.page_count):
            page = pdf[j]
            for annot in list(page.annots() or []):
                if ((annot.info or {}).get("id") or "").startswith(NM_PREFIX):
                    page.delete_annot(annot)
        inserted = [j for j, p in enumerate(doc.pages) if p.inserted]
        for j in reversed(inserted):
            pdf.delete_page(j)
        for name in list(pdf.embfile_names()):
            if name.startswith("cyanide-"):
                pdf.embfile_del(name)
        expected = sum(1 for p in doc.pages if not p.inserted)
        if pdf.page_count != expected:  # pragma: no cover — defensive
            raise BundleError("unexpected page count after rebuilding the base")
        if pdf.page_count == 0:
            pdf.new_page()  # a PDF needs a page; it is never referenced
        data = pdf.tobytes(garbage=3, deflate=True)
    atomic_write(out_path, data)
    return expected


def extract_images(bundle_path: Path | str, images_dir: Path) -> int:
    n = 0
    with pymupdf.open(str(bundle_path)) as pdf:
        for name in pdf.embfile_names():
            if not name.startswith(EMBED_IMAGE_PREFIX):
                continue
            ref = name[len(EMBED_IMAGE_PREFIX):]
            data = pdf.embfile_get(name)
            if hashlib.sha256(data).hexdigest() != ref.split(".")[0]:
                continue  # damaged image; skip rather than store wrong bytes
            images_dir.mkdir(parents=True, exist_ok=True)
            target = images_dir / ref
            if not target.exists():
                atomic_write(target, data)
            n += 1
    return n
