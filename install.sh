#!/usr/bin/env bash
# Install Cyanide for the current user (no root needed).
#
#   ./install.sh                 install / update
#   ./install.sh --default-pdf   also make Cyanide the default PDF app
#
# Everything goes under ~/.local:
#   ~/.local/share/cyanide/app/            the program
#   ~/.local/bin/cyanide                   launcher
#   ~/.local/share/applications/…desktop   app grid + "Open With"
#   ~/.local/share/icons/hicolor/…         icons
set -euo pipefail

APP_ID=io.github.cyanide.Cyanide
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
PREFIX_BIN="$HOME/.local/bin"
DEST="$DATA/cyanide/app"
BIN="$PREFIX_BIN/cyanide"

need() { python3 -c "$1" 2>/dev/null || { echo "Missing: $2"; MISSING=1; }; }
MISSING=0
need "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1')" "gtk4 libadwaita python-gobject"
need "import pymupdf" "python-pymupdf"
need "import cairo" "python-cairo"
if [ "$MISSING" = 1 ]; then
  echo
  echo "Install the dependencies first:"
  echo "  sudo pacman -S --needed python-gobject gtk4 libadwaita python-pymupdf python-cairo"
  exit 1
fi

echo "Installing Cyanide to $DEST"
mkdir -p "$DEST.new" "$PREFIX_BIN" "$DATA/applications" "$DATA/metainfo" \
         "$DATA/icons/hicolor/scalable/apps" "$DATA/icons/hicolor/symbolic/apps"
cp -r "$SRC/cyanide" "$DEST.new/"
find "$DEST.new" -name '__pycache__' -prune -exec rm -rf {} +
# swap in atomically-ish so a running copy keeps working until restarted
rm -rf "$DEST.old"
[ -d "$DEST" ] && mv "$DEST" "$DEST.old"
mv "$DEST.new" "$DEST"
rm -rf "$DEST.old"

cat > "$BIN.tmp" <<LAUNCH
#!/bin/sh
export PYTHONPATH="$DEST\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m cyanide "\$@"
LAUNCH
chmod +x "$BIN.tmp"
mv "$BIN.tmp" "$BIN"

sed "s|@BIN@|$BIN|g" "$SRC/data/$APP_ID.desktop" > "$DATA/applications/$APP_ID.desktop"
cp "$SRC/data/$APP_ID.metainfo.xml" "$DATA/metainfo/"
cp "$SRC/data/icons/hicolor/scalable/apps/$APP_ID.svg" "$DATA/icons/hicolor/scalable/apps/"
cp "$SRC/data/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg" "$DATA/icons/hicolor/symbolic/apps/"

command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA/applications" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t -f "$DATA/icons/hicolor" || true

if [ "${1:-}" = "--default-pdf" ]; then
  xdg-mime default "$APP_ID.desktop" application/pdf
  echo "Cyanide is now the default app for PDFs."
fi

case ":$PATH:" in *":$PREFIX_BIN:"*) ;; *) echo "Note: add $PREFIX_BIN to your PATH to run 'cyanide' from a terminal.";; esac
echo "Done. Cyanide is in your app grid and in “Open With” for PDFs and .xopp files."
