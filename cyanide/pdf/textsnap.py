"""Snapping highlight/underline/strikeout to the PDF's text.

``select_words`` is pure (testable); ``TextIndex`` caches word boxes per
page using a read-only PyMuPDF handle.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from ..model.geometry import Point, Rect


@dataclass(frozen=True)
class Word:
    rect: Rect
    text: str
    line: tuple[int, int]  # (block, line) — words on the same visual line


@dataclass(frozen=True)
class Selection:
    rects: tuple[Rect, ...]   # one per line
    text: str


def _line_span(words: list[Word], i: int) -> tuple[float, float]:
    r = words[i].rect
    return r.y0, r.y1


def word_index_at(words: list[Word], p: Point, *, exact: bool = False, slop: float = 1.5) -> int | None:
    """Index of the word under ``p``. With ``exact=False`` falls back to the
    most sensible nearby word (same visual line first, then nearest)."""
    for i, w in enumerate(words):
        if w.rect.inflated(slop).contains(p):
            return i
    if exact or not words:
        return None
    same_line = [i for i, w in enumerate(words) if w.rect.y0 - slop <= p.y <= w.rect.y1 + slop]
    pool = same_line or range(len(words))

    def dist(i: int) -> float:
        r = words[i].rect
        dx = max(r.x0 - p.x, 0, p.x - r.x1)
        dy = max(r.y0 - p.y, 0, p.y - r.y1)
        return math.hypot(dx, dy * (1 if same_line else 2.5))  # prefer horizontal reach
    return min(pool, key=dist)


def select_words(words: list[Word], a: Point, b: Point) -> Selection | None:
    """Text selection from ``a`` to ``b`` in reading order, as one rect per line."""
    if not words:
        return None
    ia = word_index_at(words, a)
    ib = word_index_at(words, b)
    if ia is None or ib is None:
        return None
    lo, hi = min(ia, ib), max(ia, ib)
    rects: list[Rect] = []
    texts: list[str] = []
    cur_line = None
    cur: list[Rect] = []
    for w in words[lo:hi + 1]:
        if w.line != cur_line and cur:
            rects.append(Rect.union_all(cur))
            cur = []
        cur_line = w.line
        cur.append(w.rect)
        texts.append(w.text)
    if cur:
        rects.append(Rect.union_all(cur))
    return Selection(tuple(rects), " ".join(texts))


class TextIndex:
    """Lazily extracted word boxes for each source page of one PDF."""

    def __init__(self, pdf_path: Path | str) -> None:
        self.pdf_path = str(pdf_path)
        self._doc = None
        self._cache: dict[int, list[Word]] = {}

    def document(self):
        """The shared read-only PyMuPDF handle (outline, search)."""
        if self._doc is None:
            import pymupdf
            self._doc = pymupdf.open(self.pdf_path)
        return self._doc

    def words(self, source_index: int) -> list[Word]:
        if source_index in self._cache:
            return self._cache[source_index]
        self.document()
        out: list[Word] = []
        if 0 <= source_index < self._doc.page_count:
            raw = self._doc[source_index].get_text("words", sort=False)
            raw.sort(key=lambda w: (w[5], w[6], w[7]))
            for x0, y0, x1, y1, text, block, line, _wno in raw:
                if x1 > x0 and y1 > y0:
                    out.append(Word(Rect(x0, y0, x1, y1), text, (block, line)))
        self._cache[source_index] = out
        return out

    def has_text_at(self, source_index: int, p: Point) -> bool:
        return word_index_at(self.words(source_index), p, exact=True) is not None

    def close(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None
