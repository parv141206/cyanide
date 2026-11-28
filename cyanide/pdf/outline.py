"""Turn a PDF's flat outline (level, title, page) into a tree. Pure Python.

Real-world outlines are messy: levels may start anywhere, jump by several
steps, or be absurdly deep. We nest by *relative* order only: an entry is a
child of the nearest previous entry with a smaller level.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

RUNAWAY_DEPTH = 12
_HEADING = re.compile(r"^(chapter|part|unit|module|appendix|section\s+[ivx\d]+\b)", re.I)


@dataclass
class OutlineNode:
    title: str
    page: int                # 1-based source page, 0 if none
    children: list["OutlineNode"] = field(default_factory=list)

    def count(self) -> int:
        return 1 + sum(c.count() for c in self.children)


def repair_levels(toc: list) -> list:
    """Fix "runaway" outlines (a common LaTeX bug where bookmark levels are
    never closed, so every chapter nests one deeper than the last, e.g.
    levels 1 → 18 → 40 → 61). Chapter/Part/Unit-like titles become top-level
    and everything else sits directly beneath them."""
    entries = [e for e in toc if isinstance(e, (list, tuple)) and len(e) >= 3]
    try:
        deepest = max(int(e[0]) for e in entries) if entries else 0
    except (TypeError, ValueError):
        return toc
    if deepest <= RUNAWAY_DEPTH:
        return toc
    headings = [bool(_HEADING.match(str(e[1]).strip())) for e in entries]
    if not any(headings):
        return [[1, e[1], e[2]] for e in entries]  # flat beats a 60-deep chain
    out = []
    seen_heading = False
    for e, is_head in zip(entries, headings):
        seen_heading = seen_heading or is_head
        out.append([1 if (is_head or not seen_heading) else 2, e[1], e[2]])
    return out


def build_tree(toc: list) -> list[OutlineNode]:
    toc = repair_levels(toc)
    roots: list[OutlineNode] = []
    stack: list[tuple[int, OutlineNode]] = []
    for entry in toc:
        try:
            level, title, page = int(entry[0]), str(entry[1]), int(entry[2])
        except (TypeError, ValueError, IndexError):
            continue
        node = OutlineNode(" ".join(title.split()) or "Untitled", max(page, 0))
        while stack and stack[-1][0] >= level:
            stack.pop()
        (stack[-1][1].children if stack else roots).append(node)
        stack.append((level, node))
    return roots


def flatten(nodes: list[OutlineNode]) -> list[OutlineNode]:
    out: list[OutlineNode] = []
    for n in nodes:
        out.append(n)
        out.extend(flatten(n.children))
    return out
