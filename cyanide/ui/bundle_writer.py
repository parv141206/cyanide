"""Debounced, asynchronous writing of the single-file ``.cyanide.pdf``."""

from __future__ import annotations

import itertools
import logging
import threading
import time
from typing import Callable

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib  # noqa: E402

from ..pdf import export_worker  # noqa: E402
from ..project import Project  # noqa: E402

log = logging.getLogger(__name__)

DEBOUNCE_MS = 2500     # after the last change…
MAX_DELAY_S = 15.0     # …but never later than this after the first one


class BundleWriter:
    def __init__(self, project: Project, on_result: Callable[[bool, str], None]) -> None:
        self.project = project
        self.on_result = on_result
        self._proc = None
        self._conn = None
        self._ids = itertools.count(1)
        self._job: tuple[int, dict] | None = None
        self._reply: tuple | None = None
        self._done = threading.Event()
        self._timer = 0
        self._first_pending: float | None = None
        self._closed = False

    # ---------------------------------------------------------- scheduling
    def schedule(self) -> None:
        if self._closed or not self.project.bundle_dirty:
            return
        now = time.monotonic()
        if self._first_pending is None:
            self._first_pending = now
        if self._timer:
            GLib.source_remove(self._timer)
        delay = 0 if now - self._first_pending >= MAX_DELAY_S else DEBOUNCE_MS
        self._timer = GLib.timeout_add(delay, self._fire)

    def write_soon(self) -> None:
        """Write now-ish (e.g. the window lost focus)."""
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._fire()

    def _fire(self) -> bool:
        self._timer = 0
        if self._closed or not self.project.bundle_dirty:
            self._first_pending = None
            return False
        if self._job is not None:  # one at a time; re-check when it finishes
            return False
        self._first_pending = None
        self._ensure_worker()
        job_id = next(self._ids)
        job = self.project.bundle_job()
        self._job = (job_id, job)
        self._done.clear()
        try:
            self._conn.send((job_id, job))
        except OSError as e:
            self._job = None
            self._restart()
            self.on_result(False, str(e))
        return False

    # -------------------------------------------------------------- worker
    def _ensure_worker(self) -> None:
        if self._proc is not None and self._proc.is_alive():
            return
        self._proc, self._conn = export_worker.start()
        threading.Thread(target=self._reader, args=(self._conn,), daemon=True,
                         name="cyanide-bundle-reader").start()

    def _restart(self) -> None:
        try:
            if self._conn is not None:
                self._conn.close()
        except OSError:
            pass
        self._proc = self._conn = None

    def _reader(self, conn) -> None:
        try:
            while True:
                msg = conn.recv()
                self._reply = msg
                self._done.set()
                GLib.idle_add(self._handle_reply)
        except (EOFError, OSError):
            if self._job is not None:
                self._reply = ("error", self._job[0], "bundle writer stopped unexpectedly")
                self._done.set()
                GLib.idle_add(self._handle_reply)

    def _handle_reply(self) -> bool:
        reply, self._reply = self._reply, None
        if reply is None or self._job is None or reply[1] != self._job[0]:
            return False
        _, job = self._job
        self._job = None
        if reply[0] == "ok":
            self.project.bundle_written(job)
            self.on_result(True, "")
        else:
            log.error("writing %s failed: %s", job["out"], reply[2])
            self.on_result(False, reply[2])
            if self._proc is not None and not self._proc.is_alive():
                self._restart()
        if self.project.bundle_dirty and not self._closed:
            self.schedule()
        return False

    # ------------------------------------------------------------- closing
    def finish(self, timeout: float = 120.0) -> None:
        """Wait for an in-flight write (called before the final synchronous write)."""
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._job is not None:
            self._done.wait(timeout)
            self._handle_reply()

    def shutdown(self) -> None:
        self._closed = True
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._conn is not None:
            try:
                self._conn.send(("quit",))
            except OSError:
                pass
        if self._proc is not None:
            self._proc.join(timeout=2)
            if self._proc.is_alive():
                self._proc.terminate()
        self._restart()
