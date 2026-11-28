"""Export: open the result with PyMuPDF and check annotation types, colours,
page count and order."""

import io

import pymupdf
import pytest

from cyanide.model import (Document, ImageAnnot, InkAnnot, MarkupAnnot, Page, Point, Rect,
                           ShapeAnnot, TextAnnot)
from cyanide.pdf import export

from .helpers import make_pdf


def red_over_blue_png() -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), 0)
    for y in range(40):
        for x in range(40):
            pix.set_pixel(x, y, (255, 0, 0) if y < 20 else (0, 0, 255))
    return pix.tobytes("png")


@pytest.fixture
def setup(tmp_path):
    pdf = make_pdf(tmp_path / "base.pdf", pages=3)
    images = tmp_path / "images"
    images.mkdir()
    import hashlib
    png = red_over_blue_png()
    ref = hashlib.sha256(png).hexdigest() + ".png"
    (images / ref).write_bytes(png)
    doc = Document.new("0" * 64, "base.pdf", 3)
    blank = Page.blank(595, 842, "lined")
    doc.insert_page(1, blank)  # order: src0, blank, src1, src2
    annots = [
        MarkupAnnot(page_id="src-0", style="highlight", rects=(Rect(72, 60, 300, 76),),
                    color="#ffff00", opacity=0.5, text="quick brown"),
        MarkupAnnot(page_id="src-0", style="underline", rects=(Rect(72, 90, 300, 104),),
                    color="#ff0000"),
        MarkupAnnot(page_id="src-2", style="strikeout", rects=(Rect(72, 90, 300, 104),),
                    color="#0000ff"),
        InkAnnot(page_id="src-1", strokes=((Point(100, 100), Point(150, 160), Point(200, 120)),),
                 width=3, color="#008000"),
        InkAnnot(page_id="src-1", strokes=((Point(100, 300), Point(300, 300)),), width=12,
                 color="#ffff00", opacity=0.4, highlighter=True),
        ShapeAnnot(page_id="src-2", shape="arrow", start=Point(100, 400), end=Point(300, 500),
                   color="#ff00ff", width=2),
        ShapeAnnot(page_id="src-2", shape="rect", start=Point(100, 600), end=Point(200, 700),
                   color="#3333cc", fill="#00c0ff", width=2),
        ShapeAnnot(page_id="src-2", shape="ellipse", start=Point(300, 600), end=Point(400, 700),
                   color="#ff8000", width=2),
        ShapeAnnot(page_id="src-2", shape="line", start=Point(50, 750), end=Point(500, 750),
                   color="#808080", width=1),
        TextAnnot(page_id=blank.id, rect=Rect(72, 72, 400, 120), text="Notes ✓ ünïcødé",
                  font_size=14, color="#c8785a"),
        ImageAnnot(page_id=blank.id, rect=Rect(100, 300, 200, 400), image_ref=ref),
    ]
    for a in annots:
        doc.add(a)
    return pdf, images, doc, annots


def _annots(page):
    return [(a.type[1], a.info.get("id", "")) for a in page.annots()]


def test_annotated_export_has_real_annotations(setup, tmp_path):
    pdf, images, doc, annots = setup
    out = tmp_path / "out.pdf"
    export.write(doc, pdf, lambda r: images / r, out)
    res = pymupdf.open(out)
    assert res.page_count == 4
    # order kept: original page text on 0, 2, 3; blank page 1
    assert "Page 1:" in res[0].get_text()
    assert "Page" not in res[1].get_text()
    assert "Page 2:" in res[2].get_text() and "Page 3:" in res[3].get_text()

    types0 = sorted(t for t, _ in _annots(res[0]))
    assert types0 == ["Highlight", "Underline"]
    assert [t for t, _ in _annots(res[1])] == ["FreeText"]  # image is page content here
    assert sorted(t for t, _ in _annots(res[2])) == ["Ink", "Ink"]
    assert sorted(t for t, _ in _annots(res[3])) == ["Circle", "Line", "Line", "Square",
                                                       "StrikeOut"]
    hl = next(a for a in res[0].annots() if a.type[1] == "Highlight")
    assert hl.colors["stroke"] == pytest.approx((1, 1, 0), abs=0.01)
    assert hl.opacity == pytest.approx(0.5, abs=0.01)
    assert all(nm.startswith("cyanide:") for p in res for _, nm in _annots(p))
    ft = next(res[1].annots())
    assert ft.info["content"] == "Notes ✓ ünïcødé"
    assert len(res[1].get_images()) == 1


