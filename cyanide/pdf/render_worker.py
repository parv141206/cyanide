"""Page rendering in a separate process.

PyMuPDF holds the GIL while rendering, which would stall the GTK main loop,
so pages are rasterised in a child process and the pixels are sent back over
a pipe. The child opens the PDF read-only.

Protocol (multiprocessing.Connection):
    request  -> ("render", req_id, source_index, scale, hide_types)
                hide_types: annotation types not to draw (the model draws them)
                ("quit",)
    response <- ("ok", req_id, width, height, stride, shm_name, nbytes)
                ("error", req_id, message)

Pixels travel through a POSIX shared-memory segment (``/dev/shm/cyanide-*``):
one C-level copy instead of streaming megabytes through a pipe in small
Python-level chunks (which fought the UI thread for the GIL). The receiver
unlinks the segment; stale ones from a crash are swept on startup.
"""

from __future__ import annotations

import itertools
import multiprocessing as mp
import os
from multiprocessing import shared_memory
from multiprocessing.connection import Connection

SHM_PREFIX = "cyanide-"


def sweep_stale_segments() -> int:
    """Remove shared-memory segments left by crashed Cyanide processes."""
    n = 0
    try:
        names = os.listdir("/dev/shm")
    except OSError:
        return 0
    for name in names:
        if not name.startswith(SHM_PREFIX):
            continue
        try:
            pid = int(name.split("-")[1])
        except (IndexError, ValueError):
            continue
        try:
            os.kill(pid, 0)
            continue  # owner still alive
        except ProcessLookupError:
            pass
        except PermissionError:
            continue
        try:
            os.unlink(os.path.join("/dev/shm", name))
            n += 1
        except OSError:
            pass
    return n

MAX_DIM = 8192  # pixels; larger requests are scaled down
_counter = itertools.count()


def _serve(conn: Connection, pdf_path: str) -> None:
    import pymupdf
    try:
        os.nice(5)  # keep the UI process snappier than background rendering
    except OSError:
        pass
    doc = pymupdf.open(pdf_path)
    cleaned: set[int] = set()
    try:
        while True:
            try:
                msg = conn.recv()
            except EOFError:
                return
            if msg[0] == "quit":
                return
            _, req_id, index, scale, hide_types = msg
            try:
                page = doc[index]
                if hide_types and index not in cleaned:
                    # in-memory only: this handle is never saved
                    for a in list(page.annots() or []):
                        if a.type[1] in hide_types:
                            page.delete_annot(a)
                    cleaned.add(index)
                    page = doc[index]
                r = page.rect
                scale = min(scale, MAX_DIM / max(r.width, 1), MAX_DIM / max(r.height, 1))
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False,
                                      annots=True)
                mv = pix.samples_mv
                name = f"{SHM_PREFIX}{os.getpid()}-{next(_counter)}"
                shm = shared_memory.SharedMemory(name=name, create=True, size=max(1, len(mv)),
                                                 track=False)
                shm.buf[:len(mv)] = mv
                shm.close()
                conn.send(("ok", req_id, pix.width, pix.height, pix.stride, name, len(mv)))
            except Exception as e:  # report, keep serving
                conn.send(("error", req_id, f"{type(e).__name__}: {e}"))
    finally:
        doc.close()


def start(pdf_path: str) -> tuple[mp.Process, Connection]:
    ctx = mp.get_context("spawn")  # never fork a GTK process
    parent, child = ctx.Pipe(duplex=True)
    proc = ctx.Process(target=_serve, args=(child, pdf_path), daemon=True,
                       name="cyanide-render")
    proc.start()
    child.close()
    return proc, parent
