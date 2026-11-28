"""End-to-end: drive the real tools inside the running app (headless mutter),
quit, and verify what landed on disk — journal → sidecar → .cyanide.pdf."""

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pymupdf
import pytest

from cyanide.project import Project

from .helpers import make_pdf

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(
    not (shutil.which("mutter") and shutil.which("dbus-run-session"))
    or os.environ.get("CYANIDE_SKIP_GUI"),
    reason="needs mutter + dbus-run-session for a headless Wayland session")

INTERACTION = textwrap.dedent('''
    import json, math, pymupdf
    from gi.repository import Gdk
    from cyanide.model import Point
    from cyanide.ui.tools import Ptr
    ed = view.editor; cv = view.canvas
    N = Gdk.ModifierType(0); SHIFT = Gdk.ModifierType.SHIFT_MASK
    def w(i, x, y):
        c = cv.layout.from_page(i, Point(x, y)); return c.x - cv.scroll_x, c.y - cv.scroll_y
    def gesture(tool, i, pts, state=N):
        ed.set_tool(tool); t = ed.tool
        x, y = w(i, *pts[0]); t.press(Ptr(x, y, state))
        for px, py in pts[1:]:
            x, y = w(i, px, py); t.drag(Ptr(x, y, state))
        t.release(Ptr(x, y, state))
    pg = pymupdf.open(view.project.render_path)[0]
    q = pg.search_for("quick")[0]; dog = pg.search_for("dog")[0]
    gesture("highlight", 0, [(q.x0 + 1, q.y0 + 4), (dog.x1 - 1, dog.y0 + 4)])
    s = pg.search_for("Second")[0]
    gesture("underline", 0, [(s.x0 + 1, s.y0 + 4), (s.x1 - 1, s.y0 + 4)])
    ed.set_tool_option("underline", "style", "strikeout")
    gesture("underline", 0, [(s.x1 + 6, s.y0 + 4), (s.x1 + 30, s.y0 + 4)])
    gesture("pen", 0, [(100 + t * 3, 300 + 10 * math.sin(t / 4)) for t in range(60)])
    ed.set_tool_option("shapes", "shape", "arrow")
    gesture("shapes", 0, [(300, 400), (380, 470)], SHIFT)
    ed.set_tool_option("shapes", "shape", "rect")
    gesture("shapes", 0, [(100, 500), (160, 530)], SHIFT)
    gesture("highlight", 0, [(100, 650), (300, 652)])
    ed.set_tool("text"); x, y = w(0, 300, 600); ed.tool.press(Ptr(x, y, N))
    view.text_editor.buffer.set_text("Hello ✓")
    view.text_editor.commit()
    # move the text box with the select tool, then undo + redo the move
    t_annot = [a for a in view.session.doc.annotations() if a.kind == "text"][0]
    gesture("select", 0, [(t_annot.rect.x0 + 5, t_annot.rect.y0 + 5), (t_annot.rect.x0 + 55, t_annot.rect.y0 + 25)])
    moved = view.session.doc.get(t_annot.id).rect.x0 - t_annot.rect.x0
    ed.undo(); undone = view.session.doc.get(t_annot.id).rect.x0 - t_annot.rect.x0
    ed.redo()
    # double-click to edit: press, double-click, release — the box stays hidden while edited
    t_annot = view.session.doc.get(t_annot.id)
    ed.set_tool("select"); x, y = w(0, t_annot.rect.x0 + 5, t_annot.rect.y0 + 5)
    ed.tool.press(Ptr(x, y, N)); ed.tool.double_click(Ptr(x, y, N)); ed.tool.release(Ptr(x, y, N))
    hidden_while_editing = t_annot.id in view.layer.hidden and view.text_editor.active
    view.text_editor.commit()
    shown_after = t_annot.id not in view.layer.hidden
    # rubber-band select everything on page 0, delete, undo
    gesture("select", 0, [(1, 1), (590, 838)])
    selected = len(ed.selection)
    ed.delete_selection(); after_delete = len(view.session.doc); ed.undo()
    shape_rect = [a for a in view.session.doc.annotations() if getattr(a, "shape", "") == "rect"][0]
    result = {
        "kinds": sorted(a.kind + ":" + (getattr(a, "style", "") or getattr(a, "shape", "") or
                                         ("hl" if getattr(a, "highlighter", False) else ""))
                        for a in view.session.doc.annotations()),
        "moved": moved, "undone": undone, "selected": selected, "after_delete": after_delete,
        "hidden_while_editing": hidden_while_editing, "shown_after": shown_after,
        "count": len(view.session.doc),
        "square": [shape_rect.end.x - shape_rect.start.x, shape_rect.end.y - shape_rect.start.y],
    }
    open(OUT, "w").write(json.dumps(result))
''')

SCRIPT = textwrap.dedent("""
    set -u
    export XDG_RUNTIME_DIR=$(mktemp -d)
    mutter --headless --wayland --no-x11 --virtual-monitor 1280x900 \
           --wayland-display cy-tools >/dev/null 2>&1 &
    M=$!
    for i in $(seq 100); do [ -S $XDG_RUNTIME_DIR/cy-tools ] && break; sleep 0.1; done
    GTK_A11Y=none WAYLAND_DISPLAY=cy-tools GDK_BACKEND=wayland timeout 60 "$PY" -m cyanide "$PDF"
    echo "EXIT=$?"
    kill $M 2>/dev/null; wait $M 2>/dev/null
    rm -rf $XDG_RUNTIME_DIR
""")


def test_tools_end_to_end(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    pdf = make_pdf(docs / "paper.pdf", pages=2)
    original = pdf.read_bytes()
    script = tmp_path / "interact.py"
    out = tmp_path / "result.json"
    script.write_text(f"OUT = {str(out)!r}\n" + INTERACTION)
    env = dict(os.environ, PY=sys.executable, PDF=str(pdf), PYTHONPATH=str(ROOT),
               XDG_DATA_HOME=str(tmp_path / "xdg"), XDG_CONFIG_HOME=str(tmp_path / "cfg"),
               CYANIDE_SNAPSHOT=str(tmp_path / "shot.png"), CYANIDE_SNAPSHOT_DELAY="1500",
               CYANIDE_TEST_SCRIPT=str(script))
    proc = subprocess.run(["dbus-run-session", "--", "bash", "-c", SCRIPT], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    assert "EXIT=0" in proc.stdout, proc.stdout + proc.stderr[-4000:]
    assert "Traceback" not in proc.stderr, proc.stderr[-4000:]
    r = json.loads(out.read_text())

    assert r["kinds"] == sorted(["markup:highlight", "markup:underline", "markup:strikeout",
                                 "ink:", "ink:hl", "shape:arrow", "shape:rect", "text:"])
    assert r["moved"] > 10 and r["undone"] == 0
    assert r["hidden_while_editing"] and r["shown_after"]  # no doubled text while editing
    assert r["selected"] == 8 and r["after_delete"] == 0 and r["count"] == 8
    assert abs(abs(r["square"][0]) - abs(r["square"][1])) < 0.01  # Shift → square

    # durable: original untouched; the annotated single-file PDF has real annotations
    assert pdf.read_bytes() == original
    bundle = docs / "paper.cyanide.pdf"
    assert bundle.exists()
    types = sorted(a.type[1] for a in pymupdf.open(bundle)[0].annots())
    assert types == sorted(["Highlight", "Underline", "StrikeOut", "Ink", "Ink", "Line",
                            "Square", "FreeText"])
    p = Project.open(bundle, home=tmp_path / "fresh-machine")
    assert len(p.session.doc) == 8
    p.close()
