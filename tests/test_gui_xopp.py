"""Opening a .xopp in the running app imports it."""

import pymupdf

from .gui_harness import needs_gui, run_app
from .helpers import make_pdf
from .test_xopp import make_xopp

pytestmark = needs_gui


def test_open_xopp_in_app(tmp_path):
    d = tmp_path / "n"
    d.mkdir()
    pdf = make_pdf(d / "lecture.pdf", pages=2)
    x = d / "lecture.xopp"
    make_xopp(x, str(pdf))
    out = tmp_path / "r.txt"
    run_app(tmp_path, x, f"open({str(out)!r}, 'w').write(str(len(view.session.doc)))\n",
            settle_ms=1500)
    assert out.read_text() == "9"
    bundle = d / "lecture.cyanide.pdf"
    assert pymupdf.open(bundle).page_count == 4  # written on close
