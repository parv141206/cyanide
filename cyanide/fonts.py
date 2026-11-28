"""Font files for text boxes. No GTK.

Excalifont (SIL OFL 1.1, by Excalidraw) ships with Cyanide and is the default
text font. Other families are resolved to files through fontconfig so the
exported PDF can embed exactly the font you saw on screen.
"""

from __future__ import annotations

import functools
import shutil
import subprocess
from pathlib import Path

FONTS_DIR = Path(__file__).parent / "ui" / "fonts"
BUNDLED = {"Excalifont": FONTS_DIR / "Excalifont-Regular.ttf"}
DEFAULT_TEXT_FONT = "Excalifont"
GENERIC = {"sans": "Sans", "sans-serif": "Sans", "helv": "Sans", "": "Sans",
           "serif": "Serif", "monospace": "Monospace", "mono": "Monospace"}


def canonical(family: str) -> str:
    return GENERIC.get((family or "").lower(), family)


@functools.lru_cache(maxsize=64)
def font_file(family: str) -> Path | None:
    """A TrueType/OpenType file for ``family`` (bundled or via fc-match)."""
    family = canonical(family)
    if family in BUNDLED and BUNDLED[family].exists():
        return BUNDLED[family]
    if shutil.which("fc-match") is None:
        return None
    try:
        out = subprocess.run(["fc-match", "-f", "%{file}", f"{family}:style=Regular"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    p = Path(out)
    if p.suffix.lower() in (".ttf", ".otf", ".ttc") and p.exists():
        return p
    return None


def register_bundled_fonts() -> None:
    """Make bundled fonts available to Pango/GTK (process-local, nothing installed)."""
    import gi
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import PangoCairo
    fm = PangoCairo.FontMap.get_default()
    for path in BUNDLED.values():
        try:
            fm.add_font_file(str(path))
        except Exception:  # noqa: BLE001 — older Pango: fall back to system fonts
            pass
