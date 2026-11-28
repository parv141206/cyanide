"""Where a PDF's project files live.

Normally next to the PDF::

    paper.pdf
    paper.pdf.annot.json        # the sidecar (source of truth)
    paper.pdf.annot/
        images/<sha256>.png     # pasted images, content-addressed
        backups/backup-*.json   # last 10 sidecar versions
        journal.jsonl           # crash journal
        .lock

If the PDF's folder is not writable, the same layout lives under
``~/.local/share/cyanide/projects/<hash-of-pdf-path>-<name>/``.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path


def data_home() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "cyanide"


@dataclass(frozen=True)
class ProjectPaths:
    pdf: Path
    sidecar: Path
    folder: Path
    fallback: bool
    # sidecar next to the PDF we may read from when running in fallback mode
    local_sidecar: Path

    @property
    def images(self) -> Path:
        return self.folder / "images"

    @property
    def backups(self) -> Path:
        return self.folder / "backups"

    @property
    def journal(self) -> Path:
        return self.folder / "journal.jsonl"

    @property
    def lock(self) -> Path:
        return self.folder / ".lock"


def _writable(directory: Path, sidecar: Path) -> bool:
    if not os.access(directory, os.W_OK | os.X_OK):
        return False
    if sidecar.exists() and not os.access(sidecar, os.W_OK):
        return False
    return True


def resolve(pdf: Path | str, home: Path | None = None) -> ProjectPaths:
    pdf = Path(pdf).expanduser().resolve()
    local_sidecar = pdf.with_name(pdf.name + ".annot.json")
    local_folder = pdf.with_name(pdf.name + ".annot")
    if _writable(pdf.parent, local_sidecar) and (
            not local_folder.exists() or os.access(local_folder, os.W_OK | os.X_OK)):
        return ProjectPaths(pdf, local_sidecar, local_folder, False, local_sidecar)
    key = hashlib.sha256(str(pdf).encode()).hexdigest()[:16]
    base = (home or data_home()) / "projects" / f"{key}-{pdf.name}"
    return ProjectPaths(pdf, base / (pdf.name + ".annot.json"), base / "files", True, local_sidecar)
