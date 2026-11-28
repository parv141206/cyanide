"""The Export menu path inside the running app writes real files."""

import json

import pymupdf

from .gui_harness import needs_gui, run_app
from .helpers import make_pdf

pytestmark = needs_gui

SCRIPT = '''
import json
from pathlib import Path
from cyanide.model import TextAnnot
from cyanide.model.commands import AddAnnots
view.session.execute(AddAnnots((TextAnnot(page_id="src-0", text="exported note"),)))
res = {}
for mode in ("annotated", "flattened"):
    target = Path(OUT + "." + mode + ".pdf")
    win._run_export_job(view.project.export_job(target, mode), target,
                        lambda m=mode: res.__setitem__(m, True))
GLib.timeout_add(2500, lambda: (open(OUT, "w").write(json.dumps(res)), False)[1])
'''


def test_export_from_the_app(tmp_path):
    pdf = make_pdf(tmp_path / "doc.pdf", pages=2)
    out = tmp_path / "res.json"
    run_app(tmp_path, pdf, f"OUT = {str(out)!r}\n" + SCRIPT, settle_ms=3200)
    assert json.loads(out.read_text()) == {"annotated": True, "flattened": True}
    a = pymupdf.open(str(out) + ".annotated.pdf")
    assert [x.type[1] for x in a[0].annots()] == ["FreeText"]
    f = pymupdf.open(str(out) + ".flattened.pdf")
    text = " ".join(f[0].get_text().replace("\xa0", " ").split())
    assert not list(f[0].annots()) and "exported note" in text
