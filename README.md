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

Shortcuts so far: Ctrl+O open · Ctrl+scroll / pinch zoom · Ctrl+= / Ctrl+- zoom ·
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
