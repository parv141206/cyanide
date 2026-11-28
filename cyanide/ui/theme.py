"""Colours the canvas paints itself (the rest is in style.css)."""

from __future__ import annotations

from dataclasses import dataclass

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk  # noqa: E402


def rgba(spec: str, alpha: float | None = None) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(spec)
    if alpha is not None:
        c.alpha = alpha
    return c


@dataclass(frozen=True)
class CanvasTheme:
    desk: Gdk.RGBA
    paper: Gdk.RGBA
    shadow_near: Gdk.RGBA
    shadow_far: Gdk.RGBA
    rule: Gdk.RGBA          # lines on lined/grid blank pages
    accent: Gdk.RGBA
    accent_soft: Gdk.RGBA
    hover: Gdk.RGBA
    error: Gdk.RGBA


LIGHT = CanvasTheme(
    desk=rgba("#f6f3ee"),
    paper=rgba("#ffffff"),
    shadow_near=rgba("rgba(70, 50, 30, 0.10)"),
    shadow_far=rgba("rgba(70, 50, 30, 0.09)"),
    rule=rgba("rgba(120, 140, 170, 0.35)"),
    accent=rgba("#c8785a"),
    accent_soft=rgba("rgba(200, 120, 90, 0.14)"),
    hover=rgba("rgba(200, 120, 90, 0.45)"),
    error=rgba("#b8573c"),
)

DARK = CanvasTheme(
    desk=rgba("#262321"),
    paper=rgba("#fbfaf7"),
    shadow_near=rgba("rgba(0, 0, 0, 0.30)"),
    shadow_far=rgba("rgba(0, 0, 0, 0.32)"),
    rule=rgba("rgba(120, 140, 170, 0.40)"),
    accent=rgba("#d9906f"),
    accent_soft=rgba("rgba(217, 144, 111, 0.18)"),
    hover=rgba("rgba(217, 144, 111, 0.55)"),
    error=rgba("#e07a5f"),
)


def current() -> CanvasTheme:
    gi.require_version("Adw", "1")
    from gi.repository import Adw
    return DARK if Adw.StyleManager.get_default().get_dark() else LIGHT
