"""Read-only facts about a PDF."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf


@dataclass(frozen=True)
class PdfInfo:
    page_count: int
    # unrotated page sizes in points (width, height) — the model's coordinate space
    page_sizes: tuple[tuple[float, float], ...]
    rotations: tuple[int, ...]
    title: str = ""


def read_info(path: Path | str) -> PdfInfo:
    with pymupdf.open(str(path)) as doc:
        if doc.needs_pass:
            raise PermissionError("This PDF is password protected")
        sizes, rots = [], []
        for p in doc:
            r = p.rotation % 360
            w, h = p.rect.width, p.rect.height  # rect is already rotated
            sizes.append((h, w) if r in (90, 270) else (w, h))
            rots.append(r)
        title = (doc.metadata or {}).get("title") or ""
        return PdfInfo(len(sizes), tuple(sizes), tuple(rots), title.strip())
