"""Cached per-page render nodes for saved annotations.

Each page's annotations are drawn once into GSK render nodes and reused
every frame until that page changes (or the zoom does), so scrolling past a
heavily annotated page costs nothing.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Graphene, Gtk  # noqa: E402

from ..model.commands import Command  # noqa: E402
from ..persistence import Session  # noqa: E402
from . import annot_render  # noqa: E402
from .layout import PageSpec  # noqa: E402


class ImageCache:
    def __init__(self, path_for: Callable[[str], Path]) -> None:
        self.path_for = path_for
        self._surfaces: dict[str, cairo.ImageSurface | None] = {}

    def __call__(self, ref: str) -> cairo.ImageSurface | None:
        if ref not in self._surfaces:
            self._surfaces[ref] = self._load(ref)
        return self._surfaces[ref]

    def _load(self, ref: str) -> cairo.ImageSurface | None:
        try:
            tex = Gdk.Texture.new_from_filename(str(self.path_for(ref)))
        except Exception:  # noqa: BLE001 — missing/corrupt image: draw a placeholder
            return None
        w, h = tex.get_width(), tex.get_height()
        stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, w)
        buf = bytearray(stride * h)
        downloader = Gdk.TextureDownloader.new(tex)
        downloader.set_format(Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED)
        data, dstride = downloader.download_bytes()
        raw = data.get_data()
        for row in range(h):
            buf[row * stride:row * stride + w * 4] = raw[row * dstride:row * dstride + w * 4]
        return cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_ARGB32, w, h, stride)


class AnnotationLayer:
    def __init__(self, session: Session, images: ImageCache) -> None:
        self.session = session
        self.images = images
        self.hidden: set[str] = set()      # being dragged/edited: drawn live instead
        self._hidden_by: dict[str, set[str]] = {}  # owner → ids (tools vs. text editor)
        self._version: dict[str, int] = {}
        self._cache: dict[str, tuple] = {}
        session.listeners.append(self._on_change)

    def _on_change(self, cmd: Command) -> None:
        for pid in cmd.touched_pages():
            self.invalidate(pid)

    def invalidate(self, page_id: str | None = None) -> None:
        if page_id is None:
            self._cache.clear()
        else:
            self._version[page_id] = self._version.get(page_id, 0) + 1
            self._cache.pop(page_id, None)

    def set_hidden(self, ids: set[str], owner: str = "tool") -> None:
        """Hide ``ids`` on behalf of ``owner``; the hidden set is the union over
        owners, so a tool finishing a drag can't un-hide the text being edited."""
        self._hidden_by[owner] = set(ids)
        union = set().union(*self._hidden_by.values())
        if union != self.hidden:
            pages = {self.session.doc.get(i).page_id for i in union ^ self.hidden
                     if i in self.session.doc}
            self.hidden = union
            for p in pages:
                self.invalidate(p)

    def nodes(self, page_id: str, spec: PageSpec, x: float, y: float, w: float,
              h: float, allow_stale: bool = False) -> tuple:
        """(marker_node, normal_node, drawn_rect) for a page placed at
        (x, y, w, h). ``drawn_rect`` is the page rect the nodes were made for:
        while zooming (``allow_stale``) an older rendering is returned and the
        caller scales it, instead of re-rasterising every frame."""
        version = self._version.get(page_id, 0)
        key = (round(x, 2), round(y, 2), round(w, 2), round(h, 2), version)
        hit = self._cache.get(page_id)
        if hit is not None and (hit[0] == key or (allow_stale and hit[0][4] == version)):
            return hit[1], hit[2], hit[3]
        annots = [a for a in self.session.doc.annotations_on(page_id) if a.id not in self.hidden]
        markers = [a for a in annots if annot_render.is_marker(a)]
        normal = [a for a in annots if not annot_render.is_marker(a)]
        scale = w / spec.display_size[0] if spec.display_size[0] else 1.0
        m = self._render(markers, spec, x, y, w, h, scale)
        n = self._render(normal, spec, x, y, w, h, scale)
        rect = (x, y, w, h)
        self._cache[page_id] = (key, m, n, rect)
        return m, n, rect

    def _render(self, annots, spec, x, y, w, h, scale):
        """Rasterise only the area the annotations cover (not the whole page:
        at high zoom a page is tens of megapixels)."""
        if not annots:
            return None
        matrix = annot_render.page_matrix(spec, x, y, scale)
        x0 = y0 = float("inf")
        x1 = y1 = float("-inf")
        for a in annots:
            b = a.bbox().inflated(max(2.0, getattr(a, "width", 0) * 3))
            for px, py in ((b.x0, b.y0), (b.x1, b.y0), (b.x0, b.y1), (b.x1, b.y1)):
                cx, cy = matrix.transform_point(px, py)
                x0, y0, x1, y1 = min(x0, cx), min(y0, cy), max(x1, cx), max(y1, cy)
        x0, y0 = max(x0, x), max(y0, y)
        x1, y1 = min(x1, x + w), min(y1, y + h)
        if x1 <= x0 or y1 <= y0:
            return None
        x0, y0 = math.floor(x0), math.floor(y0)
        x1, y1 = math.ceil(x1), math.ceil(y1)
        snap = Gtk.Snapshot()
        cr = snap.append_cairo(Graphene.Rect().init(x0, y0, x1 - x0, y1 - y0))
        cr.transform(matrix)
        annot_render.draw_all(cr, annots, spec, self.images)
        del cr
        return snap.to_node()
