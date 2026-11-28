"""Append-only crash journal.

Every applied command is appended as one JSON line and fsynced *before* the
change is considered done:

    {"seq": 42, "crc": 1234567890, "cmd": {...}}

``seq`` is the document sequence number *after* applying the command. On the
next start, entries newer than the sidecar's ``seq`` are replayed. A torn last
line (crash while appending) fails its CRC and is ignored.
"""

from __future__ import annotations

import json
import os
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..model.commands import Command
from .atomic import atomic_write


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _crc(seq: int, cmd: dict) -> int:
    return zlib.crc32(str(seq).encode() + b":" + _canonical(cmd))


@dataclass
class JournalEntry:
    seq: int
    cmd: dict


@dataclass
class JournalContents:
    entries: list[JournalEntry]
    bad_lines: int  # lines that failed to parse / checksum (normally 0 or a torn tail)


def read_journal(path: Path) -> JournalContents:
    entries: list[JournalEntry] = []
    bad = 0
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return JournalContents([], 0)
    for line in raw.split(b"\n"):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            seq, cmd, crc = obj["seq"], obj["cmd"], obj["crc"]
            if not isinstance(seq, int) or not isinstance(cmd, dict) or _crc(seq, cmd) != crc:
                raise ValueError("crc")
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            bad += 1
            # Anything after a bad line is untrustworthy ordering-wise.
            break
        entries.append(JournalEntry(seq, cmd))
    return JournalContents(entries, bad)


class Journal:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._f = None

    def open(self) -> None:
        """Open for appending; repairs a torn tail first so new entries are
        never glued onto a partial line."""
        contents = read_journal(self.path)
        if contents.bad_lines:
            self._rewrite(contents.entries)
        self._f = open(self.path, "ab")

    def _rewrite(self, entries: list[JournalEntry]) -> None:
        data = b"".join(self._line(e.seq, e.cmd) for e in entries)
        atomic_write(self.path, data, mode=0o600)

    @staticmethod
    def _line(seq: int, cmd: dict) -> bytes:
        return _canonical({"seq": seq, "crc": _crc(seq, cmd), "cmd": cmd}) + b"\n"

    def append(self, seq: int, cmd: Command) -> None:
        if self._f is None:
            self.open()
        assert self._f is not None
        self._f.write(self._line(seq, cmd.to_dict()))
        self._f.flush()
        os.fdatasync(self._f.fileno())

    def reset(self) -> None:
        """Empty the journal (after its contents are safely in a backup)."""
        self.close()
        atomic_write(self.path, b"", mode=0o600)
        self._f = open(self.path, "ab")

    def close(self) -> None:
        if self._f is not None:
            try:
                self._f.close()
            finally:
                self._f = None
