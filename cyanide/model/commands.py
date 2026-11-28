"""Command pattern: every change to a :class:`Document` is a Command.

Commands are

* **atomic** — ``apply`` validates first and either fully succeeds or leaves
  the document untouched (raising :class:`DocumentError`);
* **invertible** — ``inverse()`` returns the command that undoes it;
* **serialisable** — ``to_dict``/``command_from_dict`` so the crash journal can
  replay them.

Commands carry full before/after values, so replay never depends on anything
but the document state they were recorded against.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar

from .annotations import Annotation
from .document import Document, DocumentError, Page
from .schema import SchemaError, annot_from_dict, annot_to_dict, page_from_dict, page_to_dict


class Command:
    op: ClassVar[str] = ""
    label: str = ""

    def apply(self, doc: Document) -> None:
        raise NotImplementedError

    def inverse(self) -> "Command":
        raise NotImplementedError

    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError

    # page ids whose content changed (lets the UI invalidate caches)
    def touched_pages(self) -> set[str]:
        return set()


@dataclass(frozen=True)
class AddAnnots(Command):
    op: ClassVar[str] = "add"
    annots: tuple[Annotation, ...]
    z: tuple[int | None, ...] | None = None
    label: str = "Add"

    def _zs(self) -> tuple[int | None, ...]:
        return self.z if self.z is not None else (None,) * len(self.annots)

    def apply(self, doc: Document) -> None:
        ids = [a.id for a in self.annots]
        if len(set(ids)) != len(ids):
            raise DocumentError("duplicate ids in AddAnnots")
        for a in self.annots:
            if a.id in doc:
                raise DocumentError(f"annotation {a.id} already exists")
            if not doc.has_page(a.page_id):
                raise DocumentError(f"unknown page {a.page_id}")
        # insert in ascending z order so recorded positions are reproduced
        order = sorted(range(len(self.annots)),
                       key=lambda i: (self._zs()[i] is None, self._zs()[i] or 0))
        for i in order:
            doc.add(self.annots[i], self._zs()[i])

    def inverse(self) -> "RemoveAnnots":
        return RemoveAnnots(self.annots, self.z, label=self.label)

    def to_dict(self) -> dict[str, Any]:
        return {"op": self.op, "label": self.label,
                "annots": [annot_to_dict(a) for a in self.annots],
                "z": list(self.z) if self.z is not None else None}

    def touched_pages(self) -> set[str]:
        return {a.page_id for a in self.annots}


@dataclass(frozen=True)
class RemoveAnnots(Command):
    op: ClassVar[str] = "remove"
    annots: tuple[Annotation, ...]
    z: tuple[int | None, ...] | None = None
    label: str = "Delete"

    @staticmethod
    def of(doc: Document, ids: list[str], label: str = "Delete") -> "RemoveAnnots":
        annots = tuple(doc.get(i) for i in ids)
        return RemoveAnnots(annots, tuple(doc.z_index(i) for i in ids), label=label)

    def apply(self, doc: Document) -> None:
        for a in self.annots:
            if a.id not in doc:
                raise DocumentError(f"annotation {a.id} does not exist")
            if doc.get(a.id) != a:
                raise DocumentError(f"annotation {a.id} changed since command was recorded")
        for a in self.annots:
            doc.remove(a.id)

    def inverse(self) -> AddAnnots:
        return AddAnnots(self.annots, self.z, label=self.label)

    def to_dict(self) -> dict[str, Any]:
        return {"op": self.op, "label": self.label,
                "annots": [annot_to_dict(a) for a in self.annots],
                "z": list(self.z) if self.z is not None else None}

    def touched_pages(self) -> set[str]:
        return {a.page_id for a in self.annots}


@dataclass(frozen=True)
class UpdateAnnots(Command):
    op: ClassVar[str] = "update"
    old: tuple[Annotation, ...]
    new: tuple[Annotation, ...]
    label: str = "Edit"

    def __post_init__(self) -> None:
        if len(self.old) != len(self.new) or any(o.id != n.id for o, n in zip(self.old, self.new)):
            raise ValueError("UpdateAnnots old/new mismatch")

    def apply(self, doc: Document) -> None:
        for o, n in zip(self.old, self.new):
            if o.id not in doc or doc.get(o.id) != o:
                raise DocumentError(f"annotation {o.id} is not in the expected state")
            if not doc.has_page(n.page_id):
                raise DocumentError(f"unknown page {n.page_id}")
        for n in self.new:
            doc.replace(n)

    def inverse(self) -> "UpdateAnnots":
        return UpdateAnnots(self.new, self.old, label=self.label)

    def to_dict(self) -> dict[str, Any]:
        return {"op": self.op, "label": self.label,
                "old": [annot_to_dict(a) for a in self.old],
                "new": [annot_to_dict(a) for a in self.new]}

    def touched_pages(self) -> set[str]:
        return {a.page_id for a in self.old} | {a.page_id for a in self.new}


@dataclass(frozen=True)
class InsertPage(Command):
    op: ClassVar[str] = "insert_page"
    index: int
    page: Page
    label: str = "Insert page"

    def apply(self, doc: Document) -> None:
        doc.insert_page(self.index, self.page)

    def inverse(self) -> "RemovePage":
        return RemovePage(self.index, self.page, label=self.label)

    def to_dict(self) -> dict[str, Any]:
        return {"op": self.op, "label": self.label, "index": self.index,
                "page": page_to_dict(self.page)}

    def touched_pages(self) -> set[str]:
        return {self.page.id}


@dataclass(frozen=True)
class RemovePage(Command):
    op: ClassVar[str] = "remove_page"
    index: int
    page: Page
    label: str = "Delete page"

    def apply(self, doc: Document) -> None:
        if not (0 <= self.index < len(doc.pages)) or doc.pages[self.index] != self.page:
            raise DocumentError("page is not at the expected position")
        if not self.page.inserted:
            raise DocumentError("original PDF pages cannot be deleted")
        doc.remove_page(self.page.id)

    def inverse(self) -> InsertPage:
        return InsertPage(self.index, self.page, label=self.label)

    def to_dict(self) -> dict[str, Any]:
        return {"op": self.op, "label": self.label, "index": self.index,
                "page": page_to_dict(self.page)}

    def touched_pages(self) -> set[str]:
        return {self.page.id}


_DOC_ATTRS = {"pdf_annots_imported": bool, "pdf_sha256": str}


@dataclass(frozen=True)
class SetDocAttr(Command):
    op: ClassVar[str] = "set_attr"
    name: str
    old: Any
    new: Any
    label: str = "Change document"

    def __post_init__(self) -> None:
        typ = _DOC_ATTRS.get(self.name)
        if typ is None or not isinstance(self.old, typ) or not isinstance(self.new, typ):
            raise ValueError(f"bad document attribute change {self.name!r}")

    def apply(self, doc: Document) -> None:
        if getattr(doc, self.name) != self.old:
            raise DocumentError(f"{self.name} is not in the expected state")
        setattr(doc, self.name, self.new)

    def inverse(self) -> "SetDocAttr":
        return SetDocAttr(self.name, self.new, self.old, label=self.label)

    def to_dict(self) -> dict[str, Any]:
        return {"op": self.op, "label": self.label, "name": self.name,
                "old": self.old, "new": self.new}


@dataclass(frozen=True)
class Batch(Command):
    """Several commands applied as one undo step, all-or-nothing."""
    op: ClassVar[str] = "batch"
    commands: tuple[Command, ...]
    label: str = "Edit"

    def apply(self, doc: Document) -> None:
        done: list[Command] = []
        try:
            for c in self.commands:
                c.apply(doc)
                done.append(c)
        except Exception:
            for c in reversed(done):
                c.inverse().apply(doc)
            raise

    def inverse(self) -> "Batch":
        return Batch(tuple(c.inverse() for c in reversed(self.commands)), label=self.label)

    def to_dict(self) -> dict[str, Any]:
        return {"op": self.op, "label": self.label,
                "commands": [c.to_dict() for c in self.commands]}

    def touched_pages(self) -> set[str]:
        out: set[str] = set()
        for c in self.commands:
            out |= c.touched_pages()
        return out


def command_from_dict(d: Any) -> Command:
    if not isinstance(d, dict) or not isinstance(d.get("op"), str):
        raise SchemaError("command must be an object with an 'op'")
    op = d["op"]
    label = d.get("label") if isinstance(d.get("label"), str) else ""
    try:
        if op in ("add", "remove"):
            annots = tuple(annot_from_dict(a) for a in d["annots"])
            z = d.get("z")
            zt = tuple(z) if isinstance(z, list) else None
            if zt is not None and (len(zt) != len(annots) or
                                   not all(v is None or (isinstance(v, int) and not isinstance(v, bool))
                                           for v in zt)):
                raise SchemaError("bad z list")
            cls = AddAnnots if op == "add" else RemoveAnnots
            return cls(annots, zt, label=label or cls.label)
        if op == "update":
            return UpdateAnnots(tuple(annot_from_dict(a) for a in d["old"]),
                                tuple(annot_from_dict(a) for a in d["new"]),
                                label=label or "Edit")
        if op in ("insert_page", "remove_page"):
            idx = d["index"]
            if not isinstance(idx, int) or isinstance(idx, bool):
                raise SchemaError("bad page index")
            cls2 = InsertPage if op == "insert_page" else RemovePage
            return cls2(idx, page_from_dict(d["page"]), label=label or cls2.label)
        if op == "set_attr":
            return SetDocAttr(d["name"], d["old"], d["new"], label=label or "Change document")
        if op == "batch":
            return Batch(tuple(command_from_dict(c) for c in d["commands"]), label=label or "Edit")
    except SchemaError:
        raise
    except (KeyError, TypeError, ValueError) as e:
        raise SchemaError(f"invalid {op} command: {e}") from e
    raise SchemaError(f"unknown command op {op!r}")


class History:
    """Undo/redo stacks. The caller applies the returned command to the
    document (that's what lets the session journal undo/redo like any edit)."""

    def __init__(self, limit: int = 500) -> None:
        self._undo: list[Command] = []
        self._redo: list[Command] = []
        self.limit = limit

    def record(self, cmd: Command) -> None:
        self._undo.append(cmd)
        if len(self._undo) > self.limit:
            del self._undo[0]
        self._redo.clear()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo_label(self) -> str | None:
        return self._undo[-1].label if self._undo else None

    def redo_label(self) -> str | None:
        return self._redo[-1].label if self._redo else None

    def pop_undo(self) -> Command | None:
        """Return the command to apply to undo (already inverted)."""
        if not self._undo:
            return None
        cmd = self._undo.pop()
        self._redo.append(cmd)
        return cmd.inverse()

    def pop_redo(self) -> Command | None:
        if not self._redo:
            return None
        cmd = self._redo.pop()
        self._undo.append(cmd)
        return cmd

    def rollback_undo(self) -> None:
        """Call if applying the command from pop_undo failed."""
        self._undo.append(self._redo.pop())

    def rollback_redo(self) -> None:
        self._redo.append(self._undo.pop())

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()
