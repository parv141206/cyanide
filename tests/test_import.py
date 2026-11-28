"""Importing a PDF's existing annotations, and round-tripping them without duplicates."""

import pymupdf
import pytest

from cyanide.model import RemoveAnnots, TextAnnot
from cyanide.model.commands import AddAnnots
from cyanide.pdf import export, render_worker
from cyanide.pdf.import_annots import IMPORTED_TYPES
from cyanide.project import BUNDLE, SIDECAR, Project


def annotated_pdf(path):
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 72), "The quick brown fox jumps over the lazy dog.", fontsize=12)
    p.insert_text((72, 100), "Second line for underline and strikeout.", fontsize=12)
    hl = p.add_highlight_annot(p.search_for("quick brown")[0])
    hl.set_colors(stroke=(0, 1, 0))
    hl.update()
    p.add_underline_annot(p.search_for("Second")[0])
    p.add_strikeout_annot(p.search_for("strikeout")[0])
    ink = p.add_ink_annot([[(100, 200), (150, 250), (200, 210)]])
    ink.set_border(width=3)
    ink.set_colors(stroke=(0, 0, 1))
    ink.update()
    ln = p.add_line_annot((300, 200), (400, 260))
    ln.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_OPEN_ARROW)
    ln.update()
    sq = p.add_rect_annot(pymupdf.Rect(100, 400, 200, 460))
    sq.set_colors(stroke=(1, 0, 0), fill=(0, 0, 1))
    sq.set_border(width=2)
    sq.update()
    p.add_circle_annot(pymupdf.Rect(300, 400, 380, 480)).update()
    p.add_freetext_annot(pymupdf.Rect(100, 600, 350, 640), "An existing note", fontsize=14,
                         text_color=(0.5, 0, 0)).update()
    p.add_text_annot((500, 600), "a sticky note (not editable in Cyanide)")  # stays as is
    d.save(path)
    return path


@pytest.fixture
def src(tmp_path):
    (tmp_path / "docs").mkdir()
    return annotated_pdf(tmp_path / "docs" / "marked.pdf")


@pytest.mark.parametrize("mode", [SIDECAR, BUNDLE])
def test_import_every_supported_type(src, home, mode):
    p = Project.open(src, home=home, default_mode=mode)
    kinds = sorted(a.kind + ":" + (getattr(a, "style", "") or getattr(a, "shape", ""))
                   for a in p.session.doc.annotations())
    assert kinds == ["ink:", "markup:highlight", "markup:strikeout", "markup:underline",
                     "shape:arrow", "shape:ellipse", "shape:rect", "text:"]
    by = {a.kind + getattr(a, "style", "") + getattr(a, "shape", ""): a
          for a in p.session.doc.annotations()}
    assert by["markuphighlight"].color == "#00ff00"
    assert by["ink"].width == 3 and by["ink"].color == "#0000ff"
    rect = by["shaperect"]
    assert (rect.start.x, rect.start.y, rect.end.x, rect.end.y) == pytest.approx((100, 400, 200, 460))
    assert rect.fill == "#0000ff"
    assert by["shapearrow"].end.x == pytest.approx(400)
    t = by["text"]
    assert t.text == "An existing note" and t.font_size == 14 and t.color == "#800000"
    assert any("Imported 8" in n for n in p.notes)
    assert p.session.doc.pdf_annots_imported
    p.close()
    # reopening never imports twice
    q = Project.open(src, home=home, default_mode=mode)
    assert len(q.session.doc) == 8
    q.close()


def test_import_is_not_an_edit(src, home):
    p = Project.open(src, home=home)  # single-file mode
    p.close()
    assert not src.with_name("marked.cyanide.pdf").exists()
    Project.open(src, home=home).close()
    assert not src.with_name("marked.cyanide.pdf").exists()


