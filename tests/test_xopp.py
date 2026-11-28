"""Xournal++ (.xopp) import, with a sample file generated here."""

import base64
import gzip
import shutil
import subprocess

import pymupdf
import pytest

from cyanide import xopp
from cyanide.project import BUNDLE, Project, XoppMissingPdf

from .helpers import make_pdf


def tiny_png() -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), 0)
    pix.clear_with(200)
    return pix.tobytes("png")


def make_xopp(path, pdf_filename: str | None, pdf_pages: int = 2, gz: bool = True,
              broken: bool = True) -> None:
    img = base64.b64encode(tiny_png()).decode()
    pages = []
    for i in range(pdf_pages):
        bg = (f'<background type="pdf" domain="absolute" filename="{pdf_filename}" '
              f'pageno="{i + 1}ll"/>' if i == 0 else f'<background type="pdf" pageno="{i + 1}ll"/>')
        pages.append(f'''<page width="595.00" height="842.00">{bg}<layer>
<stroke tool="pen" color="#3333ccff" width="1.40 1.2 1.6 1.4">100 100 150 130 200 110 250 140</stroke>
<stroke tool="highlighter" color="#ffff007f" width="8.50">72 75 300 75</stroke>
<stroke tool="eraser" color="#ffffffff" width="5">10 10 20 20</stroke>
<text font="Sans" size="14.00" x="80" y="400" color="#ff0000ff">Hello from Xournal++
second line</text>
<image left="300" top="500" right="380" bottom="560">{img}</image>
{'<stroke tool="pen" color="#000000ff" width="2">not numbers</stroke>' if broken else ''}
</layer></page>''')
    pages.append('''<page width="595.00" height="842.00"><background type="solid" color="#ffffffff"
style="lined"/><layer><stroke tool="pen" color="#008000ff" width="2">50 50 90 90</stroke></layer></page>''')
    pages.append('''<page width="400.00" height="300.00"><background type="solid" color="#ffffffff"
style="graph"/><layer/></page>''')
    xml = ('<?xml version="1.0" standalone="no"?>\n<xournal creator="Xournal++ 1.2.2" '
           'fileversion="4"><title>test</title>' + "".join(pages) + "</xournal>")
    data = xml.encode()
    path.write_bytes(gzip.compress(data) if gz else data)


@pytest.fixture
def files(tmp_path):
    d = tmp_path / "notes"
    d.mkdir()
    pdf = make_pdf(d / "lecture.pdf", pages=2)
    x = d / "lecture.xopp"
    make_xopp(x, str(pdf))
    return pdf, x


def test_parse(files):
    _pdf, x = files
    doc = xopp.parse(x)
    assert len(doc.pages) == 4
    assert [p.pdf_page for p in doc.pages] == [0, 1, None, None]
    assert [p.background for p in doc.pages[2:]] == ["lined", "grid"]
    p0 = doc.pages[0]
    assert [s.tool for s in p0.strokes] == ["pen", "highlighter"]  # eraser dropped
    assert p0.strokes[0].width == pytest.approx((1.4 + 1.2 + 1.6 + 1.4) / 4)
    assert p0.strokes[1].alpha == pytest.approx(0x7F / 255)
    assert p0.texts[0].text == "Hello from Xournal++\nsecond line"
    assert p0.images[0].data == tiny_png()
    assert doc.skipped >= 2  # the broken stroke on each PDF page


def test_uncompressed_and_garbage(tmp_path):
    x = tmp_path / "plain.xopp"
    make_xopp(x, None, pdf_pages=0, gz=False)
    assert len(xopp.parse(x).pages) == 2
    bad = tmp_path / "bad.xopp"
    bad.write_bytes(gzip.compress(b"<not-closed"))
    with pytest.raises(xopp.XoppError):
        xopp.parse(bad)
    bad.write_bytes(b"\x1f\x8b\x08garbage")
    with pytest.raises(xopp.XoppError):
        xopp.parse(bad)


