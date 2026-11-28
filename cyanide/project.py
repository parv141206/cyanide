"""Opening a document in either storage mode. No GTK.

**Sidecar mode** — ``paper.pdf`` + ``paper.pdf.annot.json`` + ``paper.pdf.annot/``.

**Single-file mode** — ``paper.cyanide.pdf``: a normal annotated PDF (real
annotations every viewer shows) that also embeds the Cyanide project, so
reopening it restores everything editable.

In single-file mode the live working state is a private *workdir* under
``~/.local/share/cyanide/bundles/`` with exactly the sidecar machinery
(journal, atomic sidecar, 10 backups) around a clean ``base.pdf``. The
bundle file is regenerated atomically from it (debounced, and on close).
``bundle_state.json`` remembers the checksum of the data we last embedded:

* bundle unchanged since we wrote it → the workdir is authoritative (it may
  hold newer, not-yet-bundled changes, e.g. after a crash);
* bundle changed elsewhere (another machine, a copy) → the bundle wins and
  the old workdir is archived, never deleted.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from .model.document import Document, Page
from .model.schema import document_from_dict, document_to_dict
from .pdf import bundle as bundle_mod
from .pdf import export
from .pdf.info import PdfInfo, read_info
from .persistence import sidecar
from .persistence.atomic import atomic_copy, atomic_write
from .persistence.journal import read_journal
from .persistence.paths import ProjectPaths, data_home, resolve
from .persistence.store import ProjectLocked, Session, _acquire_lock, _release_lock

SIDECAR = "sidecar"
BUNDLE = "bundle"
BUNDLE_SUFFIX = ".cyanide.pdf"


class BundleDamaged(Exception):
    """The file is a Cyanide bundle but its embedded data is unusable and no
    working copy exists."""


@dataclass
class Project:
    mode: str
    session: Session
    path: Path                 # what identifies this document (bundle path or the PDF)
    render_path: Path          # the PDF pages are rendered from
    info: PdfInfo
    source_pdf: Path | None = None   # the plain PDF the user opened, if any
    workdir: Path | None = None
    notes: list[str] = field(default_factory=list)
    _bundle_seq: int = 0

    # ------------------------------------------------------------- open
    @classmethod
    def open(cls, path: Path | str, **kw) -> "Project":
        p = cls._open(path, **kw)
        try:
            p.import_pdf_annotations()
        except Exception:  # noqa: BLE001 — importing is a nicety; never block opening
            import logging
            logging.getLogger(__name__).exception("importing PDF annotations failed")
        return p

    def import_pdf_annotations(self) -> int:
        """Once per document: bring the PDF's own highlights/ink/shapes/text into
        the model (editable, exported without duplicates). Not undoable."""
        doc = self.session.doc
        if doc.pdf_annots_imported:
            return 0
        from .model.commands import AddAnnots, Batch, SetDocAttr
        from .pdf.import_annots import import_annotations
        ids = {p.source_index: p.id for p in doc.pages if p.source_index is not None}
        found = import_annotations(self.render_path, ids)
        in_sync = not self.bundle_dirty
        self.session.execute(Batch((AddAnnots(tuple(found)),
                                    SetDocAttr("pdf_annots_imported", False, True)),
                                   label="Import annotations"), record=False)
        if in_sync:
            # Bookkeeping, not an edit: don't create/rewrite the single-file PDF
            # just because something was opened. The next real change will.
            self._bundle_seq = doc.seq
            if self.mode == BUNDLE and self.workdir is not None and not self.path.exists():
                _write_state(self.workdir, {"checksum": "", "seq": doc.seq,
                                            "written": False, "path": str(self.path)})
        if found:
            self.notes.append(f"Imported {len(found)} existing annotation"
                              f"{'s' if len(found) != 1 else ''} — they’re editable now")
        return len(found)

    @classmethod
    def _open(cls, path: Path | str, *, default_mode: str = BUNDLE, home: Path | None = None,
             recover_from: Path | None = None, start_fresh: bool = False,
             backup_interval: float = 30.0, plain: bool = False) -> "Project":
        """``plain=True`` ignores embedded Cyanide data (open a damaged bundle as a
        normal PDF, in sidecar mode)."""
        path = Path(path).expanduser().resolve()
        kw = dict(home=home, recover_from=recover_from, start_fresh=start_fresh,
                  backup_interval=backup_interval)
        if plain:
            return cls._open_sidecar(path, **kw)
        env = bundle_mod.read_envelope(path)
        if env is not None:
            return cls._open_bundle(path, env, **kw)

        local = resolve(path, home)
        if (local.sidecar.exists() or local.local_sidecar.exists()
                or (local.folder / "backups").exists()):
            return cls._open_sidecar(path, **kw)

        target = bundle_target(path, home)
        if target.exists():
            env = bundle_mod.read_envelope(target)
            if env is not None:
                p = cls._open_bundle(target, env, **kw)
                p.source_pdf = path
                p.notes.append(f"Opened your annotated copy, {target.name}")
                return p
        if default_mode == SIDECAR:
            return cls._open_sidecar(path, **kw)
        return cls._open_new_bundle(path, target, **kw)

    @classmethod
    def _open_sidecar(cls, pdf: Path, **kw) -> "Project":
        info = read_info(pdf)
        session = Session.open(pdf, info.page_count, **kw)
        return cls(SIDECAR, session, pdf, pdf, info, source_pdf=pdf)

    @classmethod
    def _open_new_bundle(cls, pdf: Path, target: Path, *, home, **kw) -> "Project":
        workdir = workdir_for(target, home)
        state = _read_state(workdir)
        resumed = False
        if (workdir / "project.json").exists():
            if state is None or _unbundled(workdir, state):
                resumed = True  # e.g. crashed before the PDF was first written
            elif state.get("written", True):  # written, then removed on purpose
                _check_unlocked(workdir)
                _archive(workdir)
            # else: opened before but never needed writing — reuse as is
        if not (workdir / "project.json").exists():
            workdir.mkdir(parents=True, exist_ok=True)
            (workdir / "files").mkdir(exist_ok=True)
            atomic_copy(pdf, workdir / "base.pdf")
        info = read_info(workdir / "base.pdf")
        session = Session.open(workdir / "base.pdf", info.page_count,
                               paths=workdir_paths(workdir), **kw)
        if session.report.created_new:
            session.doc.pdf_filename = pdf.name
        p = cls(BUNDLE, session, target, workdir / "base.pdf", info, source_pdf=pdf,
                workdir=workdir)
        # Nothing is written until there's a change: just reading leaves no file behind.
        p._bundle_seq = state["seq"] if (resumed and state) else (0 if resumed else session.doc.seq)
        if p.bundle_dirty:
            p.notes.append("Recovered annotations that hadn't been saved into the PDF yet")
        return p

    @classmethod
    def _open_bundle(cls, bundle_path: Path, env: bytes, *, home, **kw) -> "Project":
        workdir = workdir_for(bundle_path, home)
        state = _read_state(workdir)
        checksum = hashlib.sha256(env).hexdigest()
        have_workdir = (workdir / "project.json").exists() or (workdir / "files" / "backups").exists()
        use_workdir = have_workdir and state is not None and state.get("checksum") == checksum
        notes: list[str] = []
        embedded: Document | None = None
        if not use_workdir:
            try:
                embedded = sidecar.decode(env)
            except sidecar.SidecarError as e:
                if have_workdir:
                    use_workdir = True
                    notes.append("The data inside the PDF was damaged; used Cyanide's recovery copy")
                else:
                    raise BundleDamaged(f"{bundle_path.name}: {e}") from e
        if not use_workdir:
            assert embedded is not None
            if workdir.exists():
                _check_unlocked(workdir)
                archived = _archive(workdir)
                if state is not None and have_workdir:
                    notes.append(f"This file was changed elsewhere; the previous local copy "
                                 f"was kept in {archived.name}")
            workdir.mkdir(parents=True)
            (workdir / "files").mkdir()
            bundle_mod.reconstruct_base(bundle_path, embedded, workdir / "base.pdf")
            bundle_mod.extract_images(bundle_path, workdir / "files" / "images")
            embedded.pdf_sha256 = _sha256(workdir / "base.pdf")
            atomic_write(workdir / "project.json", sidecar.encode(embedded))
            state = {"checksum": checksum, "seq": embedded.seq, "path": str(bundle_path)}
            _write_state(workdir, state)
        info = read_info(workdir / "base.pdf")
        session = Session.open(workdir / "base.pdf", info.page_count,
                               paths=workdir_paths(workdir), **kw)
        p = cls(BUNDLE, session, bundle_path, workdir / "base.pdf", info, workdir=workdir,
                notes=notes)
        # a damaged embedded copy is rewritten from the good local one
        in_sync = state is not None and state.get("checksum") == checksum
        p._bundle_seq = state["seq"] if in_sync else -1
        return p

    # ------------------------------------------------------------ bundle
    @property
    def bundle_dirty(self) -> bool:
        return self.mode == BUNDLE and self._bundle_seq != self.session.doc.seq

    def bundle_job(self) -> dict:
        """Everything a worker process needs to write the bundle (a snapshot)."""
        doc = self.session.doc
        embed = sidecar.encode(normalized_for_bundle(doc, self.info.page_count))
        return {
            "doc": sidecar.encode(doc),
            "embed": embed,
            "base": str(self.render_path),
            "images": str(self.session.paths.images),
            "out": str(self.path),
            "seq": doc.seq,
            "checksum": hashlib.sha256(embed).hexdigest(),
        }

    def export_job(self, out: Path | str, mode: str) -> dict:
        """A snapshot job for Export (annotated or flattened) to ``out``."""
        job = self.bundle_job()
        job.update(out=str(out), mode=mode)
        return job

    def bundle_written(self, job: dict) -> None:
        assert self.workdir is not None
        _write_state(self.workdir, {"checksum": job["checksum"], "seq": job["seq"],
                                    "path": job["out"]})
        self._bundle_seq = job["seq"]

    def write_bundle(self) -> bool:
        """Synchronous bundle write (tests, close). Returns True if written."""
        if not self.bundle_dirty:
            return False
        job = self.bundle_job()
        run_bundle_job(job)
        self.bundle_written(job)
        return True

    def close(self) -> None:
        try:
            self.session.save()
            if self.mode == BUNDLE:
                self.write_bundle()
        finally:
            self.session.close()


# --------------------------------------------------------------- helpers

def run_bundle_job(job: dict) -> None:
    """Build and atomically write a PDF from a snapshot. ``job["mode"]`` is
    "bundle" (default), "annotated" or "flattened". Runs in a worker process."""
    doc = sidecar.decode(job["doc"])
    images = Path(job["images"])
    mode = job.get("mode", "bundle")
    export.write(doc, job["base"], lambda ref: images / ref, job["out"], mode=mode,
                 embed=job["embed"] if mode == "bundle" else None)


def normalized_for_bundle(doc: Document, base_pages: int) -> Document:
    """The document as stored *inside* a bundle: source indices renumbered to
    the bundle's own page order (so the base can be rebuilt from the bundle
    alone) and links to the workdir's PDF objects dropped."""
    d = document_to_dict(doc)
    pages = []
    k = 0
    for p in doc.pages:
        if p.source_index is not None and p.source_index < base_pages:
            pages.append({"id": p.id, "source_index": k})
            k += 1
        elif p.source_index is not None:  # page missing from the base: keep as blank
            pages.append({"id": p.id, "source_index": None, "width": 595.0,
                          "height": 842.0, "background": "plain"})
        else:
            pages.append({"id": p.id, "source_index": None, "width": p.width,
                          "height": p.height, "background": p.background})
    d["pages"] = pages
    for a in d["annotations"]:
        a.pop("source_xref", None)
    out = document_from_dict(d)
    # A base rebuilt from the bundle holds only annotations *other* apps added
    # to it (ours are stripped) — import those next time it's opened.
    out.pdf_annots_imported = False
    return out


