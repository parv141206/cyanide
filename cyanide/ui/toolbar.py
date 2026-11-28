"""The floating markup toolbar (bottom centre).

Two stacked pills:
* the **options dock** (top) — always shows the active tool's colours and
  settings, so switching colour/size/font is one click;
* the **tool bar** (bottom) — undo/redo and the tools.
"""

from __future__ import annotations

import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from .editor import Editor  # noqa: E402
from .tools import PALETTE, TOOL_KEYS  # noqa: E402

TOOLS = [
    ("select", "cyanide-pointer-symbolic", "Select"),
    ("textselect", "cyanide-text-select-symbolic", "Select Text"),
    ("highlight", "cyanide-highlighter-symbolic", "Highlight"),
    ("underline", "format-text-underline-symbolic", "Underline / Strikeout"),
    ("pen", "document-edit-symbolic", "Pen"),
    ("shapes", "cyanide-shapes-symbolic", "Shapes"),
    ("text", "cyanide-text-symbolic", "Text"),
    ("eraser", "cyanide-eraser-symbolic", "Eraser"),
]
WIDTHS = {"pen": [1.0, 2.0, 3.5, 6.0, 10.0], "shapes": [1.0, 2.0, 3.5, 6.0],
          "highlight": [8.0, 14.0, 22.0]}
SHAPES = [("line", "cyanide-line-symbolic", "Line"), ("arrow", "cyanide-arrow-symbolic", "Arrow"),
          ("rect", "cyanide-rect-symbolic", "Rectangle"),
          ("ellipse", "cyanide-ellipse-symbolic", "Ellipse")]
FONTS = ["Excalifont", "Sans", "Serif", "Monospace"]
OTHER_FONT = "Other…"


def _rgba(hex_: str) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(hex_)
    return c


def _hex(c: Gdk.RGBA) -> str:
    return "#%02x%02x%02x" % (round(c.red * 255), round(c.green * 255), round(c.blue * 255))


class ColorDot(Gtk.DrawingArea):
    """A filled circle with a hairline ring (so white/black show on any theme)."""

    def __init__(self, color: str, size: int = 20, selected: bool = False) -> None:
        super().__init__(content_width=size, content_height=size)
        self.color = color
        self.selected = selected
        self.set_draw_func(self._draw)

    def _draw(self, _a, cr, w: int, h: int) -> None:
        r = min(w, h) / 2 - 1.5
        fg = self.get_color()
        c = _rgba(self.color)
        inner = r - (3 if self.selected else 0)
        cr.arc(w / 2, h / 2, inner, 0, 2 * math.pi)
        cr.set_source_rgba(c.red, c.green, c.blue, 1)
        cr.fill_preserve()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.22)
        cr.set_line_width(1)
        cr.stroke()
        if self.selected:
            cr.arc(w / 2, h / 2, r, 0, 2 * math.pi)
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.85)
            cr.set_line_width(1.6)
            cr.stroke()


