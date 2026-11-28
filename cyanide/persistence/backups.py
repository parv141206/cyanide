"""Rotating sidecar backups: ``backups/backup-<n>-seq<seq>.json``.

``n`` increases monotonically, so ordering never depends on the wall clock.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from ..model.document import Document
from . import sidecar
from .atomic import atomic_write

KEEP = 10
_NAME = re.compile(r"^backup-(\d+)-seq(\d+)\.json$")


@dataclass
class Backup:
    path: Path
    counter: int
    seq: int

    @property
    def mtime(self) -> float:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return 0.0


def list_backups(directory: Path) -> list[Backup]:
    """Newest first."""
    out: list[Backup] = []
    if not directory.is_dir():
        return out
    for p in directory.iterdir():
        m = _NAME.match(p.name)
        if m and p.is_file():
            out.append(Backup(p, int(m.group(1)), int(m.group(2))))
    out.sort(key=lambda b: b.counter, reverse=True)
    return out


def write_backup(directory: Path, data: bytes, seq: int, keep: int = KEEP) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    existing = list_backups(directory)
    n = (existing[0].counter + 1) if existing else 1
    path = directory / f"backup-{n:06d}-seq{seq}.json"
    atomic_write(path, data)
    for old in list_backups(directory)[keep:]:
        try:
            old.path.unlink()
        except OSError:
            pass
    return path


def newest_valid(directory: Path) -> tuple[Backup, Document] | None:
    for b in list_backups(directory):
        try:
            return b, sidecar.read(b.path)
        except sidecar.SidecarError:
            continue
    return None


def valid_backups(directory: Path) -> list[tuple[Backup, Document]]:
    out = []
    for b in list_backups(directory):
        try:
            out.append((b, sidecar.read(b.path)))
        except sidecar.SidecarError:
            continue
    return out


def age_text(b: Backup) -> str:
    secs = max(0, time.time() - b.mtime)
    if secs < 90:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)} minutes ago"
    if secs < 86400 * 2:
        return f"{int(secs // 3600)} hours ago"
    return f"{int(secs // 86400)} days ago"
