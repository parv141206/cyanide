"""Headless logic behind the tools: hit testing, ink smoothing, text snapping."""

import math

import pymupdf
import pytest

from cyanide.model import InkAnnot, MarkupAnnot, Point, Rect, ShapeAnnot, TextAnnot
from cyanide.model.hittest import hit, in_band, topmost
from cyanide.model.ink import Stabilizer, simplify, smooth_path
from cyanide.pdf.textsnap import TextIndex, select_words

from .helpers import make_pdf


def test_hit_testing_per_type():
    ink = InkAnnot(page_id="p", strokes=((Point(0, 0), Point(100, 0)),), width=4)
    assert hit(ink, Point(50, 2), 1) and not hit(ink, Point(50, 10), 1)
    line = ShapeAnnot(page_id="p", shape="line", start=Point(0, 0), end=Point(100, 100))
    assert hit(line, Point(50, 51), 2) and not hit(line, Point(80, 20), 2)
    box = ShapeAnnot(page_id="p", shape="rect", start=Point(0, 0), end=Point(100, 100))
    assert hit(box, Point(0, 50), 2) and not hit(box, Point(50, 50), 2)  # hollow
    filled = ShapeAnnot(page_id="p", shape="rect", start=Point(0, 0), end=Point(100, 100),
                        fill="#ffffff")
    assert hit(filled, Point(50, 50), 2)
    ell = ShapeAnnot(page_id="p", shape="ellipse", start=Point(0, 0), end=Point(100, 50))
    assert hit(ell, Point(50, 0.5), 2) and not hit(ell, Point(50, 25), 2)
    hl = MarkupAnnot(page_id="p", rects=(Rect(0, 0, 10, 10), Rect(0, 20, 50, 30)))
    assert hit(hl, Point(40, 25), 1) and not hit(hl, Point(40, 5), 1)
    t = TextAnnot(page_id="p", rect=Rect(0, 0, 10, 10))
    assert topmost([hl, t], Point(5, 5), 1) is t


def test_rubber_band():
    a = InkAnnot(page_id="p", strokes=((Point(10, 10), Point(20, 20)),))
    b = TextAnnot(page_id="p", rect=Rect(100, 100, 150, 120))
    assert in_band([a, b], Rect(0, 0, 30, 30)) == [a]
    assert set(map(id, in_band([a, b], Rect(0, 0, 200, 200)))) == {id(a), id(b)}


def test_stabilizer_reduces_jitter():
    stab = Stabilizer(strength=0.6)
    raw = [Point(x * 2, 50 + (3 if x % 2 else -3)) for x in range(100)]
    for p in raw:
        stab.add(p)
    pts = stab.finish(raw[-1])
    jitter_raw = sum(abs(raw[i].y - raw[i - 1].y) for i in range(1, len(raw)))
    jitter = sum(abs(pts[i].y - pts[i - 1].y) for i in range(1, len(pts)))
    assert jitter < jitter_raw * 0.6
    assert pts[-1] == raw[-1]  # ends where the pointer ended


def test_simplify_keeps_shape():
    circle = [Point(50 + 40 * math.cos(t / 200 * 2 * math.pi),
                    50 + 40 * math.sin(t / 200 * 2 * math.pi)) for t in range(201)]
    straight = [Point(x, 0) for x in range(100)]
    assert len(simplify(straight)) == 2
    s = simplify(circle, 0.25)
    assert 10 < len(s) < 80 and s[0] == circle[0] and s[-1] == circle[-1]


def test_smooth_path_passes_through_points():
    pts = [Point(0, 0), Point(10, 10), Point(20, 0), Point(30, 10)]
    segs = smooth_path(pts)
    assert len(segs) == 3 and [s[2] for s in segs] == pts[1:]


@pytest.fixture
def words(tmp_path):
    pdf = make_pdf(tmp_path / "t.pdf", pages=1)
    idx = TextIndex(pdf)
    yield idx.words(0), pymupdf.open(pdf)[0]
    idx.close()


def test_select_words_snaps_to_lines(words):
    ws, page = words
    quick = page.search_for("quick")[0]
    lazy = page.search_for("lazy")[0]
    sel = select_words(ws, Point(quick.x0 + 1, quick.y0 + 3), Point(lazy.x1 - 1, lazy.y0 + 3))
    assert sel is not None and len(sel.rects) == 1
    assert sel.text.startswith("quick") and sel.text.endswith("lazy")
    assert sel.rects[0].x0 == pytest.approx(quick.x0, abs=0.5)

    second = page.search_for("highlighting")[0]
    # drag backwards across two lines; ending in the right margin snaps to line end
    sel2 = select_words(ws, Point(second.x1 + 80, second.y0 + 3), Point(quick.x0 + 1, quick.y0 + 3))
    assert len(sel2.rects) == 2
    assert sel2.text.endswith("highlighting.")


def test_no_text_no_selection(tmp_path):
    doc = pymupdf.open()
    doc.new_page()
    doc.save(tmp_path / "blank.pdf")
    idx = TextIndex(tmp_path / "blank.pdf")
    assert idx.words(0) == []
    assert select_words([], Point(0, 0), Point(5, 5)) is None
    assert not idx.has_text_at(0, Point(10, 10))


def test_outline_tree_handles_messy_levels():
    from cyanide.pdf.outline import build_tree, flatten
    toc = [[1, "Ch 1", 1], [3, "deep jump", 2], [9, "absurd", 3], [2, "back up", 4],
           [1, "Ch 2", 5], [1, "  spaced\ttitle ", 6], ["bad"]]
    roots = build_tree(toc)
    assert [r.title for r in roots] == ["Ch 1", "Ch 2", "spaced title"]
    assert [c.title for c in roots[0].children] == ["deep jump", "back up"]
    assert roots[0].children[0].children[0].title == "absurd"
    assert len(flatten(roots)) == 6


def test_runaway_outline_is_repaired():
    from cyanide.pdf.outline import build_tree
    toc = [[1, "Chapter 1 Intro", 1], [2, "Data", 2], [3, "More", 3], [18, "Chapter 2 Links", 9],
           [19, "Framing", 10], [40, "Chapter 3 Transport", 20], [41, "TCP", 21], [61, "Appendix A", 30]]
    roots = build_tree(toc)
    assert [r.title for r in roots] == ["Chapter 1 Intro", "Chapter 2 Links",
                                        "Chapter 3 Transport", "Appendix A"]
    assert [c.title for c in roots[0].children] == ["Data", "More"]
    assert [c.title for c in roots[2].children] == ["TCP"]


def test_ellipse_after_text_has_no_stray_line():
    """Regression: text left a current point and the ellipse arc joined onto it."""
    import cairo

    from cyanide.ui import annot_render
    from cyanide.ui.layout import PageSpec
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 400, 200)
    cr = cairo.Context(surf)
    cr.set_source_rgb(1, 1, 1)
    cr.paint()
    spec = PageSpec(400, 200)
    text = TextAnnot(page_id="p", rect=Rect(10, 10, 120, 40), text="something", font_size=14)
    ell = ShapeAnnot(page_id="p", shape="ellipse", start=Point(300, 60), end=Point(380, 140),
                     width=2)
    annot_render.draw_all(cr, [text, ell], spec)
    surf.flush()
    data, stride = surf.get_data(), surf.get_stride()

    def white(x, y):
        o = y * stride + x * 4
        return data[o] > 200 and data[o + 1] > 200 and data[o + 2] > 200
    # midway between the text and the ellipse there must be nothing drawn
    assert all(white(x, y) for x in range(150, 290, 5) for y in range(20, 120, 5))
