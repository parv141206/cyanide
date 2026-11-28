"""Colours the canvas paints itself.

They are *read from the active GTK theme* (libadwaita variables, possibly
overridden by the user's gtk.css or by Cyanide's Warm palette) via hidden
probe widgets, so the canvas always matches the rest of the window.
"""

from __future__ import annotations

from dataclasses import dataclass

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

PROBES = ("desk", "fg", "accent", "view")


def rgba(spec: str, alpha: float | None = None) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(spec)
    if alpha is not None:
        c.alpha = alpha
    return c


def with_alpha(c: Gdk.RGBA, a: float) -> Gdk.RGBA:
    out = c.copy()
    out.alpha = a
    return out


def luminance(c: Gdk.RGBA) -> float:
    return 0.2126 * c.red + 0.7152 * c.green + 0.0722 * c.blue


@dataclass(frozen=True)
class CanvasTheme:
    desk: Gdk.RGBA
    paper: Gdk.RGBA
    fg: Gdk.RGBA
    shadow_near: Gdk.RGBA
    shadow_far: Gdk.RGBA
    rule: Gdk.RGBA          # lines on lined/grid blank pages
    accent: Gdk.RGBA
    accent_soft: Gdk.RGBA
    hover: Gdk.RGBA
    dark: bool

    @staticmethod
    def derive(desk: Gdk.RGBA, fg: Gdk.RGBA, accent: Gdk.RGBA) -> "CanvasTheme":
        dark = luminance(desk) < 0.45
        if dark:
            near, far = rgba("rgba(0,0,0,0.35)"), rgba("rgba(0,0,0,0.40)")
            paper = rgba("#fbfaf7")
        else:
            # tint the shadow with the desk hue for a warmer, softer look
            near = rgba(f"rgba({int(desk.red * 80)},{int(desk.green * 60)},{int(desk.blue * 40)},0.10)")
            far = with_alpha(near, 0.09)
            paper = rgba("#ffffff")
        return CanvasTheme(
            desk=desk, paper=paper, fg=fg, shadow_near=near, shadow_far=far,
            rule=rgba("rgba(120, 140, 170, 0.38)"),
            accent=accent, accent_soft=with_alpha(accent, 0.16),
            hover=with_alpha(accent, 0.55), dark=dark)


FALLBACK = CanvasTheme.derive(rgba("#f6f3ee"), rgba("#2d2621"), rgba("#c8785a"))


class ThemeProbe:
    """Hidden child widgets whose CSS ``color`` resolves to theme variables."""

    def __init__(self, parent: Gtk.Widget) -> None:
        self._probes: dict[str, Gtk.Widget] = {}
        for name in PROBES:
            w = Gtk.Label(visible=False)
            w.add_css_class(f"cy-probe-{name}")
            w.set_parent(parent)
            self._probes[name] = w
        self._key: tuple | None = None
        self._theme = FALLBACK

    def theme(self) -> CanvasTheme:
        colors = {n: w.get_color() for n, w in self._probes.items()}
        key = tuple((c.red, c.green, c.blue, c.alpha) for c in colors.values())
        if key != self._key:
            self._key = key
            desk = colors["desk"]
            if desk.alpha < 0.5:  # theme left the variable unset/transparent
                self._theme = FALLBACK
            else:
                desk.alpha = 1.0
                self._theme = CanvasTheme.derive(desk, colors["fg"], colors["accent"])
        return self._theme

    def unparent(self) -> None:
        for w in self._probes.values():
            w.unparent()
        self._probes.clear()