def test_original_is_never_modified(setup, tmp_path):
    pdf, images, doc, _ = setup
    before = pdf.read_bytes()
    export.write(doc, pdf, lambda r: images / r, tmp_path / "x.pdf", mode="flattened")
    assert pdf.read_bytes() == before
    with pytest.raises(export.ExportError):
        export.write(doc, pdf, lambda r: images / r, pdf)


def test_flattened_has_no_annotations_but_shows_them(setup, tmp_path):
    pdf, images, doc, _ = setup
    out = tmp_path / "flat.pdf"
    export.write(doc, pdf, lambda r: images / r, out, mode="flattened")
    res = pymupdf.open(out)
    assert res.page_count == 4
    assert all(len(list(p.annots())) == 0 for p in res)
    # highlight colour is now in the page pixels
    pix = res[0].get_pixmap(clip=pymupdf.Rect(80, 62, 90, 70))
    r, g, b = pix.pixel(2, 2)
    assert r > 200 and g > 200 and b < 200


def test_bundle_embeds_project_and_images(setup, tmp_path):
    pdf, images, doc, _ = setup
    out = tmp_path / "b.cyanide.pdf"
    export.write(doc, pdf, lambda r: images / r, out, mode="bundle", embed=b'{"x":1}')
    res = pymupdf.open(out)
    names = res.embfile_names()
    assert export.EMBED_PROJECT in names
    assert any(n.startswith(export.EMBED_IMAGE_PREFIX) for n in names)
    assert res.embfile_get(export.EMBED_PROJECT) == b'{"x":1}'
    assert "Stamp" in [t for t, _ in _annots(res[1])]


def test_rotated_page_image_is_upright(tmp_path):
    import hashlib
    base = pymupdf.open()
    base.new_page(width=400, height=600).set_rotation(90)
    base.save(tmp_path / "rot.pdf")
    png = red_over_blue_png()
    ref = hashlib.sha256(png).hexdigest() + ".png"
    (tmp_path / ref).write_bytes(png)
    doc = Document.new("0" * 64, "rot.pdf", 1)
    # model coords are unrotated; choose the rect that appears at display (100..300, 100..300)
    from cyanide.ui.layout import PageSpec
    spec = PageSpec(400, 600, 90)
    a = spec.from_display(Point(100, 100))
    b = spec.from_display(Point(300, 300))
    doc.add(ImageAnnot(page_id="src-0", rect=Rect.from_points(a, b), image_ref=ref))
    out = tmp_path / "rot-out.pdf"
    export.write(doc, tmp_path / "rot.pdf", lambda r: tmp_path / r, out)
    pix = pymupdf.open(out)[0].get_pixmap()
    top = pix.pixel(200, 140)     # upper half of the image as displayed
    bottom = pix.pixel(200, 260)
    assert top[0] > 200 and top[2] < 80, top
    assert bottom[2] > 200 and bottom[0] < 80, bottom


def test_reordered_and_missing_source_pages(tmp_path):
    pdf = make_pdf(tmp_path / "base.pdf", pages=3)
    doc = Document(pdf_sha256="0" * 64, pdf_filename="base.pdf",
                   pages=[Page(id="a", source_index=2), Page(id="b", source_index=0),
                          Page(id="c", source_index=7)])
    out = tmp_path / "o.pdf"
    export.write(doc, pdf, lambda r: tmp_path / r, out)
    res = pymupdf.open(out)
    assert res.page_count == 3
    assert "Page 3:" in res[0].get_text() and "Page 1:" in res[1].get_text()
    assert res[2].get_text().strip() == ""
    io  # silence unused import linters
