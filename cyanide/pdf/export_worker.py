"""Writes single-file bundles in a separate process (PyMuPDF holds the GIL,
and a big PDF can take a second to write — the UI must not stall).

Protocol: request (job_id, job_dict) | ("quit",) → reply ("ok", job_id) or
("error", job_id, message).
"""

from __future__ import annotations

import multiprocessing as mp
import os
from multiprocessing.connection import Connection


def _serve(conn: Connection) -> None:
    from ..project import run_bundle_job
    try:
        os.nice(5)
    except OSError:
        pass
    while True:
        try:
            msg = conn.recv()
        except EOFError:
            return
        if msg[0] == "quit":
            return
        job_id, job = msg
        try:
            run_bundle_job(job)
            conn.send(("ok", job_id))
        except Exception as e:  # report and keep serving
            conn.send(("error", job_id, f"{type(e).__name__}: {e}"))


def start() -> tuple[mp.Process, Connection]:
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe(duplex=True)
    proc = ctx.Process(target=_serve, args=(child,), daemon=True, name="cyanide-bundle")
    proc.start()
    child.close()
    return proc, parent
