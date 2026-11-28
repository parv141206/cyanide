"""End-to-end: images, inserted pages, select-text, find, outline, Excalifont."""

import json

import pymupdf

from cyanide.project import Project

from .gui_harness import needs_gui, run_app
from .helpers import make_pdf

pytestmark = needs_gui

SCRIPT = '''
import json, pymupdf
from gi.repository import Gdk
from cyanide.model import Point
from cyanide.ui.tools import Ptr
ed = view.editor; cv = view.canvas; N = Gdk.ModifierType(0)
def w(i, x, y):
    c = cv.layout.from_page(i, Point(x, y)); return c.x - cv.scroll_x, c.y - cv.scroll_y
r = {}
# image from a file (PNG) and from raw bytes of another format path (converted)
pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 40), 0); pix.clear_with(120)
pix.save(OUT + ".png")
r["img_file"] = ed.insert_image_file(OUT + ".png")
r["img_selected"] = [view.session.doc.get(i).kind for i in ed.selection]
# blank pages: insert after page 0 (lined), before page 0 (grid); delete one
ed.insert_blank_page(0, after=True, background="lined")
ed.insert_blank_page(0, after=False, background="grid")
r["pages_after_insert"] = [(p.inserted, p.background if p.inserted else None) for p in view.session.doc.pages]
r["thumbs"] = view.sidebar.store.get_n_items()
r["can_delete_original"] = ed.can_delete_page(1)
ed.delete_page(0)
r["pages_after_delete"] = len(view.session.doc.pages)
ed.undo(); r["pages_after_undo"] = len(view.session.doc.pages); ed.redo()
# select text and turn it into a highlight from the dock action
ed.set_tool("textselect")
src_page = [i for i, p in enumerate(cv.pages) if p.source_index == 0][0]
pg = pymupdf.open(view.project.render_path)[0]
a = pg.search_for("quick")[0]; b = pg.search_for("lazy")[0]
x, y = w(src_page, a.x0 + 1, a.y0 + 4); ed.tool.press(Ptr(x, y, N))
x, y = w(src_page, b.x1 - 1, b.y0 + 4); ed.tool.drag(Ptr(x, y, N)); ed.tool.release(Ptr(x, y, N))
r["selected_text"] = ed.text_selection[1].text if ed.text_selection else None
ed.markup_text_selection("highlight")
# text box defaults to Excalifont
ed.set_tool("text"); x, y = w(src_page, 300, 500); ed.tool.press(Ptr(x, y, N))
view.text_editor.buffer.set_text("Excalifont by default"); view.text_editor.commit()
r["text_font"] = [a.font_family for a in view.session.doc.annotations() if a.kind == "text"]
# find
win.find(); view.sidebar.entry.set_text("brown")
def done():
    r["hits"] = len(view.sidebar.hits)
    r["kinds"] = sorted(a.kind for a in view.session.doc.annotations())
    open(OUT, "w").write(json.dumps(r))
    return False
GLib.timeout_add(700, done)
'''


def test_phase4_end_to_end(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    pdf = make_pdf(docs / "paper.pdf", pages=3)
    out = tmp_path / "result.json"
    run_app(tmp_path, pdf, f"OUT = {str(out)!r}\n" + SCRIPT, settle_ms=1800)
    r = json.loads(out.read_text())
    assert r["img_file"] and r["img_selected"] == ["image"]
    assert r["pages_after_insert"][:3] == [[True, "grid"], [False, None], [True, "lined"]]
    assert r["thumbs"] == 5
    assert r["can_delete_original"] is False
    assert r["pages_after_delete"] == 4 and r["pages_after_undo"] == 5
    assert r["selected_text"].startswith("quick") and r["selected_text"].endswith("lazy")
    assert r["text_font"] == ["Excalifont"]
    assert r["hits"] == 3  # "brown" once per original page
    assert r["kinds"] == ["image", "markup", "text"]

    bundle = docs / "paper.cyanide.pdf"
    res = pymupdf.open(bundle)
    assert res.page_count == 4  # 3 original + 1 inserted (one was deleted)
    p = Project.open(bundle, home=tmp_path / "elsewhere")
    assert [pg.inserted for pg in p.session.doc.pages] == [False, True, False, False]
    assert len(p.session.doc) == 3
    p.close()
