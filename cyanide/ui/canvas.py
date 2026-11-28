"""The scrollable document canvas: pages floating on a warm desk.

Implements Gtk.Scrollable so it can live in a Gtk.ScrolledWindow (kinetic,
smooth touchpad scrolling for free) while only ever drawing what's visible.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import GLib, GObject, Graphene, Gsk, Gtk  # noqa: E402

from ..model.geometry import Point  # noqa: E402
from . import theme  # noqa: E402
from .layout import Layout, PageSpec, clamp_zoom  # noqa: E402
from .render_service import RenderService  # noqa: E402

ZOOM_STEP = 1.2


@dataclass(frozen=True)
class CanvasPage:
    spec: PageSpec
    source_index: int | None   # None → inserted blank page
    background: str = "plain"  # for blank pages


def grect(x: float, y: float, w: float, h: float) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, w, h)


def rounded(x: float, y: float, w: float, h: float, r: float) -> Gsk.RoundedRect:
    rr = Gsk.RoundedRect()
    rr.init_from_rect(grect(x, y, w, h), r)
    return rr


class DocumentCanvas(Gtk.Widget, Gtk.Scrollable):
    __gtype_name__ = "CyanideDocumentCanvas"

    __gsignals__ = {
        "current-page-changed": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "zoom-changed": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
    }

    hscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy,
                                      default=Gtk.ScrollablePolicy.MINIMUM)
    vscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy,
                                      default=Gtk.ScrollablePolicy.MINIMUM)

    def __init__(self) -> None:
        super().__init__()
        self._hadj: Gtk.Adjustment | None = None
        self._vadj: Gtk.Adjustment | None = None
        self.pages: list[CanvasPage] = []
        self.renderer: RenderService | None = None
        self.zoom = 1.0
        self.fit_width = True
        self.layout = Layout([], 1.0, 1)
        self._current = -1
        self._pointer: tuple[float, float] | None = None
        self._pinch_start = 1.0
        self._pinch_anchor = (0.0, 0.0)
        self._render_timer = 0
        self._alloc = (0, 0)
        self._probe = theme.ThemeProbe(self)
        self.theme = theme.FALLBACK
        # Extra painters (annotations, tool previews) drawn on top of pages,
        # in content coordinates: fn(snapshot, canvas, visible_page_indices)
        self.painters: list[Callable[[Gtk.Snapshot, "DocumentCanvas", range], None]] = []

        self.set_focusable(True)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.add_css_class("document-canvas")

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda _c, x, y: setattr(self, "_pointer", (x, y)))
        motion.connect("leave", lambda _c: setattr(self, "_pointer", None))
        self.add_controller(motion)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

        pinch = Gtk.GestureZoom()
        pinch.connect("begin", self._on_pinch_begin)
        pinch.connect("scale-changed", self._on_pinch)
        self.add_controller(pinch)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        from gi.repository import Adw
        sm = Adw.StyleManager.get_default()
        sm.connect("notify::dark", self._on_theme)
        sm.connect("notify::accent-color", self._on_theme)

    # ------------------------------------------------------- Scrollable
    @GObject.Property(type=Gtk.Adjustment)
    def hadjustment(self) -> Gtk.Adjustment | None:
        return self._hadj

    @hadjustment.setter
    def hadjustment(self, adj: Gtk.Adjustment | None) -> None:
        self._set_adj("_hadj", adj)

    @GObject.Property(type=Gtk.Adjustment)
    def vadjustment(self) -> Gtk.Adjustment | None:
        return self._vadj

    @vadjustment.setter
    def vadjustment(self, adj: Gtk.Adjustment | None) -> None:
        self._set_adj("_vadj", adj)

    def _set_adj(self, attr: str, adj: Gtk.Adjustment | None) -> None:
        old = getattr(self, attr)
        if old is not None:
            old.disconnect_by_func(self._on_adj_changed)
        setattr(self, attr, adj)
        if adj is not None:
            adj.connect("value-changed", self._on_adj_changed)
        self.queue_allocate()

    def _on_adj_changed(self, _adj: Gtk.Adjustment) -> None:
        self._update_current()
        self._schedule_render()
        self.queue_draw()

    @property
    def scroll_x(self) -> float:
        return self._hadj.get_value() if self._hadj else 0.0

    @property
    def scroll_y(self) -> float:
        return self._vadj.get_value() if self._vadj else 0.0

    # ------------------------------------------------------------- model
    def set_pages(self, pages: list[CanvasPage], renderer: RenderService | None) -> None:
        if self.renderer is not None and self.renderer is not renderer:
            self.renderer.disconnect_by_func(self._on_rendered)
        self.pages = pages
        if renderer is not None and renderer is not self.renderer:
            renderer.connect("page-rendered", self._on_rendered)
            renderer.connect("page-failed", self._on_rendered)
        self.renderer = renderer
        self._relayout(keep_anchor=True)

    def _on_rendered(self, _svc: RenderService, _index: int) -> None:
        self.queue_draw()

    def _on_theme(self, *_a: object) -> None:
        self.queue_draw()

    def do_dispose(self) -> None:
        if self._probe is not None:
            self._probe.unparent()
            self._probe = None

    # ------------------------------------------------------------ layout
    def do_measure(self, orientation: Gtk.Orientation, for_size: int) -> tuple[int, int, int, int]:
        return 100, 400, -1, -1

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        if (width, height) != self._alloc:
            self._alloc = (width, height)
            self._relayout(keep_anchor=True)

    def _specs(self) -> list[PageSpec]:
        return [p.spec for p in self.pages]

    def _relayout(self, keep_anchor: bool, anchor: tuple[float, float] | None = None,
                  ) -> None:
        """Recompute the layout, keeping the document point under ``anchor``
        (viewport coordinates; default: top-centre) fixed on screen."""
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return
        if anchor is None:
            anchor = (w / 2, 0.0)
        page_pt = None
        old = self.layout
        if keep_anchor and old.rects and self.pages:
            cx, cy = self.scroll_x + anchor[0], self.scroll_y + anchor[1]
            idx = old.page_at(cx, cy, slack=old.gap)
            if idx is None:
                idx = old.nearest_page(cy)
            if idx < len(old.rects) and idx < len(self.pages):
                page_pt = (idx, old.to_page(idx, cx, cy))
        if self.fit_width:
            self.zoom = Layout.fit_width_zoom(self._specs(), w)
        self.layout = Layout(self._specs(), self.zoom, w)
        x = y = 0.0
        if page_pt is not None and page_pt[0] < len(self.layout.rects):
            p = self.layout.from_page(page_pt[0], page_pt[1])
            x, y = p.x - anchor[0], p.y - anchor[1]
        elif not keep_anchor:
            x, y = self.scroll_x, self.scroll_y
        self._configure(x, y)
        self.emit("zoom-changed", self.zoom)
        self._update_current()
        self._schedule_render()
        self.queue_draw()

    def _configure(self, x: float, y: float) -> None:
        w, h = self.get_width(), self.get_height()
        L = self.layout
        if self._hadj:
            x = max(0.0, min(x, L.content_width - w))
            self._hadj.configure(x, 0, max(L.content_width, w), 40, w * 0.9, w)
        if self._vadj:
            y = max(0.0, min(y, L.content_height - h))
            self._vadj.configure(y, 0, max(L.content_height, h), 60, h * 0.9, h)

    def _update_current(self) -> None:
        if not self.layout.rects:
            return
        cur = self.layout.current_page(self.scroll_y, self.scroll_y + self.get_height())
        if cur != self._current:
            self._current = cur
            self.emit("current-page-changed", cur)

    @property
    def current_page(self) -> int:
        return max(0, self._current)

    # -------------------------------------------------------------- zoom
    def set_zoom(self, zoom: float, anchor: tuple[float, float] | None = None) -> None:
        zoom = clamp_zoom(zoom)
        self.fit_width = False
        if math.isclose(zoom, self.zoom, rel_tol=1e-4):
            return
        self._stop_kinetic()
        self.zoom = zoom
        self._relayout(keep_anchor=True, anchor=anchor or self._default_anchor())

    def _stop_kinetic(self) -> None:
        """Cancel any running kinetic (momentum) scroll. Otherwise GTK keeps
        animating from the pre-zoom position: the view jumps back, or races
        ahead in the rescaled document."""
        sw = self.get_parent()
        if isinstance(sw, Gtk.ScrolledWindow) and sw.get_kinetic_scrolling():
            sw.set_kinetic_scrolling(False)
            sw.set_kinetic_scrolling(True)

    def _default_anchor(self) -> tuple[float, float]:
        return self._pointer or (self.get_width() / 2, self.get_height() / 2)

    def zoom_in(self) -> None:
        self.set_zoom(self.zoom * ZOOM_STEP)

    def zoom_out(self) -> None:
        self.set_zoom(self.zoom / ZOOM_STEP)

    def zoom_reset(self) -> None:
        self.set_zoom(1.0)

    def set_fit_width(self) -> None:
        self._stop_kinetic()
        self.fit_width = True
        self._relayout(keep_anchor=True, anchor=(self.get_width() / 2, self.get_height() / 2))

    def _on_scroll(self, ctl: Gtk.EventControllerScroll, dx: float, dy: float) -> bool:
        from gi.repository import Gdk
        if not (ctl.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK):
            return False
        if ctl.get_unit() == Gdk.ScrollUnit.WHEEL:
            factor = ZOOM_STEP ** (-dy)
        else:  # smooth touchpad deltas (pixels)
            factor = math.exp(-dy * 0.01)
        self.set_zoom(self.zoom * factor)
        return True

    def _on_pinch_begin(self, gesture: Gtk.GestureZoom, _seq: object) -> None:
        self._pinch_start = self.zoom
        ok, x, y = gesture.get_bounding_box_center()
        self._pinch_anchor = (x, y) if ok else self._default_anchor()

    def _on_pinch(self, _gesture: Gtk.GestureZoom, scale: float) -> None:
        self.set_zoom(self._pinch_start * scale, anchor=self._pinch_anchor)

    # ---------------------------------------------------------- keyboard
    def _on_key(self, _ctl: Gtk.EventControllerKey, keyval: int, _code: int, state) -> bool:
        from gi.repository import Gdk
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        v = self._vadj
        if v is None:
            return False
        h = self.get_height()
        if keyval in (Gdk.KEY_Page_Down, Gdk.KEY_space):
            self.scroll_to_y(self.scroll_y + h * 0.9)
        elif keyval == Gdk.KEY_Page_Up:
            self.scroll_to_y(self.scroll_y - h * 0.9)
        elif keyval == Gdk.KEY_Down:
            self.scroll_to_y(self.scroll_y + 60)
        elif keyval == Gdk.KEY_Up:
            self.scroll_to_y(self.scroll_y - 60)
        elif keyval == Gdk.KEY_Home:
            self.scroll_to_y(0)
        elif keyval == Gdk.KEY_End:
            self.scroll_to_y(self.layout.content_height)
        else:
            return False
        return True

    def scroll_to_y(self, y: float) -> None:
        if self._vadj:
            self._vadj.set_value(max(0, min(y, self._vadj.get_upper() - self._vadj.get_page_size())))

    def scroll_to_page(self, index: int) -> None:
        if 0 <= index < len(self.layout.rects):
            self.scroll_to_y(self.layout.rects[index].y0 - self.layout.gap / 2)

    # ---------------------------------------------------------- coordinates
    def widget_to_content(self, x: float, y: float) -> tuple[float, float]:
        return x + self.scroll_x, y + self.scroll_y

    def page_point_at(self, x: float, y: float) -> tuple[int, Point] | None:
        cx, cy = self.widget_to_content(x, y)
        i = self.layout.page_at(cx, cy)
        if i is None:
            return None
        return i, self.layout.to_page(i, cx, cy)

    # ------------------------------------------------------------ render
    def device_scale(self) -> float:
        native = self.get_native()
        surface = native.get_surface() if native else None
        if surface is not None and hasattr(surface, "get_scale"):
            return surface.get_scale()
        return float(self.get_scale_factor())

    def render_scale(self, index: int) -> float:
        """PDF points → device pixels for page ``index``, chosen so the rendered
        width is a whole number of device pixels (drawn 1:1, never resampled)."""
        dw = self.layout.specs[index].display_size[0]
        px = max(1, round(dw * self.layout.scale * self.device_scale()))
        return round(px / dw, 6)

    def _schedule_render(self) -> None:
        # Coalesce: during a pinch/scroll burst ask for sharp pages once it settles.
        if self._render_timer:
            GLib.source_remove(self._render_timer)
        self._render_timer = GLib.timeout_add(120, self._request_render)

    def _request_render(self) -> bool:
        self._render_timer = 0
        if self.renderer is None or not self.layout.rects:
            return False
        y0, h = self.scroll_y, self.get_height()
        visible = list(self.layout.visible(y0, y0 + h))
        ahead = list(self.layout.visible(y0 - h, y0 + 2 * h))
        order = visible + [i for i in ahead if i not in visible]
        wants = []
        for i in order:
            src = self.pages[i].source_index
            if src is not None:
                wants.append((src, self.render_scale(i)))
        self.renderer.want(wants)
        return False

    # --------------------------------------------------------------- draw
    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        w, h = self.get_width(), self.get_height()
        if self._probe is not None:
            self.theme = self._probe.theme()  # cheap; follows live theme changes
        t = self.theme
        snapshot.append_color(t.desk, grect(0, 0, w, h))
        if not self.layout.rects:
            return
        sx, sy = self.scroll_x, self.scroll_y
        visible = self.layout.visible(sy - 40, sy + h + 40)
        snapshot.save()
        snapshot.translate(Graphene.Point().init(-sx, -sy))
        ds = self.device_scale()
        for i in visible:
            r = self.layout.rects[i]
            # snap to device pixels so text stays crisp
            x0 = round(r.x0 * ds) / ds
            y0 = round(r.y0 * ds) / ds
            pw = round(r.width * ds) / ds
            ph = round(r.height * ds) / ds
            self._draw_page(snapshot, i, x0, y0, pw, ph)
        for painter in self.painters:
            painter(snapshot, self, visible)
        snapshot.restore()

    def _draw_page(self, snapshot: Gtk.Snapshot, i: int, x: float, y: float,
                   w: float, h: float) -> None:
        t = self.theme
        page = self.pages[i]
        radius = 2.0
        rr = rounded(x, y, w, h, radius)
        # paper on a desk: a tight contact shadow plus a soft, wide one
        snapshot.append_outset_shadow(rr, t.shadow_far, 0, 6, 0, 22)
        snapshot.append_outset_shadow(rr, t.shadow_near, 0, 1, 0, 3)
        snapshot.push_rounded_clip(rr)
        snapshot.append_color(t.paper, grect(x, y, w, h))
        if page.source_index is None:
            self._draw_rules(snapshot, page, x, y, w, h)
        elif self.renderer is not None:
            got = self.renderer.best_texture(page.source_index)
            if got is not None:
                tex, scale = got
                ds = self.device_scale()
                if (abs(scale - self.render_scale(i)) / scale < 1e-3
                        and abs(tex.get_width() - w * ds) <= 2):
                    # exact: map texture pixels 1:1 onto device pixels
                    snapshot.append_scaled_texture(
                        tex, Gsk.ScalingFilter.NEAREST,
                        grect(x, y, tex.get_width() / ds, tex.get_height() / ds))
                else:  # interim: stretched copy while a sharp one renders
                    snapshot.append_scaled_texture(tex, Gsk.ScalingFilter.TRILINEAR,
                                                   grect(x, y, w, h))
            elif page.source_index in self.renderer.failed:
                snapshot.append_color(t.accent_soft, grect(x, y, w, h))
        snapshot.pop()

    def _draw_rules(self, snapshot: Gtk.Snapshot, page: CanvasPage, x: float, y: float,
                    w: float, h: float) -> None:
        if page.background == "plain":
            return
        s = self.layout.scale
        line = max(1.0, 0.6 * s) / max(1.0, self.device_scale())
        if page.background == "lined":
            step = 24 * s  # ~8.5 mm college rule
            top = y + 72 * s
            yy = top
            while yy < y + h - 36 * s:
                snapshot.append_color(self.theme.rule, grect(x + 36 * s, yy, w - 72 * s, line))
                yy += step
        else:  # grid, 5 mm
            step = 14.17 * s
            xx = x + step
            while xx < x + w:
                snapshot.append_color(self.theme.rule, grect(xx, y, line, h))
                xx += step
            yy = y + step
            while yy < y + h:
                snapshot.append_color(self.theme.rule, grect(x, yy, w, line))
                yy += step
