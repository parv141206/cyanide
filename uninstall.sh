#!/usr/bin/env bash
# Remove the program. Your notes (.cyanide.pdf / .annot.json files, and
# ~/.local/share/cyanide/bundles) are NOT touched.
set -euo pipefail
APP_ID=io.github.cyanide.Cyanide
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
rm -rf "$DATA/cyanide/app" "$HOME/.local/bin/cyanide" \
       "$DATA/applications/$APP_ID.desktop" "$DATA/metainfo/$APP_ID.metainfo.xml" \
       "$DATA/icons/hicolor/scalable/apps/$APP_ID.svg" \
       "$DATA/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg"
command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA/applications" || true
echo "Cyanide removed. Your annotations were left untouched."
