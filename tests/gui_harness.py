"""Run the real app in a private headless mutter and execute a script inside it."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

needs_gui = pytest.mark.skipif(
    not (shutil.which("mutter") and shutil.which("dbus-run-session"))
    or os.environ.get("CYANIDE_SKIP_GUI"),
    reason="needs mutter + dbus-run-session for a headless Wayland session")

_SHELL = textwrap.dedent("""
    set -u
    export XDG_RUNTIME_DIR=$(mktemp -d)
    mutter --headless --wayland --no-x11 --virtual-monitor 1280x900 \
           --wayland-display cy-run >/dev/null 2>&1 &
    M=$!
    for i in $(seq 100); do [ -S $XDG_RUNTIME_DIR/cy-run ] && break; sleep 0.1; done
    GTK_A11Y=none WAYLAND_DISPLAY=cy-run GDK_BACKEND=wayland timeout 90 "$PY" -m cyanide "$PDF"
    echo "EXIT=$?"
    kill $M 2>/dev/null; wait $M 2>/dev/null
    rm -rf $XDG_RUNTIME_DIR
""")


def run_app(tmp_path: Path, pdf: Path, script: str, settle_ms: int = 1500,
            settings: str | None = None) -> subprocess.CompletedProcess:
    """``script`` runs inside the app with ``app``, ``win``, ``view``, ``GLib``."""
    sp = tmp_path / "script.py"
    sp.write_text(script)
    cfg = tmp_path / "cfg"
    if settings is not None:
        (cfg / "cyanide").mkdir(parents=True, exist_ok=True)
        (cfg / "cyanide" / "settings.json").write_text(settings)
    env = dict(os.environ, PY=sys.executable, PDF=str(pdf), PYTHONPATH=str(ROOT),
               XDG_DATA_HOME=str(tmp_path / "xdg"), XDG_CONFIG_HOME=str(cfg),
               CYANIDE_SNAPSHOT=str(tmp_path / "shot.png"), CYANIDE_SNAPSHOT_DELAY="1500",
               CYANIDE_SCRIPT_SETTLE=str(settle_ms), CYANIDE_TEST_SCRIPT=str(sp))
    proc = subprocess.run(["dbus-run-session", "--", "bash", "-c", _SHELL], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=150)
    assert "EXIT=0" in proc.stdout, proc.stdout + proc.stderr[-4000:]
    assert "Traceback" not in proc.stderr, proc.stderr[-4000:]
    return proc
