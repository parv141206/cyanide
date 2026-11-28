"""The floating markup toolbar (bottom centre), its colour palette and the
small per-tool option popovers.

Click a tool to use it; click the *active* tool again (or right-click any
tool) for its options.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .editor import Editor  # noqa: E402
from .tools import PALETTE, TOOL_KEYS  # noqa: E402

TOOLS = [
    ("select", "cyanide-pointer-symbolic", "Select"),
    ("highlight", "cyanide-highlighter-symbolic", "Highlight"),
    ("underline", "format-text-underline-symbolic", "Underline / Strikeout"),
    ("pen", "document-edit-symbolic", "Pen"),
    ("shapes", "cyanide-shapes-symbolic", "Shapes"),
    ("text", "cyanide-text-symbolic", "Text"),
    ("eraser", "cyanide-eraser-symbolic", "Eraser"),
]
WIDTHS = {"pen": [1.0, 2.0, 3.5, 6.0, 10.0], "shapes": [1.0, 2.0, 3.5, 6.0],
          "highlight": [8.0, 14.0, 22.0]}
TEXT_SIZES = [10.0, 12.0, 14.0, 18.0, 24.0, 32.0]
SHAPES = [("line", "cyanide-line-symbolic", "Line"), ("arrow", "cyanide-arrow-symbolic", "Arrow"),
          ("rect", "cyanide-rect-symbolic", "Rectangle"),
          ("ellipse", "cyanide-ellipse-symbolic", "Ellipse")]


def _rgba(hex_: str) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(hex_)
    return c


def _hex(c: Gdk.RGBA) -> str:
    return "#%02x%02x%02x" % (round(c.red * 255), round(c.green * 255), round(c.blue * 255))


class ColorDot(Gtk.DrawingArea):
    """A filled circle with a hairline ring (so white/black show on any theme)."""

    def __init__(self, color: str | None, size: int = 20, selected: bool = False) -> None:
        super().__init__(content_width=size, content_height=size)
        self.color = color
        self.selected = selected
        self.set_draw_func(self._draw)

    def set_color(self, color: str | None, selected: bool | None = None) -> None:
        self.color = color
        if selected is not None:
            self.selected = selected
        self.queue_draw()

    def _draw(self, _a, cr, w: int, h: int) -> None:
        import math
        r = min(w, h) / 2 - 1.5
        fg = self.get_color()
        if self.color is None:  # "mixed / none": a ring only
            cr.arc(w / 2, h / 2, r - 1, 0, 2 * math.pi)
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.4)
            cr.set_line_width(1.5)
            cr.stroke()
            return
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
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=2,
                         halign=Gtk.Align.CENTER, valign=Gtk.Align.END)
        self.ed = editor
        self.app = app
        self.add_css_class("markup-bar")
        self.add_css_class("floating")

        self.undo_btn = self._icon_button("edit-undo-symbolic", "Undo (Ctrl+Z)", "win.undo")
        self.redo_btn = self._icon_button("edit-redo-symbolic", "Redo (Ctrl+Shift+Z)", "win.redo")
        self.append(self.undo_btn)
        self.append(self.redo_btn)
        self.append(self._sep())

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
            b.connect("clicked", self._on_tool_clicked, name)
            rclick = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            rclick.connect("pressed", lambda *_a, n=name: (self.ed.set_tool(n),
                                                            self.show_options(n)))
            b.add_controller(rclick)
            self.tool_buttons[name] = b
            self.append(b)

        self.append(self._sep())
        self.color_btn = Gtk.MenuButton(tooltip_text="Colour", direction=Gtk.ArrowType.UP)
        self.color_btn.add_css_class("tool")
        self.color_dot = ColorDot(None, 20)
        self.color_btn.set_child(self.color_dot)
        self.palette = Gtk.Popover()
        self.palette.add_css_class("palette-popover")
        self.palette.connect("show", lambda *_: self._build_palette())
        self.color_btn.set_popover(self.palette)
        self.append(self.color_btn)

        self.delete_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT,
                                            transition_duration=180)
        del_btn = self._icon_button("user-trash-symbolic", "Delete (Del)", None)
        del_btn.connect("clicked", lambda *_: self.ed.delete_selection())
        self.delete_revealer.set_child(del_btn)
        self.append(self.delete_revealer)

        self.options = Gtk.Popover(position=Gtk.PositionType.TOP)
        self.options.add_css_class("tool-options")

        editor.connect("tool-changed", lambda *_: self.sync())
        editor.connect("selection-changed", lambda *_: self.sync())
        editor.connect("options-changed", lambda *_: self.sync())
        editor.connect("history-changed", lambda *_: self._sync_history())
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

    def sync(self) -> None:
        name = self.ed.tool.name
        b = self.tool_buttons[name]
        if not b.get_active():
            b.set_active(True)  # programmatic (e.g. keyboard shortcut)
            self._just_activated = None
        color = self.ed.current_color()
        has_color = name != "eraser" and (name != "select" or bool(self.ed.selection))
        self.color_btn.set_sensitive(has_color)
        self.color_dot.set_color(color if has_color else None)
        self.delete_revealer.set_reveal_child(name == "select" and bool(self.ed.selection))
        self._sync_history()

    def _sync_history(self) -> None:
        h = self.ed.session.history
        self.undo_btn.set_tooltip_text(f"Undo {h.undo_label()} (Ctrl+Z)" if h.can_undo else "Undo")
        self.redo_btn.set_tooltip_text(f"Redo {h.redo_label()} (Ctrl+Shift+Z)" if h.can_redo
                                       else "Redo")

    # ------------------------------------------------------------- tools
    _just_activated: str | None = None

    def _on_tool_toggled(self, b: Gtk.ToggleButton, name: str) -> None:
        if b.get_active():
            self._just_activated = name
            if self.ed.tool.name != name:
                self.ed.set_tool(name)

    def _on_tool_clicked(self, b: Gtk.ToggleButton, name: str) -> None:
        # a click on the tool that was *already* active opens its options
        if self._just_activated == name:
            self._just_activated = None
            return
        self.show_options(name)

    def show_options(self, name: str) -> None:
        content = self._options_for(name)
        if content is None:
            return
        self.options.set_child(content)
        if self.options.get_parent() is not None:
            self.options.unparent()
        self.options.set_parent(self.tool_buttons[name])
        self.options.popup()

    def _options_for(self, name: str) -> Gtk.Widget | None:
        o = self.ed.tool_options(name)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class("options-box")
        if name == "highlight":
            box.append(self._switch_row("Snap to text", o.get("snap", True),
                                        lambda v: self.ed.set_tool_option(name, "snap", v),
                                        "Off: freehand highlighter everywhere"))
            box.append(self._caption("Freehand size"))
            box.append(self._widths(name, WIDTHS["highlight"], o["width"]))
        elif name == "underline":
            box.append(self._segmented(
                [("underline", "format-text-underline-symbolic", "Underline"),
                 ("strikeout", "format-text-strikethrough-symbolic", "Strikeout")],
                o.get("style", "underline"), lambda v: self.ed.set_tool_option(name, "style", v)))
        elif name == "pen":
            box.append(self._widths(name, WIDTHS["pen"], o["width"]))
            box.append(self._caption("Smoothing"))
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 0.9, 0.05)
            scale.set_value(o.get("smoothing", 0.5))
            scale.set_draw_value(False)
            scale.set_size_request(180, -1)
            scale.connect("value-changed",
                          lambda s: self.ed.set_tool_option(name, "smoothing", round(s.get_value(), 2)))
            box.append(scale)
        elif name == "shapes":
            box.append(self._segmented(SHAPES, o["shape"],
                                       lambda v: self.ed.set_tool_option(name, "shape", v)))
            box.append(self._widths(name, WIDTHS["shapes"], o["width"]))
            box.append(self._switch_row("Fill", o.get("fill", False),
                                        lambda v: self.ed.set_tool_option(name, "fill", v)))
            box.append(self._caption("Hold Shift for straight lines, squares and circles"))
        elif name == "text":
            box.append(self._caption("Size"))
            row = Gtk.Box(spacing=4)
            for size in TEXT_SIZES:
                b = Gtk.ToggleButton(label=f"{size:g}", active=abs(size - o["size"]) < 0.01)
                b.add_css_class("chip")
                b.connect("clicked", lambda _b, s=size: (self.ed.set_tool_option(name, "size", s),
                                                         self.options.popdown()))
                row.append(b)
            box.append(row)
        else:
            return None
        return box

    def _caption(self, text: str) -> Gtk.Label:
        lbl = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=28)
        lbl.add_css_class("caption")
        lbl.add_css_class("dim-label")
        return lbl

    def _switch_row(self, title: str, value: bool, cb, subtitle: str | None = None) -> Gtk.Widget:
        row = Gtk.Box(spacing=12)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        labels.append(Gtk.Label(label=title, xalign=0))
        if subtitle:
            labels.append(self._caption(subtitle))
        sw = Gtk.Switch(active=value, valign=Gtk.Align.CENTER)
        sw.connect("notify::active", lambda s, _p: cb(s.get_active()))
        row.append(labels)
        row.append(sw)
        return row

    def _segmented(self, items, current: str, cb) -> Gtk.Widget:
        row = Gtk.Box(spacing=4, halign=Gtk.Align.CENTER)
        row.add_css_class("segmented")
        group = None
        for value, icon, tip in items:
            b = Gtk.ToggleButton(icon_name=icon, tooltip_text=tip, active=value == current)
            b.add_css_class("chip")
            if group is None:
                group = b
            else:
                b.set_group(group)
            b.connect("toggled", lambda btn, v=value: btn.get_active() and cb(v))
            row.append(b)
        return row

    def _widths(self, name: str, widths: list[float], current: float) -> Gtk.Widget:
        row = Gtk.Box(spacing=4, halign=Gtk.Align.CENTER)
        group = None
        for w in widths:
            b = Gtk.ToggleButton(active=abs(w - current) < 0.01, tooltip_text=f"{w:g} pt")
            b.add_css_class("chip")
            dot = Gtk.DrawingArea(content_width=26, content_height=26)
            # readable sizes: thin strokes still get a visible dot
            dot.set_draw_func(self._width_dot, min(18.0, 3.0 + w * (1.4 if name != "highlight" else 0.7)))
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
        import math
        fg = area.get_color()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.9)
        cr.arc(w / 2, h / 2, max(1.2, size / 2), 0, 2 * math.pi)
        cr.fill()

    # ------------------------------------------------------------ palette
    def _build_palette(self) -> None:
        current = self.ed.current_color()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.add_css_class("options-box")
        outer.append(self._swatch_grid(PALETTE, current, removable=False))
        custom = list(self.app.settings.custom_colors)
        row = self._swatch_grid(custom, current, removable=True, add_button=True)
        outer.append(self._caption("Your colours — right-click to remove" if custom
                                   else "Your colours"))
        outer.append(row)
        self.palette.set_child(outer)

    def _swatch_grid(self, colors: list[str], current: str | None, removable: bool,
                     add_button: bool = False) -> Gtk.Widget:
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=6,
                           min_children_per_line=6, column_spacing=6, row_spacing=6,
                           homogeneous=True)
        for c in colors:
            b = Gtk.Button(tooltip_text=c)
            b.add_css_class("swatch")
            b.set_child(ColorDot(c, 26, selected=(current or "").lower() == c.lower()))
            b.connect("clicked", lambda _b, col=c: self._pick(col))
            if removable:
                rc = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
                rc.connect("pressed", lambda *_a, col=c: self._remove_custom(col))
                b.add_controller(rc)
            flow.append(b)
        if add_button:
            add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add a colour…")
            add.add_css_class("swatch")
            add.add_css_class("swatch-add")
            add.connect("clicked", lambda *_: self._choose_custom())
            flow.append(add)
        return flow

    def _pick(self, color: str) -> None:
        self.ed.apply_color(color)
        self.palette.popdown()
        self.sync()

    def _remove_custom(self, color: str) -> None:
        cc = self.app.settings.custom_colors
        if color in cc:
            cc.remove(color)
            self.app.save_settings()
            self._build_palette()

    def _choose_custom(self) -> None:
        self.palette.popdown()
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
            self._pick(color)
        dlg.choose_rgba(self.get_root(), initial, None, done)
