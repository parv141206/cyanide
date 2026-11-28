# Cyanide

A calm, reliable PDF annotator for GNOME (GTK4 + libadwaita + PyMuPDF).

Your PDF is never modified. Notes are saved automatically and atomically,
with rotating backups and a crash journal, in one of two ways
(Preferences → Saving):

* **Single PDF** (default): `paper.cyanide.pdf` next to the original — a normal
  PDF whose annotations show in any viewer, with Cyanide's editable data
  embedded so it reopens fully editable. Nothing is written until you
  actually annotate. Working state lives in `~/.local/share/cyanide/bundles/`.
* **Separate Files**: `paper.pdf.annot.json` + `paper.pdf.annot/` next to the PDF.

Opening `paper.pdf` when `paper.cyanide.pdf` exists opens the annotated copy.

## Requirements (Arch Linux)

```sh
sudo pacman -S --needed python-gobject gtk4 libadwaita python-pymupdf python-pytest python-cairo
```

## Run (from the source tree)

```sh
python -m cyanide [file.pdf]
```

### Annotating

The floating bar at the bottom holds the tools. Click a tool to use it;
click it again (or right-click) for its options. The colour dot opens the
palette (Xournal++ colours plus your own — ＋ to add, right-click to remove).

| Key | Tool | Notes |
|---|---|---|
| V | Select | click, Shift-click, or drag a box; drag to move (onto another page too), handles to resize (Shift keeps aspect), Del to delete, arrows nudge, Enter edits text, double-click edits text |
| H | Highlight | snaps to text; where there's no text (or "Snap to text" is off) it's a freehand highlighter |
| U | Underline / Strikeout | snaps to text; pick the style in its options |
| P | Pen | smoothed freehand; Shift draws a straight line; width + smoothing in options |
| S | Shapes | line, arrow, rectangle, ellipse; Shift = 45° lines / squares / circles; optional fill |
| T | Text | click to add, click an existing box to edit; Esc or Ctrl+Enter finishes |
| E | Eraser | removes whatever you touch |
| X | Select Text | ordinary text selection; Ctrl+C copies; the dock turns it into a highlight/underline/strikeout |
| I | Image | insert an image file; Ctrl+V pastes images (or text, as a text box); you can also drop image files on a page |

Text boxes default to **Excalifont** (bundled; SIL Open Font License 1.1 —
see `cyanide/ui/fonts/OFL.txt`). Exported PDFs embed the font, so other
viewers show it too.

### Export and existing annotations

The **Export** button in the header writes a copy:

* **Annotated PDF** — your notes as real PDF annotations (editable in
  Okular, Papers, Acrobat…); images are placed into the page; text keeps its
  font (embedded).
* **Flattened PDF** — everything baked into the pages, for maximum
  compatibility.
* **Editable Copy (Save As)** — a `.cyanide.pdf` you can keep editing.

Annotations already in a PDF (highlights, underline/strikeout, ink, lines and
arrows, rectangles, ellipses, free text) are imported the first time you open
it and become editable; nothing is duplicated on export. Links, form fields,
stamps and sticky notes stay as they are.

### Xournal++ files

Open a `.xopp` (or drop it on the window) to import it: pen strokes become
ink, highlighter strokes become highlighter ink, text becomes text boxes,
images become image notes, and blank (plain/lined/graph) pages become
inserted pages. The background PDF is found where the `.xopp` says, or next
to it; if it has moved, Cyanide asks you to locate it. The result is saved as
`name.cyanide.pdf` next to the `.xopp`; the `.xopp` and its PDF are only read.

### Pages, outline and find

F9 (or the sidebar button) shows **Pages** (thumbnails; right-click to insert
a blank plain/lined/grid page before/after, or delete a page you inserted),
**Outline** (the PDF's table of contents) and **Find** (Ctrl+F; Enter /
Shift+Enter step through matches). Original PDF pages are never deleted.

Ctrl+Z / Ctrl+Shift+Z (or Ctrl+Y) undo and redo everything. Middle-drag pans.

Other shortcuts: Ctrl+O open · Ctrl+scroll / pinch zoom · Ctrl+= / Ctrl+- zoom ·
Ctrl+0 actual size · Ctrl+9 fit width · PgUp/PgDn/Space/Home/End scroll ·
Ctrl+N new window · Ctrl+W close · Ctrl+Q quit. You can also drop a PDF on the window.

Cyanide follows your GTK theme (including a custom `~/.config/gtk-4.0/gtk.css`);
the canvas reads its colours from the theme too. Preferences → Appearance can
switch to Cyanide's own warm palette instead.

## Tests

```sh
python -m pytest            # includes a headless GUI smoke test if mutter is installed
```

## Developer tools

```sh
python -m cyanide.devtools info|note|recover file.pdf   # inspect / repair a project
CYANIDE_LOG=info python -m cyanide file.pdf             # verbose logging
```