def bundle_target(pdf: Path, home: Path | None = None) -> Path:
    name = pdf.name[:-4] if pdf.name.lower().endswith(".pdf") else pdf.name
    target = pdf.with_name(name + BUNDLE_SUFFIX)
    if os.access(pdf.parent, os.W_OK | os.X_OK):
        return target
    return (home or data_home()) / "files" / target.name


def workdir_for(bundle_path: Path, home: Path | None = None) -> Path:
    key = hashlib.sha256(str(bundle_path.resolve()).encode()).hexdigest()[:16]
    return (home or data_home()) / "bundles" / f"{key}-{bundle_path.name}"


def workdir_paths(workdir: Path) -> ProjectPaths:
    return ProjectPaths(pdf=workdir / "base.pdf", sidecar=workdir / "project.json",
                        folder=workdir / "files", fallback=False,
                        local_sidecar=workdir / "project.json")


def _sha256(path: Path) -> str:
    from .persistence.store import file_sha256
    return file_sha256(path)


def _read_state(workdir: Path) -> dict | None:
    try:
        s = json.loads((workdir / "bundle_state.json").read_text("utf-8"))
        if isinstance(s, dict) and isinstance(s.get("seq"), int) and isinstance(
                s.get("checksum"), str):  # "" = never written
            return s
    except (OSError, ValueError):
        pass
    return None


