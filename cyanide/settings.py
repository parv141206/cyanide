"""User preferences (~/.config/cyanide/settings.json). No GTK.

Unknown or malformed values fall back to defaults; a broken settings file
never stops the app from starting.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .persistence.atomic import atomic_write

STORAGE_MODES = ("bundle", "sidecar")
APPEARANCES = ("system", "warm")
STYLES = ("system", "light", "dark")
_HEX = re.compile(r"^#[0-9a-f]{6}$")


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "cyanide"


@dataclass
class Settings:
    storage_mode: str = "bundle"      # default for PDFs opened for the first time
    appearance: str = "system"        # follow the GTK theme, or Cyanide's warm palette
    style: str = "system"             # light / dark / follow the system
    scroll_speed: float = 1.0         # user multiplier on top of the zoom-aware curve
    custom_colors: list[str] = field(default_factory=list)
    # per-tool options (colour, width, shape…); validated by the tools themselves
    tools: dict = field(default_factory=dict)
    blank_background: str = "plain"   # default for inserted pages: plain / lined / grid
    last_tool: str = "select"
    window_width: int = 1120
    window_height: int = 820
    window_maximized: bool = False

    @staticmethod
    def load(path: Path | None = None) -> "Settings":
        path = path or config_dir() / "settings.json"
        s = Settings()
        try:
            raw = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            return s
        if not isinstance(raw, dict):
            return s
        if raw.get("storage_mode") in STORAGE_MODES:
            s.storage_mode = raw["storage_mode"]
        if raw.get("appearance") in APPEARANCES:
            s.appearance = raw["appearance"]
        if raw.get("style") in STYLES:
            s.style = raw["style"]
        sp = raw.get("scroll_speed")
        if isinstance(sp, (int, float)) and not isinstance(sp, bool) and 0.25 <= sp <= 5:
            s.scroll_speed = float(sp)
        cc = raw.get("custom_colors")
        if isinstance(cc, list):
            s.custom_colors = [c.lower() for c in cc
                               if isinstance(c, str) and _HEX.match(c.lower())][:24]
        if isinstance(raw.get("tools"), dict):
            s.tools = {k: v for k, v in raw["tools"].items()
                       if isinstance(k, str) and isinstance(v, dict)}
        if raw.get("blank_background") in ("plain", "lined", "grid"):
            s.blank_background = raw["blank_background"]
        for k, lo, hi in (("window_width", 480, 10000), ("window_height", 400, 10000)):
            v = raw.get(k)
            if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi:
                setattr(s, k, v)
        if isinstance(raw.get("window_maximized"), bool):
            s.window_maximized = raw["window_maximized"]
        if isinstance(raw.get("last_tool"), str):
            s.last_tool = raw["last_tool"]
        return s

    def save(self, path: Path | None = None) -> None:
        path = path or config_dir() / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(asdict(self), indent=1).encode("utf-8"))
