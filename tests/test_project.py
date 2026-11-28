"""Storage modes: sidecar and single-file (``.cyanide.pdf``) bundles."""

import shutil

import pymupdf
import pytest

from cyanide.model import AddAnnots, InsertPage, Page, Point, Rect, TextAnnot
from cyanide.model.annotations import ImageAnnot, InkAnnot, MarkupAnnot
from cyanide.persistence import SaveError, atomic
from cyanide.project import BUNDLE, SIDECAR, BundleDamaged, Project

from .helpers import TINY_PNG, make_pdf
from .test_persistence import crash


@pytest.fixture
def pdf(tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    return make_pdf(d / "paper.pdf", pages=3)


def annotate(p: Project, n: int = 1, page: str = "src-0") -> None:
    s = p.session
    ref = s.add_image(TINY_PNG)
    for i in range(n):
        s.execute(AddAnnots((TextAnnot(page_id=page, rect=Rect(50, 50 + 20 * i, 300, 68 + 20 * i),
                                       text=f"note {i}", color="#c8785a"),)))
    s.execute(AddAnnots((
        MarkupAnnot(page_id="src-1", style="highlight", rects=(Rect(72, 60, 300, 76),),
                    color="#ffff00", opacity=0.5),
        InkAnnot(page_id="src-2", strokes=((Point(10, 10), Point(50, 80)),), color="#008000"),
        ImageAnnot(page_id="src-0", rect=Rect(300, 300, 340, 340), image_ref=ref),
    )))


def ann_sig(doc):
    """Annotation content independent of workdir-specific details."""
    page_pos = {p.id: i for i, p in enumerate(doc.pages)}
    out = []
    for a in doc.annotations():
        d = {k: v for k, v in __import__("cyanide.model.schema", fromlist=["x"])
             .annot_to_dict(a).items() if k not in ("source_xref",)}
        d["page_id"] = page_pos[a.page_id]
        out.append(d)
    return out


def test_new_pdf_defaults_to_single_file_and_creates_nothing_until_edited(pdf, home):
    p = Project.open(pdf, home=home)
    assert p.mode == BUNDLE
    target = pdf.with_name("paper.cyanide.pdf")
    p.close()
    assert not target.exists(), "just reading must not leave a file behind"
    assert sorted(x.name for x in pdf.parent.iterdir()) == ["paper.pdf"]


def test_bundle_round_trip(pdf, home):
    original = pdf.read_bytes()
    p = Project.open(pdf, home=home)
    annotate(p, 3)
    blank = Page.blank(595, 842, "grid")
    p.session.execute(InsertPage(1, blank))
    p.session.execute(AddAnnots((TextAnnot(page_id=blank.id, text="on blank"),)))
    expected = ann_sig(p.session.doc)
    p.close()
    assert pdf.read_bytes() == original
    target = pdf.with_name("paper.cyanide.pdf")
    res = pymupdf.open(target)
    assert res.page_count == 4
    kinds = sorted(a.type[1] for pg in res for a in pg.annots())
    assert kinds == ["FreeText"] * 4 + ["Highlight", "Ink", "Stamp"]

    # reopening the *original* finds the annotated copy
    p2 = Project.open(pdf, home=home)
    assert p2.mode == BUNDLE and p2.path == target and p2.notes
    assert ann_sig(p2.session.doc) == expected
    p2.close()


def test_bundle_opens_on_a_fresh_machine(pdf, home, tmp_path):
    p = Project.open(pdf, home=home)
    annotate(p, 2)
    p.session.execute(InsertPage(0, Page.blank(400, 400, "lined")))
    expected = ann_sig(p.session.doc)
    pages = [(pg.inserted, pg.width if pg.inserted else None) for pg in p.session.doc.pages]
    p.close()
    target = pdf.with_name("paper.cyanide.pdf")

    elsewhere = tmp_path / "laptop"
    elsewhere.mkdir()
    moved = elsewhere / "renamed.cyanide.pdf"
    shutil.copy(target, moved)
    q = Project.open(moved, home=tmp_path / "other-xdg")  # no workdir there
    assert ann_sig(q.session.doc) == expected
    assert [(pg.inserted, pg.width if pg.inserted else None) for pg in q.session.doc.pages] == pages
    # the rebuilt base renders exactly like the original (no annotations baked in)
    base = pymupdf.open(q.render_path)
    orig = pymupdf.open(pdf)
    assert base.page_count == orig.page_count
    for i in range(orig.page_count):
        assert base[i].get_pixmap(dpi=50).samples == orig[i].get_pixmap(dpi=50).samples
        assert not list(base[i].annots())
    for a in q.session.doc.annotations():
        if a.kind == "image":
            assert q.session.image_path(a.image_ref).read_bytes() == TINY_PNG
    q.close()


def test_crash_before_bundle_written_is_recovered(pdf, home):
    p = Project.open(pdf, home=home)
    annotate(p, 4)
    expected = ann_sig(p.session.doc)
    crash(p.session)  # died before the debounced bundle write
    assert not pdf.with_name("paper.cyanide.pdf").exists()
    q = Project.open(pdf, home=home)
    assert q.bundle_dirty and q.notes
    assert ann_sig(q.session.doc) == expected
    q.close()
    assert pdf.with_name("paper.cyanide.pdf").exists()


def test_crash_mid_bundle_write_keeps_old_bundle(pdf, home):
    p = Project.open(pdf, home=home)
    annotate(p, 1)
    p.write_bundle()
    target = pdf.with_name("paper.cyanide.pdf")
    good = target.read_bytes()
    annotate(p, 2)
    expected = ann_sig(p.session.doc)

    def boom(stage):
        if stage == "written" :
            raise OSError("power cut")
    atomic.fault_hook = boom
    with pytest.raises(OSError):
        p.write_bundle()
    atomic.fault_hook = None
    assert target.read_bytes() == good            # old bundle intact
    p.session.save()
    crash(p.session)
    q = Project.open(target, home=home)           # workdir has the newer state
    assert ann_sig(q.session.doc) == expected
    assert q.bundle_dirty
    q.close()
    assert not q.bundle_dirty


def test_bundle_changed_elsewhere_wins_and_local_copy_is_archived(pdf, home, tmp_path):
    p = Project.open(pdf, home=home)
    annotate(p, 1)
    p.close()
    target = pdf.with_name("paper.cyanide.pdf")
    # "another machine" edits a copy and the copy comes back
    other = tmp_path / "other"
    other.mkdir()
    shutil.copy(target, other / "paper.cyanide.pdf")
    b = Project.open(other / "paper.cyanide.pdf", home=tmp_path / "xdg-b")
    b.session.execute(AddAnnots((TextAnnot(page_id="src-2", text="from laptop"),)))
    expected = ann_sig(b.session.doc)
    b.close()
    shutil.copy(other / "paper.cyanide.pdf", target)
    q = Project.open(target, home=home)
    assert ann_sig(q.session.doc) == expected
    assert any("elsewhere" in n for n in q.notes)
    assert list((home / "bundles").glob("*.archived-*"))
    q.close()


def test_sidecar_mode_when_chosen_and_existing_sidecar_wins(pdf, home):
    p = Project.open(pdf, home=home, default_mode=SIDECAR)
    assert p.mode == SIDECAR
    annotate(p)
    p.close()
    assert pdf.with_name("paper.pdf.annot.json").exists()
    q = Project.open(pdf, home=home, default_mode=BUNDLE)  # existing sidecar is respected
    assert q.mode == SIDECAR
    q.close()
    assert not pdf.with_name("paper.cyanide.pdf").exists()


def test_damaged_embedded_data_without_local_copy(pdf, home, tmp_path):
    p = Project.open(pdf, home=home)
    annotate(p)
    p.close()
    target = pdf.with_name("paper.cyanide.pdf")
    doc = pymupdf.open(target)
    doc.embfile_del("cyanide-project.json")
    doc.embfile_add("cyanide-project.json", b'{"app": "cyanide", "garbage": true}')
    broken = tmp_path / "broken.cyanide.pdf"
    doc.save(broken)
    with pytest.raises(BundleDamaged):
        Project.open(broken, home=tmp_path / "fresh-xdg")


def test_damaged_embedded_data_falls_back_to_local_copy(pdf, home, tmp_path):
    p = Project.open(pdf, home=home)
    annotate(p, 2)
    expected = ann_sig(p.session.doc)
    p.close()
    target = pdf.with_name("paper.cyanide.pdf")
    doc = pymupdf.open(target)
    doc.embfile_del("cyanide-project.json")
    doc.embfile_add("cyanide-project.json", b"not json")
    data = doc.tobytes()
    doc.close()
    target.write_bytes(data)
    q = Project.open(target, home=home)
    assert ann_sig(q.session.doc) == expected
    assert q.bundle_dirty  # the damaged file gets rewritten
    q.close()
    r = Project.open(target, home=tmp_path / "fresh")  # now readable anywhere again
    assert ann_sig(r.session.doc) == expected
    r.close()


def test_save_error_type_exported():
    assert SaveError