def test_import_creates_editable_single_file(files, home):
    pdf, x = files
    pdf_before, xopp_before = pdf.read_bytes(), x.read_bytes()
    p = Project.open(x, home=home)
    assert p.mode == BUNDLE and p.path == x.with_name("lecture.cyanide.pdf")
    doc = p.session.doc
    assert [pg.inserted for pg in doc.pages] == [False, False, True, True]
    assert [pg.background for pg in doc.pages if pg.inserted] == ["lined", "grid"]
    assert doc.pages[3].width == 400 and doc.pages[3].height == 300
    kinds = sorted(a.kind + ("-hl" if getattr(a, "highlighter", False) else "")
                   for a in doc.annotations())
    assert kinds == ["image", "image", "ink", "ink", "ink", "ink-hl", "ink-hl", "text", "text"]
    hl = next(a for a in doc.annotations() if getattr(a, "highlighter", False))
    assert hl.color == "#ffff00" and hl.opacity == pytest.approx(0x7F / 255, abs=0.01)
    pen = next(a for a in doc.annotations() if a.kind == "ink" and not a.highlighter)
    assert pen.strokes[0][0].x == pytest.approx(100) and pen.color == "#3333cc"
    img = next(a for a in doc.annotations() if a.kind == "image")
    assert p.session.image_path(img.image_ref).read_bytes() == tiny_png()
    assert any("Imported lecture.xopp" in n for n in p.notes)
    p.close()
    assert pdf.read_bytes() == pdf_before and x.read_bytes() == xopp_before  # read-only
    bundle = x.with_name("lecture.cyanide.pdf")
    res = pymupdf.open(bundle)
    assert res.page_count == 4
    assert sorted(a.type[1] for a in res[0].annots()) == ["FreeText", "Ink", "Ink", "Stamp"]
    # reopening the .xopp opens the earlier import instead of duplicating it
    q = Project.open(x, home=home)
    assert len(q.session.doc) == 9 and any("earlier import" in n for n in q.notes)
    q.close()


def test_pdf_found_next_to_xopp_after_moving(tmp_path, home):
    d = tmp_path / "a"
    d.mkdir()
    pdf = make_pdf(d / "slides.pdf", pages=2)
    x = d / "slides.xopp"
    make_xopp(x, "/somewhere/that/no/longer/exists/slides.pdf")
    p = Project.open(x, home=home)
    assert len(p.session.doc.pages) == 4
    p.close()
    assert pdf.exists()


def test_missing_pdf_asks_then_accepts_override(tmp_path, home):
    d = tmp_path / "b"
    d.mkdir()
    x = d / "orphan.xopp"
    make_xopp(x, "/nowhere/gone.pdf")
    with pytest.raises(XoppMissingPdf) as exc:
        Project.open(x, home=home)
    assert exc.value.written == "/nowhere/gone.pdf"
    elsewhere = make_pdf(tmp_path / "found-it.pdf", pages=2)
    p = Project.open(x, home=home, xopp_pdf=elsewhere)
    assert [pg.inserted for pg in p.session.doc.pages] == [False, False, True, True]
    p.close()


def test_notebook_without_pdf(tmp_path, home):
    x = tmp_path / "sketch.xopp"
    make_xopp(x, None, pdf_pages=0)
    p = Project.open(x, home=home)
    assert all(pg.inserted for pg in p.session.doc.pages)
    p.close()
    assert pymupdf.open(tmp_path / "sketch.cyanide.pdf").page_count == 2


XPP_SH = """
export XDG_RUNTIME_DIR=$(mktemp -d)
mutter --headless --wayland --no-x11 --virtual-monitor 1024x768 --wayland-display xpp >/dev/null 2>&1 &
M=$!
for i in $(seq 100); do [ -S $XDG_RUNTIME_DIR/xpp ] && break; sleep 0.1; done
WAYLAND_DISPLAY=xpp GDK_BACKEND=wayland timeout 60 xournalpp "$XOPP" -p "$OUT"
kill $M; rm -rf $XDG_RUNTIME_DIR
"""


@pytest.mark.skipif(not (shutil.which("xournalpp") and shutil.which("mutter")
                         and shutil.which("dbus-run-session")),
                    reason="needs Xournal++ and a headless mutter")
def test_sample_is_a_real_xopp(tmp_path):
    """Our generated sample opens and exports in Xournal++ itself."""
    pdf = make_pdf(tmp_path / "lecture.pdf", pages=2)
    x = tmp_path / "lecture.xopp"
    make_xopp(x, str(pdf), broken=False)
    out = tmp_path / "xpp.pdf"
    import os
    env = dict(os.environ, HOME=str(tmp_path), XOPP=str(x), OUT=str(out))
    subprocess.run(["dbus-run-session", "--", "bash", "-c", XPP_SH], env=env,
                   capture_output=True, text=True, timeout=120)
    assert out.exists(), "Xournal++ rejected the sample"
    assert pymupdf.open(out).page_count == 4
