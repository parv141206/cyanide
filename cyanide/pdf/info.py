"""Read-only facts about a PDF."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf


@dataclass(frozen=True)
class PdfInfo:
    page_count: int
    # unrotated page sizes in points (width, height)
    page_sizes: tuple[tuple[float, float], ...]


def read_info(path: Path | str) -> PdfInfo:
    with pymupdf.open(str(path)) as doc:
        if doc.needs_pass:
            raise PermissionError("PDF is password protected")
        sizes = tuple((p.mediabox.width, p.mediabox.height) for p in doc)
        return PdfInfo(len(sizes), sizes)