def _write_state(workdir: Path, state: dict) -> None:
    atomic_write(workdir / "bundle_state.json", json.dumps(state).encode("utf-8"))


def _unbundled(workdir: Path, state: dict) -> bool:
    """Does the workdir hold changes newer than the last bundle write?"""
    try:
        seq = sidecar.read(workdir / "project.json").seq
    except sidecar.SidecarError:
        return True  # can't tell — keep it (Session will offer recovery)
    j = read_journal(workdir / "files" / "journal.jsonl").entries
    if j:
        seq = max(seq, j[-1].seq)
    return seq > state["seq"]


def _check_unlocked(workdir: Path) -> None:
    lock = workdir / "files" / ".lock"
    if lock.exists():
        fd = _acquire_lock(lock)  # raises ProjectLocked
        _release_lock(fd)


def _archive(workdir: Path) -> Path:
    dest = workdir.with_name(f"{workdir.name}.archived-{time.strftime('%Y%m%d-%H%M%S')}")
    i = 1
    while dest.exists():
        dest = workdir.with_name(f"{workdir.name}.archived-{time.strftime('%Y%m%d-%H%M%S')}-{i}")
        i += 1
    os.replace(workdir, dest)
    return dest


__all__ = ["Project", "BundleDamaged", "ProjectLocked", "SIDECAR", "BUNDLE", "Page"]
