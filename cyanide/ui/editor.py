"""Glue between pointer/keyboard input, the active tool and the document."""

from __future__ import annotations

import logging
import time
from typing import Callable, Iterable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, GObject, Graphene, Gtk  # noqa: E402

from ..model.annotations import Annotation  # noqa: E402
from ..model.commands import Command, RemoveAnnots, UpdateAnnots  # noqa: E402
from ..model.document import DocumentError  # noqa: E402
from ..model.geometry import Point  # noqa: E402
from ..model.hittest import topmost  # noqa: E402
from ..pdf.textsnap import TextIndex  # noqa: E402
from . import annot_render  # noqa: E402
from .tools import DEFAULTS, PICK_PX, TOOL_CLASSES, TOOL_KEYS, Ptr, Tool  # noqa: E402

log = logging.getLogger(__name__)
AUTOSCROLL_EDGE = 28.0


class Editor(GObject.Object):
    __gsignals__ = {
        "tool-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "selection-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "history-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "options-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "hint": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, view, settings, save_settings: Callable[[], None]) -> None:
        super().__init__()
        self.view = view
        self.canvas = view.canvas
        self.session = view.session
        self.layer = view.layer
        self.settings = settings
        self._save_settings = save_settings
        self._settings_timer = 0
        self.text = TextIndex(view.project.render_path)
        self.tools: dict[str, Tool] = {cls.name: cls(self) for cls in TOOL_CLASSES}
        self.tool: Tool = self.tools.get(getattr(settings, "last_tool", "select"),
                                         self.tools["select"])
        self.selection: list[str] = []
        self.hover: str | None = None
        self._cursor = ""
        self._pan: tuple[float, float] | None = None
        self._drag_origin = (0.0, 0.0)
        self._last_ptr: Ptr | None = None
        self._autoscroll_id = 0
        self._last_hint = 0.0

        self.canvas.painters.append(lambda snap, _c, _v: self.tool.paint(snap))

        drag = Gtk.GestureDrag(button=0)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.canvas.add_controller(drag)
        self._drag = drag

        click = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
        click.connect("pressed", self._on_click)
        self.canvas.add_controller(click)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", lambda *_: self.set_hover(None))
        self.canvas.add_controller(motion)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        view.add_controller(keys)

        self.session.listeners.append(self._on_change)

    # ------------------------------------------------------------ geometry
    @property
    def doc(self):
        return self.session.doc

    @property
    def scale(self) -> float:
        return self.canvas.layout.scale

    def content(self, p: Ptr) -> tuple[float, float]:
        return p.x + self.canvas.scroll_x, p.y + self.canvas.scroll_y

    def page_at(self, p: Ptr) -> int | None:
        cx, cy = self.content(p)
        return self.canvas.layout.page_at(cx, cy)

    def to_page(self, i: int, p: Ptr) -> Point:
        cx, cy = self.content(p)
        return self.canvas.layout.to_page(i, cx, cy)

    def spec(self, i: int):
        return self.canvas.pages[i].spec

    def page_id(self, i: int) -> str:
        return self.canvas.pages[i].page_id

    def source_index(self, i: int) -> int | None:
        return self.canvas.pages[i].source_index

    def page_index_of(self, page_id: str) -> int | None:
        for i, p in enumerate(self.canvas.pages):
            if p.page_id == page_id:
                return i
        return None

    def clamp(self, i: int, pt: Point) -> Point:
        s = self.spec(i)
        return Point(min(max(pt.x, 0.0), s.width), min(max(pt.y, 0.0), s.height))

    def annot_at(self, p: Ptr, kinds: Iterable[str] | None = None,
                 slop: float = 0.0) -> Annotation | None:
        i = self.page_at(p)
        if i is None:
            return None
        pt = self.to_page(i, p)
        annots = self.doc.annotations_on(self.page_id(i))
        if kinds is not None:
            kinds = set(kinds)
            annots = [a for a in annots if a.kind in kinds]
        return topmost(annots, pt, (PICK_PX + slop) / self.scale)

    def visible_area(self) -> Graphene.Rect:
        return Graphene.Rect().init(self.canvas.scroll_x, self.canvas.scroll_y,
                                    max(1, self.canvas.get_width()),
                                    max(1, self.canvas.get_height()))

    def paint_on_page(self, snapshot: Gtk.Snapshot, i: int, fn) -> None:
        """Run ``fn(cr, spec)`` with cairo in page space for page ``i``."""
        L = self.canvas.layout
        if i is None or i >= len(L.rects):
            return
        r = L.rects[i]
        cr = snapshot.append_cairo(Graphene.Rect().init(r.x0, r.y0, r.width, r.height))
        spec = self.spec(i)
        cr.transform(annot_render.page_matrix(spec, r.x0, r.y0, L.scale))
        fn(cr, spec)

    # ---------------------------------------------------------------- state
    def redraw(self) -> None:
        self.canvas.queue_draw()

    def set_cursor(self, name: str) -> None:
        if name != self._cursor:
            self._cursor = name
            self.canvas.set_cursor_from_name(name)

    def set_hover(self, annot_id: str | None) -> None:
        if annot_id != self.hover:
            self.hover = annot_id
            self.redraw()

    def set_selection(self, ids: list[str]) -> None:
        ids = [i for i in ids if i in self.doc]
        if ids != self.selection:
            self.selection = ids
            self.emit("selection-changed")
            self.redraw()

    def selected(self) -> list[Annotation]:
        return [self.doc.get(i) for i in self.selection if i in self.doc]

    def set_tool(self, name: str) -> None:
        if name not in self.tools or self.tools[name] is self.tool:
            return
        self.view.text_editor.commit()
        self.tool.deactivate()
        if name != "select":
            self.set_selection([])
        self.tool = self.tools[name]
        self.tool.activate()
        self.set_cursor(self.tool.cursor)
        self.settings.last_tool = name
        self._schedule_settings_save()
        self.emit("tool-changed", name)
        self.redraw()

    def tool_options(self, name: str) -> dict:
        base = dict(DEFAULTS.get(name, {}))
        base.update(self.settings.tools.get(name, {}))
        return base

    def set_tool_option(self, name: str, key: str, value, notify: bool = True) -> None:
        """``notify=False`` for controls that stay on screen while being used
        (sliders, spin buttons) so the dock isn't rebuilt under the pointer."""
        self.settings.tools.setdefault(name, {})[key] = value
        self._schedule_settings_save()
        if notify:
            self.emit("options-changed", name)
        self.redraw()

    def _schedule_settings_save(self) -> None:
        if self._settings_timer:
            GLib.source_remove(self._settings_timer)
        self._settings_timer = GLib.timeout_add(600, self._flush_settings)

    def _flush_settings(self) -> bool:
        self._settings_timer = 0
        self._save_settings()
        return False

    def hint(self, text: str) -> None:
        now = time.monotonic()
        if now - self._last_hint > 4:
            self._last_hint = now
            self.emit("hint", text)

    # -------------------------------------------------------------- editing
    def execute(self, cmd: Command) -> bool:
        try:
            self.session.execute(cmd)
            return True
        except DocumentError as e:
            log.warning("command rejected: %s", e)
            self.hint("That change couldn’t be applied")
            return False

    def current_color(self) -> str | None:
        if self.tool.name == "select":
            sel = self.selected()
            return sel[0].color if sel else None
        return self.tool_options(self.tool.name).get("color")

    def apply_color(self, color: str) -> None:
        if self.tool.name == "select":
            sel = self.selected()
            if sel:
                new = []
                for a in sel:
                    b = a.recolored(color)
                    if getattr(b, "fill", None) is not None:
                        from dataclasses import replace
                        b = replace(b, fill=color)
                    new.append(b)
                self.execute(UpdateAnnots(tuple(sel), tuple(new), label="Recolour"))
            return
        if "color" in DEFAULTS.get(self.tool.name, {}):
            self.set_tool_option(self.tool.name, "color", color)

    def apply_text_style(self, size: float | None = None, family: str | None = None) -> None:
        """Change font size/family of the selected text boxes (one undo step)."""
        from dataclasses import replace
        texts = [a for a in self.selected() if a.kind == "text"]
        if not texts:
            return
        new = []
        for a in texts:
            fs = size if size is not None else a.font_size
            fam = family if family is not None else a.font_family
            h = annot_render.measure_text_height(a.text, fs, fam, a.rect.width)
            rect = type(a.rect)(a.rect.x0, a.rect.y0, a.rect.x1, a.rect.y0 + max(h, fs * 1.3))
            new.append(replace(a, font_size=fs, font_family=fam, rect=rect))
        if tuple(new) != tuple(texts):
            self.execute(UpdateAnnots(tuple(texts), tuple(new), label="Text style"))

    def delete_selection(self) -> None:
        ids = [i for i in self.selection if i in self.doc]
        if ids:
            self.execute(RemoveAnnots.of(self.doc, ids))
        self.set_selection([])

    def select_all_on_page(self) -> None:
        i = self.canvas.current_page
        if 0 <= i < len(self.canvas.pages):
            self.set_tool("select")
            self.set_selection([a.id for a in self.doc.annotations_on(self.page_id(i))])

    def undo(self) -> None:
        if self.view.text_editor.active:  # Ctrl+Z while typing undoes typing
            self.view.text_editor.buffer.undo()
            return
        if self.tool.busy:
            return
        try:
            self.session.undo()
        except DocumentError as e:
            log.warning("undo failed: %s", e)

    def redo(self) -> None:
        if self.view.text_editor.active:
            self.view.text_editor.buffer.redo()
            return
        if self.tool.busy:
            return
        try:
            self.session.redo()
        except DocumentError as e:
            log.warning("redo failed: %s", e)

    def edit_text(self, annot, is_new: bool) -> None:
        i = self.page_index_of(annot.page_id)
        if i is None:
            return
        self.view.text_editor.open(annot, is_new, i)

    def _on_change(self, _cmd: Command) -> None:
        live = [i for i in self.selection if i in self.doc]
        if live != self.selection:
            self.selection = live
            self.emit("selection-changed")
        self.emit("history-changed")

    # --------------------------------------------------------------- input
    def _ptr(self, gesture: Gtk.Gesture, x: float, y: float) -> Ptr:
        return Ptr(x, y, gesture.get_current_event_state())

    def _on_drag_begin(self, g: Gtk.GestureDrag, x: float, y: float) -> None:
        self._drag_origin = (x, y)
        button = g.get_current_button()
        if button == Gdk.BUTTON_MIDDLE:  # middle-drag pans
            self._pan = (self.canvas.scroll_x, self.canvas.scroll_y)
            self.set_cursor("grabbing")
            return
        if button != Gdk.BUTTON_PRIMARY:
            g.set_state(Gtk.EventSequenceState.DENIED)
            return
        g.set_state(Gtk.EventSequenceState.CLAIMED)
        self.canvas.grab_focus()
        if self.view.text_editor.active:
            self.view.text_editor.commit()
            if self.tool.name == "text":  # a click away just finishes editing
                return
        p = self._ptr(g, x, y)
        self._last_ptr = p
        self.tool.press(p)

    def _on_drag_update(self, g: Gtk.GestureDrag, dx: float, dy: float) -> None:
        x, y = self._drag_origin[0] + dx, self._drag_origin[1] + dy
        if self._pan is not None:
            if self.canvas.hadjustment:
                self.canvas.hadjustment.set_value(self._pan[0] - dx)
            if self.canvas.vadjustment:
                self.canvas.vadjustment.set_value(self._pan[1] - dy)
            return
        p = self._ptr(g, x, y)
        self._last_ptr = p
        self.tool.drag(p)
        self._maybe_autoscroll(p)

    def _on_drag_end(self, g: Gtk.GestureDrag, dx: float, dy: float) -> None:
        self._stop_autoscroll()
        if self._pan is not None:
            self._pan = None
            self.set_cursor(self.tool.cursor)
            return
        x, y = self._drag_origin[0] + dx, self._drag_origin[1] + dy
        self.tool.release(self._ptr(g, x, y))

    def _on_click(self, g: Gtk.GestureClick, n: int, x: float, y: float) -> None:
        if n == 2:
            self.tool.double_click(self._ptr(g, x, y))

    def _on_motion(self, ctl: Gtk.EventControllerMotion, x: float, y: float) -> None:
        if not self.tool.busy and self._pan is None:
            self.tool.motion(Ptr(x, y, ctl.get_current_event_state()))

    def _on_key(self, _ctl, keyval: int, _code: int, state: Gdk.ModifierType) -> bool:
        if self.view.text_editor.active:
            return False
        mods = state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK
                        | Gdk.ModifierType.SUPER_MASK)
        if keyval == Gdk.KEY_Escape and self.tool.busy:
            self.tool.cancel()
            return True
        if self.tool.key(keyval, state):
            return True
        if mods == Gdk.ModifierType.CONTROL_MASK and keyval in (Gdk.KEY_a, Gdk.KEY_A):
            self.select_all_on_page()
            return True
        if not mods:
            ch = chr(Gdk.keyval_to_unicode(keyval) or 0).lower()
            for name, key in TOOL_KEYS.items():
                if ch == key:
                    self.set_tool(name)
                    return True
            if keyval == Gdk.KEY_Escape and self.tool.name != "select":
                self.set_tool("select")
                return True
        return False

    # ------------------------------------------------------------ autoscroll
    def _maybe_autoscroll(self, p: Ptr) -> None:
        h = self.canvas.get_height()
        near = p.y < AUTOSCROLL_EDGE or p.y > h - AUTOSCROLL_EDGE
        if near and self.tool.busy and not self._autoscroll_id:
            self._autoscroll_id = self.canvas.add_tick_callback(self._autoscroll_tick)
        elif not near:
            self._stop_autoscroll()

    def _autoscroll_tick(self, *_a) -> bool:
        p = self._last_ptr
        if p is None or not self.tool.busy:
            self._autoscroll_id = 0
            return False
        h = self.canvas.get_height()
        if p.y < AUTOSCROLL_EDGE:
            step = -(AUTOSCROLL_EDGE - p.y) * 0.6
        elif p.y > h - AUTOSCROLL_EDGE:
            step = (p.y - (h - AUTOSCROLL_EDGE)) * 0.6
        else:
            self._autoscroll_id = 0
            return False
        self.canvas._move_by(0, step)
        self.tool.drag(p)  # same widget position, new document position
        return True

    def _stop_autoscroll(self) -> None:
        if self._autoscroll_id:
            self.canvas.remove_tick_callback(self._autoscroll_id)
            self._autoscroll_id = 0

    def close(self) -> None:
        self.text.close()
        if self._settings_timer:
            GLib.source_remove(self._settings_timer)
            self._flush_settings()
