"""Dialogs and the start screen come up without errors."""

from .gui_harness import needs_gui, run_app
from .helpers import make_pdf

pytestmark = needs_gui


def test_dialogs_and_start_page(tmp_path):
    pdf = make_pdf(tmp_path / "doc.pdf", pages=1)
    out = tmp_path / "ok.txt"
    script = f'''
app.show_shortcuts()
app.show_about()
app.show_preferences()
win.close_document()
win._back_to_start()
open({str(out)!r}, "w").write(str(len(win.start_page.flow.observe_children())))
'''
    run_app(tmp_path, pdf, script)
    assert out.read_text() == "1"  # the PDF we just had open is listed as recent