class Toolbar(Gtk.Box):
    __gtype_name__ = "CyanideToolbar"

    def __init__(self, editor: Editor, app) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                         halign=Gtk.Align.CENTER, valign=Gtk.Align.END)
        self.ed = editor
        self.app = app
        self.add_css_class("markup-toolbar")
        self._building = False

        # --- options dock (rebuilt whenever the context changes)
        self.dock_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_UP,
                                          transition_duration=180)
        self.dock = Gtk.Box(spacing=4, halign=Gtk.Align.CENTER)
        self.dock.add_css_class("markup-bar")
        self.dock.add_css_class("options-dock")
        self.dock.add_css_class("floating")
        self.dock_revealer.set_child(self.dock)
        self.append(self.dock_revealer)

        # --- main bar
        bar = Gtk.Box(spacing=2, halign=Gtk.Align.CENTER)
        bar.add_css_class("markup-bar")
        bar.add_css_class("floating")
        self.append(bar)
        self.undo_btn = self._icon_button("edit-undo-symbolic", "Undo (Ctrl+Z)", "win.undo")
        self.redo_btn = self._icon_button("edit-redo-symbolic", "Redo (Ctrl+Shift+Z)", "win.redo")
        bar.append(self.undo_btn)
        bar.append(self.redo_btn)
        bar.append(self._sep())
        self.tool_buttons: dict[str, Gtk.ToggleButton] = {}
        group = None
        for name, icon, label in TOOLS:
            b = Gtk.ToggleButton(icon_name=icon,
                                 tooltip_text=f"{label} ({TOOL_KEYS[name].upper()})")
            b.add_css_class("tool")
            if group is None:
                group = b
            else:
                b.set_group(group)
            b.connect("toggled", self._on_tool_toggled, name)
            self.tool_buttons[name] = b
            bar.append(b)
        img = self._icon_button("insert-image-symbolic", "Insert Image… (I, or paste with Ctrl+V)",
                                None)
        img.connect("clicked", lambda *_: self.ed.choose_image())
        bar.append(img)
        self.delete_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT,
                                            transition_duration=180)
        del_box = Gtk.Box()
        del_box.append(self._sep())
        del_btn = self._icon_button("user-trash-symbolic", "Delete (Del)", None)
        del_btn.connect("clicked", lambda *_: self.ed.delete_selection())
        del_box.append(del_btn)
        self.delete_revealer.set_child(del_box)
        bar.append(self.delete_revealer)

        editor.connect("tool-changed", lambda *_: self.sync())
        editor.connect("selection-changed", lambda *_: self.sync())
        editor.connect("options-changed", lambda *_: self.sync())
        editor.connect("text-selection-changed", lambda *_: self.sync())
        editor.connect("history-changed", lambda *_: self._on_history())
        self.sync()

    # ----------------------------------------------------------- helpers
    def _icon_button(self, icon: str, tip: str, action: str | None) -> Gtk.Button:
        b = Gtk.Button(icon_name=icon, tooltip_text=tip)
        if action:
            b.set_action_name(action)
        b.add_css_class("tool")
        return b

    def _sep(self) -> Gtk.Widget:
        s = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        s.add_css_class("bar-sep")
        return s

    def _on_tool_toggled(self, b: Gtk.ToggleButton, name: str) -> None:
        if b.get_active() and self.ed.tool.name != name:
            self.ed.set_tool(name)

    def _on_history(self) -> None:
        h = self.ed.session.history
        self.undo_btn.set_tooltip_text(f"Undo {h.undo_label()} (Ctrl+Z)" if h.can_undo else "Undo")
        self.redo_btn.set_tooltip_text(f"Redo {h.redo_label()} (Ctrl+Shift+Z)" if h.can_redo
                                       else "Redo")

    # -------------------------------------------------------------- sync
    def sync(self) -> None:
        name = self.ed.tool.name
        b = self.tool_buttons[name]
        if not b.get_active():
            b.set_active(True)
        has_sel = name == "select" and bool(self.ed.selection)
        self.delete_revealer.set_reveal_child(has_sel)
        # Rebuild after the current signal emission: the clicked control may be
        # one we're about to replace.
        GLib.idle_add(self._rebuild_idle)
        self._on_history()

    def _rebuild_idle(self) -> bool:
        self._build_dock()
        return False

    def _build_dock(self) -> None:
        self._building = True
        try:
            child = self.dock.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.dock.remove(child)
                child = nxt
            sections = self._sections()
            for k, section in enumerate(sections):
                if k:
                    self.dock.append(self._sep())
                self.dock.append(section)
            self.dock_revealer.set_reveal_child(bool(sections))
        finally:
            self._building = False

    def _sections(self) -> list[Gtk.Widget]:
        name = self.ed.tool.name
        o = self.ed.tool_options(name)
        out: list[Gtk.Widget] = []
        if name == "select":
            sel = self.ed.selected()
            if not sel:
                return []
            out.append(self._swatches(self.ed.current_color()))
            texts = [a for a in sel if a.kind == "text"]
            if texts and len(texts) == len(sel):
                out.append(self._font_controls(texts[0].font_family, texts[0].font_size,
                                               lambda fam: self.ed.apply_text_style(family=fam),
                                               lambda sz: self.ed.apply_text_style(size=sz)))
            return out
        if name == "eraser":
            return []
        if name == "textselect":
            if self.ed.text_selection is None:
                return []
            row = Gtk.Box(spacing=2)
            for label, icon, cb in (
                    ("Copy", "edit-copy-symbolic", lambda: self.ed.copy_text_selection()),
                    ("Highlight", "cyanide-highlighter-symbolic",
                     lambda: self.ed.markup_text_selection("highlight")),
                    ("Underline", "format-text-underline-symbolic",
                     lambda: self.ed.markup_text_selection("underline")),
                    ("Strikeout", "format-text-strikethrough-symbolic",
                     lambda: self.ed.markup_text_selection("strikeout"))):
                b = Gtk.Button(tooltip_text=label, valign=Gtk.Align.CENTER)
                content = Adw.ButtonContent(icon_name=icon, label=label)
                b.set_child(content)
                b.add_css_class("chip")
                b.connect("clicked", lambda _b, f=cb: f())
                row.append(b)
            return [row]
        out.append(self._swatches(o.get("color")))
        if name == "highlight":
            out.append(self._toggle_chip("Snap to text (off: freehand everywhere)", "Snap",
                                         o.get("snap", True),
                                         lambda v: self.ed.set_tool_option(name, "snap", v)))
            out.append(self._widths(name, WIDTHS["highlight"], o["width"]))
        elif name == "underline":
            out.append(self._segmented(
                [("underline", "format-text-underline-symbolic", "Underline"),
                 ("strikeout", "format-text-strikethrough-symbolic", "Strikeout")],
                o.get("style", "underline"), lambda v: self.ed.set_tool_option(name, "style", v)))
        elif name == "pen":
            out.append(self._widths(name, WIDTHS["pen"], o["width"]))
            out.append(self._smoothing(o.get("smoothing", 0.5)))
            out.append(self._toggle_chip("Finish each stroke with an arrowhead", "Arrow",
                                         o.get("arrow", False),
                                         lambda v: self.ed.set_tool_option(name, "arrow", v)))
        elif name == "shapes":
            out.append(self._segmented(SHAPES, o["shape"],
                                       lambda v: self.ed.set_tool_option(name, "shape", v)))
            out.append(self._widths(name, WIDTHS["shapes"], o["width"]))
            out.append(self._toggle_chip("Fill the shape", "Fill", o.get("fill", False),
                                         lambda v: self.ed.set_tool_option(name, "fill", v)))
        elif name == "text":
            out.append(self._font_controls(
                o.get("font", "Excalifont"), o["size"],
                lambda fam: self.ed.set_tool_option(name, "font", fam, notify=False),
                lambda sz: self.ed.set_tool_option(name, "size", sz, notify=False)))
        return out

    # ---------------------------------------------------------- controls
    def _swatches(self, current: str | None) -> Gtk.Widget:
        row = Gtk.Box(spacing=0)
        cur = (current or "").lower()
        custom = list(self.app.settings.custom_colors)
        for c in PALETTE + [c for c in custom if c not in PALETTE]:
            b = Gtk.Button(tooltip_text=c)
            b.add_css_class("swatch")
            b.set_child(ColorDot(c, 22, selected=cur == c.lower()))
            b.connect("clicked", lambda _b, col=c: (self.ed.apply_color(col), self.sync()))
            if c in custom:
                b.set_tooltip_text(f"{c} — right-click to remove")
                rc = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
                rc.connect("pressed", lambda *_a, col=c: self._remove_custom(col))
                b.add_controller(rc)
            row.append(b)
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add your own colour…")
        add.add_css_class("swatch")
        add.add_css_class("swatch-add")
        add.connect("clicked", lambda *_: self._choose_custom())
        row.append(add)
        return row

    def _toggle_chip(self, tip: str, label: str, value: bool, cb) -> Gtk.Widget:
        b = Gtk.ToggleButton(label=label, active=value, tooltip_text=tip, valign=Gtk.Align.CENTER)
        b.add_css_class("chip")
        b.connect("toggled", lambda btn: cb(btn.get_active()))
        return b

    def _segmented(self, items, current: str, cb) -> Gtk.Widget:
        row = Gtk.Box(spacing=2)
        group = None
        for value, icon, tip in items:
            b = Gtk.ToggleButton(icon_name=icon, tooltip_text=tip, active=value == current,
                                 valign=Gtk.Align.CENTER)
            b.add_css_class("chip")
            if group is None:
                group = b
            else:
                b.set_group(group)
            b.connect("toggled", lambda btn, v=value: btn.get_active() and cb(v))
            row.append(b)
        return row

    def _widths(self, name: str, widths: list[float], current: float) -> Gtk.Widget:
        row = Gtk.Box(spacing=2)
        group = None
        for w in widths:
            b = Gtk.ToggleButton(active=abs(w - current) < 0.01, tooltip_text=f"{w:g} pt",
                                 valign=Gtk.Align.CENTER)
            b.add_css_class("chip")
            dot = Gtk.DrawingArea(content_width=22, content_height=22)
            dot.set_draw_func(self._width_dot,
                              min(16.0, 3.0 + w * (1.3 if name != "highlight" else 0.6)))
            b.set_child(dot)
            if group is None:
                group = b
            else:
                b.set_group(group)
            b.connect("toggled", lambda btn, v=w: btn.get_active()
                      and self.ed.set_tool_option(name, "width", v))
            row.append(b)
        return row

    @staticmethod
    def _width_dot(area, cr, w, h, size) -> None:
        fg = area.get_color()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.9)
        cr.arc(w / 2, h / 2, max(1.5, size / 2), 0, 2 * math.pi)
        cr.fill()

    def _smoothing(self, value: float) -> Gtk.Widget:
        box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER, tooltip_text="Stroke smoothing")
        lbl = Gtk.Label(label="Smooth")
        lbl.add_css_class("dim-label")
        lbl.add_css_class("caption")
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 0.9, 0.05)
        scale.set_value(value)
        scale.set_draw_value(False)
        scale.set_size_request(96, -1)
        # update the option without rebuilding the dock under the user's pointer
        scale.connect("value-changed", lambda s: self.ed.set_tool_option(
            "pen", "smoothing", round(s.get_value(), 2), notify=False))
        box.append(lbl)
        box.append(scale)
        return box

    def _font_controls(self, family: str, size: float, on_family, on_size) -> Gtk.Widget:
        box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        names = list(FONTS)
        if family not in names:
            names.append(family)
        names.append(OTHER_FONT)
        drop = Gtk.DropDown.new_from_strings(names)
        drop.set_selected(names.index(family))
        drop.set_tooltip_text("Font")

        def changed(d: Gtk.DropDown, _p) -> None:
            if self._building:
                return
            choice = names[d.get_selected()]
            if choice == OTHER_FONT:
                self._choose_font(on_family)
            elif choice != family:
                on_family(choice)
        drop.connect("notify::selected", changed)
        box.append(drop)

        adj = Gtk.Adjustment(value=size, lower=6, upper=96, step_increment=1, page_increment=4)
        spin = Gtk.SpinButton(adjustment=adj, digits=0, numeric=True, tooltip_text="Size (pt)",
                              valign=Gtk.Align.CENTER)
        spin.set_width_chars(3)
        spin.connect("value-changed", lambda s: (not self._building) and on_size(s.get_value()))
        box.append(spin)
        return box

    def _choose_font(self, on_family) -> None:
        dlg = Gtk.FontDialog(title="Choose a Font")

        def done(d: Gtk.FontDialog, res) -> None:
            try:
                fam = d.choose_family_finish(res)
            except GLib.Error:
                fam = None
            if fam is not None:
                on_family(fam.get_name())
            else:
                self.sync()  # cancelled: restore the dropdown
        dlg.choose_family(self.get_root(), None, None, done)

    # ------------------------------------------------------------ colours
    def _remove_custom(self, color: str) -> None:
        cc = self.app.settings.custom_colors
        if color in cc:
            cc.remove(color)
            self.app.save_settings()
            self.sync()

    def _choose_custom(self) -> None:
        dlg = Gtk.ColorDialog(title="Add a Colour", with_alpha=False)
        initial = _rgba(self.ed.current_color() or "#c8785a")

        def done(d: Gtk.ColorDialog, res) -> None:
            try:
                rgba = d.choose_rgba_finish(res)
            except GLib.Error:
                return
            color = _hex(rgba)
            cc = self.app.settings.custom_colors
            if color not in cc:
                cc.append(color)
                del cc[:-12]  # keep the 12 most recent
                self.app.save_settings()
            self.ed.apply_color(color)
            self.sync()
        dlg.choose_rgba(self.get_root(), initial, None, done)