def test_export_has_no_duplicates_and_respects_deletes(src, home, tmp_path):
    p = Project.open(src, home=home, default_mode=SIDECAR)
    doc = p.session.doc
    victim = next(a for a in doc.annotations() if a.kind == "ink")
    p.session.execute(RemoveAnnots.of(doc, [victim.id]))
    p.session.execute(AddAnnots((TextAnnot(page_id="src-0", text="new one"),)))
    out = tmp_path / "out.pdf"
    export.write(doc, p.render_path, p.session.image_path, out)
    types = sorted(a.type[1] for a in pymupdf.open(out)[0].annots())
    # 7 imported (ink deleted) + 1 new, plus the untouched sticky note
    assert types.count("Ink") == 0
    assert types.count("FreeText") == 2
    assert types.count("Highlight") == 1 and types.count("Square") == 1
    assert "Text" in types
    assert len(types) == 9
    p.close()


def test_renderer_hides_imported_originals(src):
    proc, conn = render_worker.start(str(src))
    try:
        def render(hide):
            conn.send(("render", 1, 0, 1.0, hide))
            msg = conn.recv()
            from multiprocessing import shared_memory
            shm = shared_memory.SharedMemory(name=msg[5], track=False)
            data = bytes(shm.buf[:msg[6]])
            shm.close()
            shm.unlink()
            w, stride = msg[2], msg[4]
            return lambda x, y: tuple(data[y * stride + x * 3: y * stride + x * 3 + 3])
        shown = render(())
        assert shown(150, 430)[2] > 200  # blue square fill visible
        proc2, conn2 = render_worker.start(str(src))  # fresh worker: hiding is per process
        conn.send(("quit",))
        conn = conn2
        proc.join(2)
        proc = proc2
        hidden = render(tuple(sorted(IMPORTED_TYPES)))
        r, g, b = hidden(150, 430)
        assert r > 240 and g > 240 and b > 240  # paper, not the annotation
    finally:
        conn.send(("quit",))
        proc.join(2)


def test_annotations_added_to_a_bundle_by_another_app_are_imported(src, home, tmp_path):
    p = Project.open(src, home=home)
    p.session.execute(AddAnnots((TextAnnot(page_id="src-0", text="mine"),)))
    p.close()
    bundle = src.with_name("marked.cyanide.pdf")
    # another viewer adds a highlight to the single-file PDF
    d = pymupdf.open(bundle)
    page = d[0]
    page.add_highlight_annot(page.search_for("lazy dog")[0]).update()
    d.saveIncr()
    d.close()
    q = Project.open(bundle, home=tmp_path / "laptop")
    kinds = sorted(a.kind for a in q.session.doc.annotations())
    assert kinds.count("markup") == 4  # 3 original markups + the new foreign one
    assert kinds.count("text") == 2    # original note + "mine"
    assert len(q.session.doc) == 10
    q.close()


def test_export_jobs_annotated_and_flattened(src, home, tmp_path):
    from cyanide.project import run_bundle_job
    p = Project.open(src, home=home)
    p.session.execute(AddAnnots((TextAnnot(page_id="src-0", text="added in cyanide",
                                           font_family="Excalifont"),)))
    ann, flat = tmp_path / "a.pdf", tmp_path / "f.pdf"
    run_bundle_job(p.export_job(ann, "annotated"))
    run_bundle_job(p.export_job(flat, "flattened"))
    a = pymupdf.open(ann)
    assert sorted(x.type[1] for x in a[0].annots()).count("FreeText") == 2
    assert not a.embfile_names()  # plain export: no Cyanide data inside
    f = pymupdf.open(flat)
    remaining = [x.type[1] for x in f[0].annots()]
    assert "FreeText" not in remaining and "Highlight" not in remaining
    assert "added in cyanide" in " ".join(f[0].get_text().replace("\xa0", " ").split())
    p.close()


def test_render_results_leave_no_shared_memory_behind(src):
    import os
    proc, conn = render_worker.start(str(src))
    try:
        conn.send(("render", 1, 0, 0.5, ()))
        msg = conn.recv()
        assert msg[0] == "ok" and os.path.exists(f"/dev/shm/{msg[5]}")
    finally:
        conn.send(("quit",))
        proc.join(2)
    # the worker is gone; the unread segment is now stale and gets swept
    assert render_worker.sweep_stale_segments() >= 1
    assert not os.path.exists(f"/dev/shm/{msg[5]}")
