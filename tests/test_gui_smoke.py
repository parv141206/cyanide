"""End-to-end smoke test of the real GTK app inside a private headless mutter.

Skipped automatically when mutter / dbus-run-session are unavailable.
"""

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from cyanide.persistence import Session

from .helpers import make_pdf

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(
    not (shutil.which("mutter") and shutil.which("dbus-run-session"))
    or os.environ.get("CYANIDE_SKIP_GUI"),
    reason="needs mutter + dbus-run-session for a headless Wayland session")

SCRIPT = textwrap.dedent("""
    set -u
    export XDG_RUNTIME_DIR=$(mktemp -d)
    mutter --headless --wayland --no-x11 --virtual-monitor 1024x768 \
           --wayland-display cy-smoke >/dev/null 2>&1 &
    M=$!
    for i in $(seq 100); do [ -S $XDG_RUNTIME_DIR/cy-smoke ] && break; sleep 0.1; done
    GTK_A11Y=none WAYLAND_DISPLAY=cy-smoke GDK_BACKEND=wayland "$PY" -m cyanide "$PDF" &
    A=$!
    # wait until the project is created (sidecar written on open)
    for i in $(seq 150); do [ -f "$PDF.annot.json" ] && break; sleep 0.1; done
    sleep 2            # let pages render
    KIDS=$(pgrep -P $A | tr '\n' ' ')
    echo "KIDS=$KIDS"
    kill -TERM $A
    wait $A; CODE=$?
    sleep 0.5
    echo "EXIT=$CODE"
    N=0; for k in $KIDS; do kill -0 $k 2>/dev/null && N=$((N+1)); done
    echo "ORPHANS=$N"
    kill $M 2>/dev/null; wait $M 2>/dev/null
    rm -rf $XDG_RUNTIME_DIR
""")


def test_app_opens_pdf_and_quits_cleanly_on_sigterm(tmp_path):
    pdf = make_pdf(tmp_path / "smoke.pdf", pages=5)
    original = pdf.read_bytes()
    env = dict(os.environ, PY=sys.executable, PDF=str(pdf), PYTHONPATH=str(ROOT),
               XDG_DATA_HOME=str(tmp_path / "xdg"))
    out = subprocess.run(["dbus-run-session", "--", "bash", "-c", SCRIPT], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=90)
    assert "EXIT=0" in out.stdout, out.stdout + out.stderr[-3000:]
    assert "ORPHANS=0" in out.stdout
    for bad in ("Traceback", "Gtk-CRITICAL", "Gtk-WARNING", "Adwaita-WARNING", "Adw-CRITICAL"):
        assert bad not in out.stderr, out.stderr[-3000:]
    kids = out.stdout.split("KIDS=")[1].split("\n")[0].split()
    assert len(kids) >= 2, "render worker processes should have been running"
    assert pdf.read_bytes() == original
    # sidecar valid, lock released, recent list recorded
    with Session.open(pdf, 5) as s:
        assert len(s.doc.pages) == 5
    assert (tmp_path / "xdg" / "cyanide" / "recent.json").exists()
