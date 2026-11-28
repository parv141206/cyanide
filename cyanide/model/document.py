"""The annotated document: page order + annotations. Pure Python, no GTK."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, Literal

from .annotations import Annotation, new_id

PageBackground = Literal["plain", "lined", "grid"]
BACKGROUNDS = ("plain", "lined", "grid")


@dataclass(frozen=True, slots=True)
class Page:
    """A page in the *output* order.

    ``source_index`` is the 0-based page index in the original PDF, or ``None``
    for a page the user inserted (then ``width``/``height``/``background``
    describe it).
    """
    id: str
    source_index: int | None = None
    width: float = 0.0
    height: float = 0.0
    background: PageBackground = "plain"

    def __post_init__(self) -> None:
        if self.source_index is None:
            if self.width <= 0 or self.height <= 0:
                raise ValueError("inserted page needs a positive size")
            if self.background not in BACKGROUNDS:
                raise ValueError(f"bad background {self.background!r}")
        elif self.source_index < 0:
            raise ValueError("negative source index")

    @property
    def inserted(self) -> bool:
        return self.source_index is None

    @staticmethod
    def original(index: int) -> "Page":
        return Page(id=f"src-{index}", source_index=index)

    @staticmethod
    def blank(width: float, height: float, background: PageBackground = "plain") -> "Page":
        return Page(id=new_id(), source_index=None, width=width, height=height,
                    background=background)


class DocumentError(Exception):
    """Raised when an operation does not fit the current document state."""


@dataclass
class Document:
    pdf_sha256: str
    pdf_filename: str
    pages: list[Page] = field(default_factory=list)
    # z-ordered (first = bottom)
    _annots: dict[str, Annotation] = field(default_factory=dict)
    # True once the original PDF's own annotations have been imported.
    pdf_annots_imported: bool = False
    # Number of commands ever applied; used to pair sidecar with journal.
    seq: int = 0
    # Stable identity of this annotation project (survives moves/copies).
    project_id: str = field(default_factory=new_id)

    @staticmethod
    def new(pdf_sha256: str, pdf_filename: str, page_count: int) -> "Document":
        return Document(pdf_sha256=pdf_sha256, pdf_filename=pdf_filename,
                        pages=[Page.original(i) for i in range(page_count)])

    # --- pages --------------------------------------------------------
    def page_index(self, page_id: str) -> int:
        for i, p in enumerate(self.pages):
            if p.id == page_id:
                return i
        raise DocumentError(f"no page {page_id!r}")

    def page(self, page_id: str) -> Page:
        return self.pages[self.page_index(page_id)]

    def has_page(self, page_id: str) -> bool:
        return any(p.id == page_id for p in self.pages)

    def insert_page(self, index: int, page: Page) -> None:
        if self.has_page(page.id):
            raise DocumentError(f"duplicate page id {page.id!r}")
        if not 0 <= index <= len(self.pages):
            raise DocumentError(f"page index {index} out of range")
        self.pages.insert(index, page)

    def remove_page(self, page_id: str) -> tuple[int, Page]:
        i = self.page_index(page_id)
        if any(a.page_id == page_id for a in self._annots.values()):
            raise DocumentError("page still has annotations")
        return i, self.pages.pop(i)

    # --- annotations --------------------------------------------------
    def __len__(self) -> int:
        return len(self._annots)

    def __contains__(self, annot_id: str) -> bool:
        return annot_id in self._annots

    def get(self, annot_id: str) -> Annotation:
        try:
            return self._annots[annot_id]
        except KeyError:
            raise DocumentError(f"no annotation {annot_id!r}") from None

    def annotations(self) -> Iterator[Annotation]:
        return iter(list(self._annots.values()))

    def annotations_on(self, page_id: str) -> list[Annotation]:
        return [a for a in self._annots.values() if a.page_id == page_id]

    def z_index(self, annot_id: str) -> int:
        for i, k in enumerate(self._annots):
            if k == annot_id:
                return i
        raise DocumentError(f"no annotation {annot_id!r}")

    def add(self, annot: Annotation, z: int | None = None) -> None:
        if annot.id in self._annots:
            raise DocumentError(f"duplicate annotation id {annot.id!r}")
        if not self.has_page(annot.page_id):
            raise DocumentError(f"annotation refers to unknown page {annot.page_id!r}")
        if z is None or z >= len(self._annots):
            self._annots[annot.id] = annot
            return
        items = list(self._annots.items())
        items.insert(max(0, z), (annot.id, annot))
        self._annots = dict(items)

    def remove(self, annot_id: str) -> Annotation:
        try:
            return self._annots.pop(annot_id)
        except KeyError:
            raise DocumentError(f"no annotation {annot_id!r}") from None

    def replace(self, annot: Annotation) -> Annotation:
        old = self.get(annot.id)
        if not self.has_page(annot.page_id):
            raise DocumentError(f"annotation refers to unknown page {annot.page_id!r}")
        self._annots[annot.id] = annot
        return old

    def image_refs(self) -> set[str]:
        return {a.image_ref for a in self._annots.values() if hasattr(a, "image_ref")}
