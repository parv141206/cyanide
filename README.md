# Cyanide

A calm, reliable PDF annotator for GNOME — GTK 4, libadwaita and PyMuPDF.

Highlight and underline text, draw with a smoothed pen, add shapes, text
boxes and images, insert blank pages, search, and export — while your
original PDF is never touched and every change is saved the moment you make it.

<p align="center">
  <img src="docs/screenshots/light.png" alt="Cyanide in light mode: highlights, handwritten notes and a freehand arrow on lecture notes" width="49%">
  <img src="docs/screenshots/dark.png" alt="Cyanide in dark mode" width="49%">
</p>

## Install (Arch Linux)

```sh
sudo pacman -S --needed python-gobject gtk4 libadwaita python-pymupdf python-cairo
./install.sh                # adds Cyanide to the app grid and "Open With"
./install.sh --default-pdf  # …and makes it the default PDF app
```

Everything goes under `~/.local` (no root). `./uninstall.sh` removes the
program and leaves all your notes alone. Running from the source tree also
works: `python -m cyanide [file.pdf]`.

## How your notes are stored

Your PDF is opened read-only and never modified. Preferences → Saving picks
how new documents are stored:

* **Single PDF** (default): `paper.cyanide.pdf` next to the original — an
  ordinary PDF whose annotations show in any viewer, with Cyanide's editable
  data embedded, so it reopens fully editable (even on another computer).
  Nothing is written until you actually annotate.
* **Separate Files**: `paper.pdf.annot.json` + `paper.pdf.annot/` next to the PDF.

Opening `paper.pdf` when `paper.cyanide.pdf` exists opens the annotated copy.

**Reliability.** Every change is appended to a crash journal (fsynced) before
it counts as done; the project file is rewritten atomically (temp file →
fsync → rename) about a second after you stop; 10 rotating backups are kept;
a damaged project file is never silently replaced — Cyanide offers the newest
good backup and keeps the damaged file. If the PDF itself changed since you
annotated it, a banner tells you. Closing, logging out or a crash never loses
work, and there is never a "save changes?" dialog.

## Using it

The floating bar at the bottom holds the tools; the bar above it always shows
the active tool's options (colours — the Xournal++ palette plus your own via
＋ — widths, shapes, fonts and sizes).

| Key | Tool | |
|---|---|---|
| V | Select | click / Shift-click / drag a box; drag to move (even onto another page); handles resize (Shift keeps proportions); Del deletes; arrows nudge; double-click or Enter edits text |
| X | Select Text | normal text selection; Ctrl+C copies; one click turns it into a highlight, underline or strikeout |
| H | Highlight | snaps to text; freehand where there is no text (or with Snap off) |
| U | Underline / Strikeout | snaps to text |
| P | Pen | smoothed freehand; Shift draws a straight line; **Arrow** chip ends each stroke with an arrowhead |
| S | Shapes | line, arrow, rectangle, ellipse; Shift = 45° / square / circle; optional fill |
| T | Text | click to add, click a box to edit; Esc finishes |
| E | Eraser | removes whatever you drag over |
| I | Image | insert an image; Ctrl+V pastes images (or text, as a text box); drop image files on a page |

Text boxes default to **Excalifont** (bundled, SIL Open Font License 1.1 —
`cyanide/ui/fonts/OFL.txt`); exported PDFs embed the font so other viewers
show it too.

**Sidebar (F9)** — Pages (thumbnails; right-click to insert a blank
plain/lined/grid page before/after or delete one you inserted), Outline
(collapsible; follows along as you read) and Find (Ctrl+F; Enter /
Shift+Enter step through matches).

**Export** (header button) — *Annotated PDF* (real annotations, editable in
Okular, Papers, Acrobat…), *Flattened PDF* (baked into the pages), or an
*Editable Copy* (Ctrl+Shift+S). Ctrl+S saves immediately and shows where.

**Existing annotations** in a PDF (highlights, underline/strikeout, ink,
lines/arrows, rectangles, ellipses, free text) are imported the first time
you open it and become editable — nothing is duplicated on export. Links,
form fields, stamps and sticky notes stay as they are.

**Xournal++** — open or drop a `.xopp`: pen strokes, highlighter, text,
images and blank pages are imported into `name.cyanide.pdf` next to it. If
the background PDF has moved, Cyanide asks you to locate it.

**Appearance** — Cyanide follows your GTK theme (including a custom
`~/.config/gtk-4.0/gtk.css`). Preferences offers Light / Dark / System, a
warm "paper on a desk" palette, scroll speed and the default blank-page style.

All shortcuts: **Ctrl+?**.

## Development

```sh
python -m venv --system-site-packages .venv && .venv/bin/pip install pytest
.venv/bin/python -m pytest          # ~100 tests; GUI tests run if mutter is installed
python -m cyanide.devtools info|note|recover file.pdf   # inspect / repair a project
CYANIDE_LOG=info python -m cyanide file.pdf             # verbose logging
```

Layout: `cyanide/model` (pure data model, commands, schema) ·
`cyanide/persistence` (atomic sidecar, journal, backups) · `cyanide/pdf`
(rendering, export, import, bundles — PyMuPDF only) · `cyanide/project.py`
(storage modes) · `cyanide/xopp.py` · `cyanide/ui` (everything GTK).
Page rendering and PDF writing run in separate processes so the UI stays smooth.
