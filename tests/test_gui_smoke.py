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

from cyanide.project import Project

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
    # wait until the project is created (sidecar or single-file workdir)
    for i in $(seq 150); do
      [ -f "$PDF.annot.json" ] && break
      ls "$XDG_DATA_HOME"/cyanide/bundles/*/project.json >/dev/null 2>&1 && break
      sleep 0.1
    done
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


@pytest.mark.parametrize("mode", ["bundle", "sidecar"])
def test_app_opens_pdf_and_quits_cleanly_on_sigterm(tmp_path, mode):
    docs = tmp_path / "docs"
    docs.mkdir()
    pdf = make_pdf(docs / "smoke.pdf", pages=5)
    original = pdf.read_bytes()
    cfg = tmp_path / "cfg"
    (cfg / "cyanide").mkdir(parents=True)
    (cfg / "cyanide" / "settings.json").write_text('{"storage_mode": "%s"}' % mode)
    env = dict(os.environ, PY=sys.executable, PDF=str(pdf), PYTHONPATH=str(ROOT),
               XDG_DATA_HOME=str(tmp_path / "xdg"), XDG_CONFIG_HOME=str(cfg))
    out = subprocess.run(["dbus-run-session", "--", "bash", "-c", SCRIPT], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=90)
    assert "EXIT=0" in out.stdout, out.stdout + out.stderr[-3000:]
    assert "ORPHANS=0" in out.stdout
    for bad in ("Traceback", "Gtk-CRITICAL", "Gtk-WARNING", "Adwaita-WARNING", "Adw-CRITICAL"):
        assert bad not in out.stderr, out.stderr[-3000:]
    kids = out.stdout.split("KIDS=")[1].split("\n")[0].split()
    assert len(kids) >= 2, "render worker processes should have been running"
    assert pdf.read_bytes() == original
    # project valid and lock released; recent list recorded
    p = Project.open(pdf, home=tmp_path / "xdg" / "cyanide", default_mode=mode)
    assert p.mode == mode and len(p.session.doc.pages) == 5
    p.close()
    names = sorted(x.name for x in docs.iterdir())
    if mode == "bundle":  # just reading leaves nothing next to the PDF
        assert names == ["smoke.pdf"]
    else:
        assert "smoke.pdf.annot.json" in names
    assert (tmp_path / "xdg" / "cyanide" / "recent.json").exists()
