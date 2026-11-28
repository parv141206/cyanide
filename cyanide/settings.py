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
_HEX = re.compile(r"^#[0-9a-f]{6}$")


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "cyanide"


@dataclass
class Settings:
    storage_mode: str = "bundle"      # default for PDFs opened for the first time
    appearance: str = "system"        # follow the GTK theme, or Cyanide's warm palette
    custom_colors: list[str] = field(default_factory=list)
    # per-tool options (colour, width, shape…); validated by the tools themselves
    tools: dict = field(default_factory=dict)
    last_tool: str = "select"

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
        cc = raw.get("custom_colors")
        if isinstance(cc, list):
            s.custom_colors = [c.lower() for c in cc
                               if isinstance(c, str) and _HEX.match(c.lower())][:24]
        if isinstance(raw.get("tools"), dict):
            s.tools = {k: v for k, v in raw["tools"].items()
                       if isinstance(k, str) and isinstance(v, dict)}
        if isinstance(raw.get("last_tool"), str):
            s.last_tool = raw["last_tool"]
        return s

    def save(self, path: Path | None = None) -> None:
        path = path or config_dir() / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(asdict(self), indent=1).encode("utf-8"))
