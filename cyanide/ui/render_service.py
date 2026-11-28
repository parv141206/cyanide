"""Asynchronous page rendering with a texture cache.

Rendering happens in worker *processes* (see ``pdf.render_worker``); a small
reader thread per worker waits for results and hands them to the GTK main
loop. All bookkeeping happens on the main thread.
"""

from __future__ import annotations

import itertools
import logging
import threading
from multiprocessing import shared_memory
from collections import OrderedDict
from dataclasses import dataclass

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, GObject  # noqa: E402

from ..pdf import render_worker  # noqa: E402

log = logging.getLogger(__name__)

CACHE_BUDGET = 400 * 1024 * 1024  # bytes of pixels
MAX_FAILURES = 3
MAX_RESTARTS = 6


@dataclass
class _Worker:
    proc: object
    conn: object
    busy: tuple[int, int, float] | None = None  # (req_id, index, scale)
    alive: bool = True


class RenderService(GObject.Object):
    __gsignals__ = {
        "page-rendered": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "page-failed": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self, pdf_path: str, workers: int = 3,
                 hide_types: frozenset[str] = frozenset()) -> None:
        super().__init__()
        self.pdf_path = pdf_path
        self.hide_types = tuple(sorted(hide_types))
        self._ids = itertools.count(1)
        self._workers: list[_Worker] = []
        self._wants: list[tuple[int, float]] = []
        self._cache: OrderedDict[tuple[int, float], tuple[Gdk.Texture, int]] = OrderedDict()
        self._bytes = 0
        self._failures: dict[int, int] = {}
        self.failed: set[int] = set()
        self._restarts = 0
        self._closed = False
        for _ in range(workers):
            self._spawn()

    # ----------------------------------------------------------- workers
    def _spawn(self, slot: int | None = None) -> None:
        proc, conn = render_worker.start(self.pdf_path)
        w = _Worker(proc, conn)
        if slot is None:
            self._workers.append(w)
        else:
            self._workers[slot] = w
        t = threading.Thread(target=self._reader, args=(w,), daemon=True,
                             name="cyanide-render-reader")
        t.start()

    def _reader(self, w: _Worker) -> None:
        """Off the UI thread: receive a result and build the texture here, so
        the main loop only has to store it."""
        try:
            while True:
                msg = w.conn.recv()
                tex = None
                if msg[0] == "ok":
                    _, req, width, height, stride, name, nbytes = msg
                    try:
                        shm = shared_memory.SharedMemory(name=name, track=False)
                    except FileNotFoundError:
                        msg = ("error", req, "render result vanished")
                    else:
                        try:
                            # bytes(): one C memcpy. (Handing PyGObject a memoryview
                            # makes it convert element by element under the GIL.)
                            data = GLib.Bytes.new(bytes(shm.buf[:nbytes]))
                        finally:
                            shm.close()
                            try:
                                shm.unlink()
                            except FileNotFoundError:
                                pass
                        tex = Gdk.MemoryTexture.new(width, height, Gdk.MemoryFormat.R8G8B8,
                                                    data, stride)
                        msg = ("ok", req, nbytes)
                GLib.idle_add(self._on_result, w, msg, tex)
        except (EOFError, OSError):
            GLib.idle_add(self._on_worker_died, w)

    def _on_worker_died(self, w: _Worker) -> bool:
        if self._closed or not w.alive:
            return False
        w.alive = False
        busy = w.busy
        w.busy = None
        if busy is not None:
            self._note_failure(busy[1])
        if self._restarts < MAX_RESTARTS and w in self._workers:
            self._restarts += 1
            log.warning("render worker died; restarting (%d)", self._restarts)
            self._spawn(self._workers.index(w))
        self._dispatch()
        return False

    def _on_result(self, w: _Worker, msg: tuple, tex) -> bool:
        if self._closed:
            return False
        busy = w.busy
        w.busy = None
        if busy is None or msg[1] != busy[0]:
            self._dispatch()
            return False
        _, index, scale = busy
        if msg[0] == "ok" and tex is not None:
            self._store(index, scale, tex, msg[2])
            self._failures.pop(index, None)
            self.emit("page-rendered", index)
        else:
            log.warning("page %d failed to render: %s", index, msg[2])
            self._note_failure(index)
        self._dispatch()
        return False

    def _note_failure(self, index: int) -> None:
        n = self._failures.get(index, 0) + 1
        self._failures[index] = n
        if n >= MAX_FAILURES and index not in self.failed:
            self.failed.add(index)
            self.emit("page-failed", index)

    # ------------------------------------------------------------- cache
    def _store(self, index: int, scale: float, tex: Gdk.Texture, nbytes: int) -> None:
        key = (index, scale)
        if key in self._cache:
            self._bytes -= self._cache.pop(key)[1]
        self._cache[key] = (tex, nbytes)
        self._bytes += nbytes
        # drop *smaller* renders of this page; they're now redundant
        for k in [k for k in self._cache if k[0] == index and k != key and k[1] < scale]:
            self._bytes -= self._cache.pop(k)[1]
        while self._bytes > CACHE_BUDGET and len(self._cache) > 1:
            _, (_, n) = self._cache.popitem(last=False)
            self._bytes -= n

    def best_texture(self, index: int, want: float | None = None
                     ) -> tuple[Gdk.Texture, float] | None:
        """The texture to draw for ``index``: the exact ``want`` scale if cached,
        otherwise the sharpest one available (shown scaled until it arrives)."""
        best = None
        for (i, s) in self._cache:
            if i != index:
                continue
            if want is not None and abs(s - want) / want < 1e-3:
                best = (i, s)
                break
            if best is None or s > best[1]:
                best = (i, s)
        if best is None:
            return None
        self._cache.move_to_end(best)
        return self._cache[best][0], best[1]

    def has_exact(self, index: int, scale: float) -> bool:
        # tight tolerance: anything looser leaves pages slightly resampled (soft text)
        return any(i == index and abs(s - scale) / scale < 1e-3 for (i, s) in self._cache)

    # ----------------------------------------------------------- requests
    def want(self, wants: list[tuple[int, float]]) -> None:
        """Replace the wish-list (highest priority first)."""
        self._wants = [(i, s) for i, s in wants if i not in self.failed]
        self._dispatch()

    def _dispatch(self) -> None:
        if self._closed:
            return
        in_flight = {(w.busy[1], w.busy[2]) for w in self._workers if w.busy}
        pending = [(i, s) for i, s in self._wants
                   if not self.has_exact(i, s) and (i, s) not in in_flight]
        for w in self._workers:
            if not pending:
                break
            if w.alive and w.busy is None:
                index, scale = pending.pop(0)
                req = next(self._ids)
                try:
                    w.conn.send(("render", req, index, scale, self.hide_types))
                    w.busy = (req, index, scale)
                except OSError:
                    GLib.idle_add(self._on_worker_died, w)

    def invalidate(self) -> None:
        self._cache.clear()
        self._bytes = 0

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        for w in self._workers:
            try:
                w.conn.send(("quit",))
            except OSError:
                pass
            try:
                w.conn.close()
            except OSError:
                pass
        for w in self._workers:
            w.proc.join(timeout=0.5)
            if w.proc.is_alive():
                w.proc.terminate()
        self._cache.clear()
