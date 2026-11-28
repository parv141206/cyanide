"""Recently opened PDFs (~/.local/share/cyanide/recent.json). No GTK."""

from __future__ import annotations

import json
import time
from pathlib import Path

from ..persistence.atomic import atomic_write
from ..persistence.paths import data_home

MAX_RECENT = 12


def _file(home: Path | None = None) -> Path:
    return (home or data_home()) / "recent.json"


def load(home: Path | None = None) -> list[dict]:
    try:
        items = json.loads(_file(home).read_text("utf-8"))
        if not isinstance(items, list):
            return []
        return [i for i in items if isinstance(i, dict) and isinstance(i.get("path"), str)]
    except (OSError, ValueError):
        return []


def existing(home: Path | None = None) -> list[dict]:
    return [i for i in load(home) if Path(i["path"]).is_file()]


def add(path: Path | str, title: str = "", home: Path | None = None) -> None:
    path = str(Path(path).resolve())
    items = [i for i in load(home) if i["path"] != path]
    items.insert(0, {"path": path, "title": title, "opened": time.time()})
    f = _file(home)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(f, json.dumps(items[:MAX_RECENT], indent=1).encode("utf-8"))
    except OSError:
        pass  # recent files are a convenience; never fail an open over them


def remove(path: Path | str, home: Path | None = None) -> None:
    path = str(path)
    items = [i for i in load(home) if i["path"] != path]
    try:
        atomic_write(_file(home), json.dumps(items, indent=1).encode("utf-8"))
    except OSError:
        pass
