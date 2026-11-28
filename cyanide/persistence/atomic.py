"""Crash-safe file writes.

``atomic_write`` writes to a temp file *in the same directory*, fsyncs it,
``os.replace``s it over the target and fsyncs the directory. A reader either
sees the complete old file or the complete new file, never a mix.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Callable

TMP_PREFIX = ".cyanide-tmp-"

# Test hook: called with a stage name ("written", "synced", "replaced").
# Tests set this to raise and simulate a crash at that exact point.
fault_hook: Callable[[str], None] | None = None


def _fault(stage: str) -> None:
    if fault_hook is not None:
        fault_hook(stage)


def fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write(path: Path | str, data: bytes, mode: int = 0o644) -> None:
    path = Path(path)
    directory = path.parent
    fd, tmp = tempfile.mkstemp(prefix=TMP_PREFIX + path.name + ".", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            view = memoryview(data)
            # write in chunks so a fault after a partial write is realistic
            half = len(view) // 2
            f.write(view[:half])
            _fault("partial")
            f.write(view[half:])
            f.flush()
            _fault("written")
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        _fault("synced")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fault("replaced")
    fsync_dir(directory)


def cleanup_temp_files(directory: Path | str) -> int:
    """Remove temp files left behind by a crash. Returns how many were removed."""
    n = 0
    directory = Path(directory)
    if not directory.is_dir():
        return 0
    for p in directory.iterdir():
        if p.name.startswith(TMP_PREFIX) and p.is_file():
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
    return n


def atomic_copy(src: Path | str, dst: Path | str) -> None:
    """Copy a (possibly large) file crash-safely without loading it into memory."""
    import shutil
    dst = Path(dst)
    fd, tmp = tempfile.mkstemp(prefix=TMP_PREFIX + dst.name + ".", dir=dst.parent)
    try:
        with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
            shutil.copyfileobj(inp, out, 1 << 20)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    fsync_dir(dst.parent)
