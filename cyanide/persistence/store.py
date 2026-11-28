"""Session: the single owner of a document while it is open.

It applies commands (journaling each one before returning), keeps undo/redo,
and saves the sidecar atomically. The UI only needs to call ``execute``,
``undo``/``redo`` and ``save`` (debounced) — durability is handled here.

Durability invariants
---------------------
* The original PDF is only ever opened for reading.
* Each change is fsynced to the journal before ``execute`` returns.
* The sidecar is replaced atomically; a backup copy is written at most every
  ``backup_interval`` seconds (and on close). The journal is only cleared
  right after a backup, so *backup + journal* always reproduces the latest
  state, even if the main sidecar is later damaged.
* A corrupt or missing-but-backed-up sidecar never silently becomes a fresh
  project: :class:`SidecarDamaged` is raised and the caller decides.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..model.commands import Command, History, SetDocAttr, command_from_dict
from ..model.document import Document, DocumentError
from ..model.schema import SchemaError
from . import backups as backups_mod
from . import sidecar
from .atomic import atomic_write, cleanup_temp_files
from .journal import Journal, read_journal
from .paths import ProjectPaths, resolve


class ProjectLocked(Exception):
    """Another Cyanide window/process already has this PDF open."""


class SaveError(Exception):
    pass


@dataclass
class SidecarDamaged(Exception):
    """The sidecar is unreadable (or missing while backups exist)."""
    paths: ProjectPaths
    reason: str
    backups: list[tuple[backups_mod.Backup, Document]]

    def __str__(self) -> str:
        return f"{self.paths.sidecar}: {self.reason}"


@dataclass
class LoadReport:
    created_new: bool = False
    restored_from_backup: Path | None = None
    started_fresh_after_damage: Path | None = None  # where the damaged file was moved
    journal_replayed: int = 0
    journal_problem: str | None = None
    pdf_changed: bool = False
    temp_files_cleaned: int = 0
    notes: list[str] = field(default_factory=list)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _image_ext(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    raise ValueError("only PNG and JPEG images are supported")


class Session:
    def __init__(self, paths: ProjectPaths, doc: Document, report: LoadReport, lock_fd: int,
                 pdf_sha256: str, backup_interval: float) -> None:
        self.paths = paths
        self.doc = doc
        self.report = report
        self.history = History()
        self.pdf_sha256 = pdf_sha256
        self.backup_interval = backup_interval
        self.listeners: list[Callable[[Command], None]] = []
        self.dirty = False
        self.last_save_error: Exception | None = None
        self._lock_fd: int | None = lock_fd
        self._journal = Journal(paths.journal)
        self._last_backup: float | None = None  # monotonic time
        self._saved_seq = doc.seq
        self._closed = False

    # ------------------------------------------------------------------ open
    @classmethod
    def open(cls, pdf_path: Path | str, page_count: int, *,
             recover_from: Path | None = None, start_fresh: bool = False,
             home: Path | None = None, backup_interval: float = 30.0,
             paths: ProjectPaths | None = None) -> "Session":
        """Open (or create) the project for ``pdf_path``.

        Raises :class:`SidecarDamaged` if the sidecar can't be trusted; call
        again with ``recover_from=<backup path>`` or ``start_fresh=True``.
        """
        paths = paths or resolve(pdf_path, home)
        paths.folder.mkdir(parents=True, exist_ok=True)
        lock_fd = _acquire_lock(paths.lock)
        try:
            report = LoadReport()
            report.temp_files_cleaned = (
                cleanup_temp_files(paths.folder)
                + _cleanup_sidecar_temps(paths.sidecar)
                + cleanup_temp_files(paths.backups) + cleanup_temp_files(paths.images))
            pdf_sha = file_sha256(paths.pdf)
            doc = cls._load_document(paths, pdf_sha, page_count, report,
                                     recover_from, start_fresh)
            session = cls(paths, doc, report, lock_fd, pdf_sha, backup_interval)
        except BaseException:
            _release_lock(lock_fd)
            raise
        session._replay_journal()
        session._journal.open()
        report.pdf_changed = doc.pdf_sha256 != pdf_sha
        if report.pdf_changed:
            report.notes.append("The PDF changed since these annotations were made.")
        if (report.created_new or report.journal_replayed or report.restored_from_backup
                or report.started_fresh_after_damage):
            session.dirty = True
            try:
                session.save(force_backup=True)
            except SaveError as e:  # keep going; the journal still has everything
                report.notes.append(f"Could not save yet: {e}")
        return session

    @staticmethod
    def _load_document(paths: ProjectPaths, pdf_sha: str, page_count: int, report: LoadReport,
                       recover_from: Path | None, start_fresh: bool) -> Document:
        def fresh() -> Document:
            report.created_new = True
            return Document.new(pdf_sha, paths.pdf.name, page_count)

        if recover_from is not None:
            doc = sidecar.read(Path(recover_from))  # raises SidecarError if bad
            report.restored_from_backup = Path(recover_from)
            if paths.sidecar.exists():
                _preserve_damaged(paths.sidecar)
            return doc

        source = paths.sidecar
        if paths.fallback and not source.exists() and paths.local_sidecar.exists():
            source = paths.local_sidecar  # read-only folder: seed from the copy next to the PDF
            report.notes.append("Folder is read-only; annotations are stored in your data folder.")

        if start_fresh:
            if source.exists() and source == paths.sidecar:
                report.started_fresh_after_damage = _preserve_damaged(paths.sidecar)
            # the old journal belongs to the old document; never replay it here
            if paths.journal.exists():
                os.replace(paths.journal,
                           paths.folder / f"journal-unreplayed-{int(time.time())}.jsonl")
            return fresh()

        if source.exists():
            try:
                return sidecar.read(source)
            except sidecar.SidecarError as e:
                raise SidecarDamaged(paths, str(e),
                                     backups_mod.valid_backups(paths.backups)) from e

        valid = backups_mod.valid_backups(paths.backups)
        if valid:
            raise SidecarDamaged(paths, "the annotation file is missing but backups exist", valid)
        return fresh()

    def _replay_journal(self) -> None:
        contents = read_journal(self.paths.journal)
        if contents.bad_lines:
            self.report.notes.append("Ignored an incomplete journal entry from a crash.")
        pending = [e for e in contents.entries if e.seq > self.doc.seq]
        if not pending:
            return
        if pending[0].seq != self.doc.seq + 1:
            self.report.journal_problem = (
                f"journal starts at change {pending[0].seq} but the file is at {self.doc.seq}")
            self._archive_journal()
            return
        for entry in pending:
            if entry.seq != self.doc.seq + 1:
                self.report.journal_problem = "journal has a gap"
                break
            try:
                cmd = command_from_dict(entry.cmd)
                cmd.apply(self.doc)
            except (SchemaError, DocumentError) as e:
                self.report.journal_problem = f"could not replay change {entry.seq}: {e}"
                break
            self.doc.seq = entry.seq
            self.report.journal_replayed += 1
        if self.report.journal_problem:
            self._archive_journal()

    def _archive_journal(self) -> None:
        """Keep an unusable journal around for forensics instead of deleting it."""
        if self.paths.journal.exists():
            dest = self.paths.folder / f"journal-unreplayed-{int(time.time())}.jsonl"
            os.replace(self.paths.journal, dest)
            self.report.notes.append(f"Unreplayable journal kept as {dest.name}.")

    # ------------------------------------------------------------- editing
    def execute(self, cmd: Command, *, record: bool = True) -> None:
        """Apply ``cmd``; raises DocumentError (document untouched) if it doesn't fit."""
        self._apply(cmd)
        if record:
            self.history.record(cmd)

    def undo(self) -> Command | None:
        cmd = self.history.pop_undo()
        if cmd is None:
            return None
        try:
            self._apply(cmd)
        except DocumentError:
            self.history.rollback_undo()
            raise
        return cmd

    def redo(self) -> Command | None:
        cmd = self.history.pop_redo()
        if cmd is None:
            return None
        try:
            self._apply(cmd)
        except DocumentError:
            self.history.rollback_redo()
            raise
        return cmd

    def _apply(self, cmd: Command) -> None:
        if self._closed:
            raise RuntimeError("session is closed")
        cmd.apply(self.doc)
        self.doc.seq += 1
        self.dirty = True
        try:
            self._journal.append(self.doc.seq, cmd)
        except OSError as e:  # e.g. disk full: keep the edit, surface the error
            self.last_save_error = e
        for listener in list(self.listeners):
            listener(cmd)

    def accept_pdf_change(self) -> None:
        """User confirmed the PDF changed on purpose: adopt its new hash."""
        if self.doc.pdf_sha256 != self.pdf_sha256:
            self.execute(SetDocAttr("pdf_sha256", self.doc.pdf_sha256, self.pdf_sha256,
                                    label="Accept changed PDF"), record=False)
            self.report.pdf_changed = False

    # -------------------------------------------------------------- images
    def add_image(self, data: bytes) -> str:
        """Store image bytes content-addressed; returns the ``image_ref``.
        The file is durable before this returns, so a sidecar can reference it."""
        ext = _image_ext(data)
        ref = f"{hashlib.sha256(data).hexdigest()}.{ext}"
        path = self.paths.images / ref
        if not (path.exists() and path.stat().st_size == len(data)):
            self.paths.images.mkdir(parents=True, exist_ok=True)
            atomic_write(path, data)
        return ref

    def image_path(self, ref: str) -> Path:
        return self.paths.images / ref

    # ---------------------------------------------------------------- save
    def save(self, *, force_backup: bool = False) -> bool:
        """Atomically write the sidecar if there are unsaved changes.
        Returns True if something was written. Raises SaveError."""
        if self._closed:
            return False
        if not self.dirty and not force_backup:
            return False
        try:
            data = sidecar.encode(self.doc)
            if self.dirty or not self.paths.sidecar.exists():
                atomic_write(self.paths.sidecar, data)
            self._saved_seq = self.doc.seq
            self.dirty = False
            now = time.monotonic()
            if (force_backup or self._last_backup is None
                    or now - self._last_backup >= self.backup_interval):
                # don't rotate good history out with identical copies
                if not self._newest_backup_matches():
                    backups_mod.write_backup(self.paths.backups, data, self.doc.seq)
                self._last_backup = now
                # everything in the journal is now inside a backup
                self._journal.reset()
        except Exception as e:
            self.last_save_error = e
            raise SaveError(str(e)) from e
        self.last_save_error = None
        return True

    def _newest_backup_matches(self) -> bool:
        from ..model.schema import document_to_dict
        newest = backups_mod.list_backups(self.paths.backups)
        if not newest or newest[0].seq != self.doc.seq:
            return False
        try:
            return document_to_dict(sidecar.read(newest[0].path)) == document_to_dict(self.doc)
        except sidecar.SidecarError:
            return False

    @property
    def saved_seq(self) -> int:
        return self._saved_seq

    def close(self) -> None:
        if self._closed:
            return
        try:
            self.save(force_backup=True)
        finally:
            self._closed = True
            self._journal.close()
            if self._lock_fd is not None:
                _release_lock(self._lock_fd)
                self._lock_fd = None

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ----------------------------------------------------------------- helpers

def _acquire_lock(path: Path) -> int:
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise ProjectLocked(f"{path.parent} is already open in another window") from None
    return fd


def _release_lock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _cleanup_sidecar_temps(sidecar_path: Path) -> int:
    from .atomic import TMP_PREFIX
    n = 0
    prefix = TMP_PREFIX + sidecar_path.name + "."
    if not sidecar_path.parent.is_dir():
        return 0
    for p in sidecar_path.parent.iterdir():
        if p.name.startswith(prefix):
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
    return n


def _preserve_damaged(path: Path) -> Path:
    """Move a damaged sidecar aside (never delete user data)."""
    dest = path.with_name(f"{path.name}.damaged-{time.strftime('%Y%m%d-%H%M%S')}")
    i = 1
    while dest.exists():
        dest = path.with_name(f"{path.name}.damaged-{time.strftime('%Y%m%d-%H%M%S')}-{i}")
        i += 1
    os.replace(path, dest)
    return dest
