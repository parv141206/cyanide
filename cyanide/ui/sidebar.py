"""Sidebar: page thumbnails, the PDF's outline, and find-in-document."""

from __future__ import annotations

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk  # noqa: E402

from ..model.geometry import Rect  # noqa: E402
from . import annot_render  # noqa: E402
from .render_service import RenderService  # noqa: E402

log = logging.getLogger(__name__)

THUMB_W = 132          # logical px
MAX_OUTLINE_INDENT = 4
FIND_BATCH = 4         # pages searched per idle tick (keeps the UI responsive)


def _vscroll(child: Gtk.Widget) -> Gtk.ScrolledWindow:
    """Vertical scrolling whose *width* never depends on the content
    (EXTERNAL: no horizontal scrollbar, and no minimum width propagated)."""
    return Gtk.ScrolledWindow(child=child, vexpand=True,
                              hscrollbar_policy=Gtk.PolicyType.EXTERNAL)


class OutlineItem(GObject.Object):
    def __init__(self, node) -> None:
        super().__init__()
        self.node = node


class PageItem(GObject.Object):
    def __init__(self, index: int) -> None:
        super().__init__()
        self.index = index


# --------------------------------------------------------------- thumbnails

class ThumbPaint(Gtk.Widget):
    __gtype_name__ = "CyanideThumbPaint"

    def __init__(self, sidebar: "Sidebar") -> None:
        super().__init__()
        self.sidebar = sidebar
        self.index = -1

    def do_measure(self, orientation, for_size):
        spec = self._spec()
        if orientation == Gtk.Orientation.HORIZONTAL or spec is None:
            return THUMB_W, THUMB_W, -1, -1
        w, h = spec.display_size
        th = round(THUMB_W * h / max(w, 1))
        return th, th, -1, -1

    def _spec(self):
        pages = self.sidebar.view.canvas.pages
        return pages[self.index].spec if 0 <= self.index < len(pages) else None

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        canvas = self.sidebar.view.canvas
        if not 0 <= self.index < len(canvas.pages):
            return
        page = canvas.pages[self.index]
        w, h = self.get_width(), self.get_height()
        t = canvas.theme
        rr = Gsk.RoundedRect()
        rr.init_from_rect(Graphene.Rect().init(0, 0, w, h), 6)
        snapshot.append_outset_shadow(rr, t.shadow_near, 0, 1, 0, 4)
        snapshot.push_rounded_clip(rr)
        snapshot.append_color(t.paper, Graphene.Rect().init(0, 0, w, h))
        if page.source_index is not None:
            got = self.sidebar.thumbs.best_texture(page.source_index)
            if got is not None:
                snapshot.append_scaled_texture(got[0], Gsk.ScalingFilter.TRILINEAR,
                                               Graphene.Rect().init(0, 0, w, h))
        annots = self.sidebar.view.session.doc.annotations_on(page.page_id) \
            if page.page_id and self.sidebar.view.session.doc.has_page(page.page_id) else []
        if annots or page.background != "plain":
            cr = snapshot.append_cairo(Graphene.Rect().init(0, 0, w, h))
            scale = w / page.spec.display_size[0]
            if page.source_index is None and page.background != "plain":
                _draw_rules(cr, page.background, page.spec, scale)
            cr.transform(annot_render.page_matrix(page.spec, 0, 0, scale))
            annot_render.draw_all(cr, annots, page.spec, self.sidebar.view.images)
        snapshot.pop()


def _draw_rules(cr, background: str, spec, scale: float) -> None:
    w, h = spec.width * scale, spec.height * scale
    cr.set_source_rgba(0.47, 0.55, 0.67, 0.35)
    cr.set_line_width(0.6)
    if background == "lined":
        y = 72 * scale
        while y < h - 36 * scale:
            cr.move_to(36 * scale, y)
            cr.line_to(w - 36 * scale, y)
            y += 24 * scale
    else:
        step = 14.17 * scale
        x = step
        while x < w:
            cr.move_to(x, 0)
            cr.line_to(x, h)
            x += step
        y = step
        while y < h:
            cr.move_to(0, y)
            cr.line_to(w, y)
            y += step
    cr.stroke()


class ThumbCell(Gtk.Box):
    __gtype_name__ = "CyanideThumbCell"

    def __init__(self, sidebar: "Sidebar") -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                         halign=Gtk.Align.CENTER)
        self.add_css_class("thumb-cell")
        self.sidebar = sidebar
        self.paint = ThumbPaint(sidebar)
        frame = Gtk.Box()
        frame.add_css_class("thumb-frame")
        frame.append(self.paint)
        self.label = Gtk.Label()
        self.label.add_css_class("caption")
        self.label.add_css_class("dim-label")
        self.append(frame)
        self.append(self.label)
        rc = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        rc.connect("pressed", self._on_menu)
        self.add_controller(rc)

    def set_current(self, current: bool) -> None:
        if current:
            self.add_css_class("current")
        else:
            self.remove_css_class("current")

    def bind(self, index: int) -> None:
        self.paint.index = index
        self.set_current(index == self.sidebar.view.canvas.current_page)
        pages = self.sidebar.view.canvas.pages
        inserted = 0 <= index < len(pages) and pages[index].source_index is None
        self.label.set_label(f"{index + 1}" + ("  ·  added" if inserted else ""))
        self.paint.queue_resize()
        self.sidebar.thumb_bound(self)

    def _on_menu(self, g: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        self.sidebar.show_page_menu(self, self.paint.index, x, y)


# ------------------------------------------------------------------ sidebar

class Sidebar(Gtk.Box):
    __gtype_name__ = "CyanideSidebar"

    def __init__(self, view) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("cy-sidebar")
        self.add_css_class("sidebar-pane-content")
        self.view = view
        self.thumbs = RenderService(str(view.project.render_path), workers=1,
                                    hide_types=view.hide_types)
        self.thumbs.connect("page-rendered", lambda *_: self._redraw_thumbs())
        self._cells: set[ThumbCell] = set()
        self._want_timer = 0
        self._syncing = False
        self._pending_page: int | None = None
        self._page_sync_timer = 0
        self.connect("map", self._on_map)

        # Our own segmented control (styled in style.css): some GTK themes make
        # unselected Adw.ToggleGroup items invisible when the window is unfocused.
        self.switcher = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=10, margin_bottom=8,
                                spacing=2)
        self.switcher.add_css_class("sidebar-tabs")
        self.tab_buttons: dict[str, Gtk.ToggleButton] = {}
        group = None
        for name, icon, tip in (("pages", "view-grid-symbolic", "Pages"),
                                ("outline", "view-list-bullet-symbolic", "Outline"),
                                ("find", "edit-find-symbolic", "Find (Ctrl+F)")):
            b = Gtk.ToggleButton(icon_name=icon, tooltip_text=tip)
            if group is None:
                group = b
            else:
                b.set_group(group)
            b.connect("toggled", lambda btn, n=name: btn.get_active() and self._show(n))
            self.tab_buttons[name] = b
            self.switcher.append(b)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=150, vexpand=True)
        self.append(self.switcher)
        self.append(self.stack)

        self.stack.add_named(self._build_pages(), "pages")
        self.stack.add_named(self._build_outline(), "outline")
        self.stack.add_named(self._build_find(), "find")
        self.tab_buttons["pages"].set_active(True)

        view.canvas.connect("current-page-changed", self._on_current_page)
        view.connect("pages-changed", lambda *_: self.reload_pages())
        view.session.listeners.append(lambda _cmd: self._redraw_thumbs())
        view.canvas.painters.append(lambda snap, _c, _v: self._paint_hits(snap))

    def show_tab(self, name: str) -> None:
        self.tab_buttons[name].set_active(True)
        self._show(name)

    def _show(self, name: str) -> None:
        self.stack.set_visible_child_name(name)
        self._pending_page = self.view.canvas.current_page
        if not self._page_sync_timer:
            self._page_sync_timer = GLib.timeout_add(1, self._sync_page)

    # ------------------------------------------------------------ pages tab
    def _build_pages(self) -> Gtk.Widget:
        self.store = Gio.ListStore.new(PageItem)
        self.selection = Gtk.SingleSelection(model=self.store, autoselect=False,
                                             can_unselect=False)
        self.selection.connect("notify::selected", self._on_selected)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _f, item: item.set_child(ThumbCell(self)))
        factory.connect("bind", lambda _f, item: item.get_child().bind(item.get_item().index))
        factory.connect("unbind", lambda _f, item: self._cells.discard(item.get_child()))
        self.list = Gtk.ListView(model=self.selection, factory=factory, single_click_activate=False)
        self.list.add_css_class("navigation-sidebar")
        self.list.add_css_class("thumb-list")
        sw = _vscroll(self.list)
        self.reload_pages()
        return sw

    def reload_pages(self) -> None:
        self._syncing = True
        try:
            n = len(self.view.canvas.pages)
            self.store.splice(0, self.store.get_n_items(), [PageItem(i) for i in range(n)])
            self.selection.set_selected(min(self.view.canvas.current_page, max(0, n - 1)))
        finally:
            self._syncing = False

    def thumb_bound(self, cell: ThumbCell) -> None:
        self._cells.add(cell)
        if not self._want_timer:
            self._want_timer = GLib.timeout_add(60, self._request_thumbs)

    def _request_thumbs(self) -> bool:
        self._want_timer = 0
        pages = self.view.canvas.pages
        ds = self.get_scale_factor()
        wants = []
        for cell in sorted(self._cells, key=lambda c: c.paint.index):
            i = cell.paint.index
            if 0 <= i < len(pages) and pages[i].source_index is not None:
                dw = pages[i].spec.display_size[0]
                wants.append((pages[i].source_index, round(THUMB_W * ds / dw, 4)))
        self.thumbs.want(wants)
        return False

    def _redraw_thumbs(self) -> None:
        for c in list(self._cells):
            c.paint.queue_draw()

    def _on_selected(self, sel: Gtk.SingleSelection, _p) -> None:
        if self._syncing:
            return
        i = sel.get_selected()
        if i != Gtk.INVALID_LIST_POSITION:
            self.view.canvas.scroll_to_page(i)

    def _on_current_page(self, _canvas, i: int) -> None:
        """Coalesced: while scrolling fast the page changes often; sync the
        sidebar at most every ~150 ms and only the visible tab."""
        self._pending_page = i
        if not self._page_sync_timer:
            self._page_sync_timer = GLib.timeout_add(150, self._sync_page)

    def _sync_page(self) -> bool:
        self._page_sync_timer = 0
        i = self._pending_page
        if i is None or not self.get_mapped():
            return False  # hidden: done when shown (see _on_map)
        tab = self.stack.get_visible_child_name()
        if tab == "outline":
            self._sync_outline(i)
        for c in self._cells:
            c.set_current(c.paint.index == i)
        if tab == "pages":
            self._sync_thumb_selection(i)
        return False

    def _on_map(self, *_a) -> None:
        if self._pending_page is None:
            self._pending_page = self.view.canvas.current_page
        self._sync_page()

    def _sync_thumb_selection(self, i: int) -> None:
        if self.selection.get_selected() == i:
            return
        self._syncing = True
        try:
            self.selection.set_selected(i)
            if self.get_mapped():
                self.list.scroll_to(i, Gtk.ListScrollFlags.NONE, None)
        finally:
            self._syncing = False

    def show_page_menu(self, cell: ThumbCell, index: int, x: float, y: float) -> None:
        self.view.menu_page = index
        menu = Gio.Menu()
        after = Gio.Menu()
        before = Gio.Menu()
        for label, bg in (("Plain", "plain"), ("Lined", "lined"), ("Grid", "grid")):
            after.append(label, f"doc.insert-after::{bg}")
            before.append(label, f"doc.insert-before::{bg}")
        insert = Gio.Menu()
        insert.append_submenu("Insert Blank Page After", after)
        insert.append_submenu("Insert Blank Page Before", before)
        menu.append_section(None, insert)
        if self.view.editor.can_delete_page(index):
            delete = Gio.Menu()
            delete.append("Delete Page", "doc.delete-page")
            menu.append_section(None, delete)
        pop = Gtk.PopoverMenu.new_from_model(menu)
        pop.set_parent(cell)
        pop.set_has_arrow(False)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        pop.connect("closed", lambda p: GLib.idle_add(lambda: (p.unparent(), False)[1]))
        pop.popup()

    # ---------------------------------------------------------- outline tab
    def _build_outline(self) -> Gtk.Widget:
        from ..pdf.outline import build_tree, flatten
        try:
            toc = self.view.editor.text.document().get_toc(simple=True)
        except Exception:  # noqa: BLE001 — a broken outline shouldn't break the app
            log.exception("reading the outline failed")
            toc = []
        roots = build_tree(toc)
        self._outline_flat = flatten(roots)
        if not roots:
            page = Adw.StatusPage(icon_name="view-list-bullet-symbolic", title="No Outline",
                                  description="This PDF has no table of contents.")
            page.add_css_class("compact")
            return page
        root_store = Gio.ListStore.new(OutlineItem)
        for n in roots:
            root_store.append(OutlineItem(n))
        small = len(self._outline_flat) <= 40

        def children(item: "OutlineItem"):
            if not item.node.children:
                return None
            st = Gio.ListStore.new(OutlineItem)
            for c in item.node.children:
                st.append(OutlineItem(c))
            return st
        self.outline_model = Gtk.TreeListModel.new(root_store, False, small, children)
        self.outline_sel = Gtk.SingleSelection(model=self.outline_model, autoselect=False,
                                               can_unselect=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._outline_setup)
        factory.connect("bind", self._outline_bind)
        lv = Gtk.ListView(model=self.outline_sel, factory=factory, single_click_activate=True)
        lv.add_css_class("navigation-sidebar")
        lv.add_css_class("outline-list")
        lv.connect("activate", self._outline_activate)
        self.outline_view = lv
        return _vscroll(lv)

    def _outline_setup(self, _f, item: Gtk.ListItem) -> None:
        exp = Gtk.TreeExpander(indent_for_icon=True, indent_for_depth=True)
        box = Gtk.Box(spacing=8)
        title = Gtk.Label(xalign=0, hexpand=True, ellipsize=3, max_width_chars=1)
        num = Gtk.Label()
        num.add_css_class("dim-label")
        num.add_css_class("caption")
        num.add_css_class("numeric")
        box.append(title)
        box.append(num)
        exp.set_child(box)
        item.set_child(exp)

    def _outline_bind(self, _f, item: Gtk.ListItem) -> None:
        row = item.get_item()
        exp = item.get_child()
        exp.set_list_row(row)
        node = row.get_item().node
        box = exp.get_child()
        title, num = box.get_first_child(), box.get_last_child()
        title.set_label(node.title)
        title.set_tooltip_text(node.title)
        if row.get_depth() == 0:
            title.add_css_class("heading")
        else:
            title.remove_css_class("heading")
        num.set_label(str(node.page) if node.page > 0 else "")

    def _outline_activate(self, _lv, pos: int) -> None:
        row = self.outline_model.get_row(pos)
        if row is not None:
            node = row.get_item().node
            if node.page > 0:
                self._goto_source_page(node.page - 1)

    def _sync_outline(self, canvas_index: int) -> None:
        """Select the outline entry for the section being read."""
        if not getattr(self, "_outline_flat", None) or not hasattr(self, "outline_model"):
            return
        pages = self.view.canvas.pages
        src = None
        for k in range(canvas_index, -1, -1):  # nearest original page at or above
            if pages[k].source_index is not None:
                src = pages[k].source_index
                break
        if src is None:
            return
        best = -1
        for _ in range(4):  # descend: expand the section we're in, then look again
            best = -1
            for pos in range(self.outline_model.get_n_items()):  # visible rows only
                node = self.outline_model.get_row(pos).get_item().node
                if 0 < node.page <= src + 1:
                    best = pos
            if best < 0:
                return
            row = self.outline_model.get_row(best)
            kids = row.get_item().node.children
            if row.is_expandable() and not row.get_expanded() and any(
                    0 < c.page <= src + 1 for c in kids):
                row.set_expanded(True)
                continue
            break
        if best >= 0 and self.outline_sel.get_selected() != best:
            self.outline_sel.set_selected(best)
            if self.stack.get_visible_child_name() == "outline" and self.get_mapped():
                self.outline_view.scroll_to(best, Gtk.ListScrollFlags.NONE, None)

    def _goto_source_page(self, src: int) -> None:
        for i, p in enumerate(self.view.canvas.pages):
            if p.source_index == src:
                self.view.canvas.scroll_to_page(i)
                return

    # ------------------------------------------------------------- find tab
    def _build_find(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.entry = Gtk.SearchEntry(placeholder_text="Find in document", margin_start=10,
                                     margin_end=10)
        self.entry.set_key_capture_widget(None)
        self.entry.connect("search-changed", lambda e: self.search(e.get_text()))
        self.entry.connect("activate", lambda *_: self.step(+1))
        self.entry.connect("next-match", lambda *_: self.step(+1))
        self.entry.connect("previous-match", lambda *_: self.step(-1))
        self.entry.connect("stop-search", lambda *_: self.view.canvas.grab_focus())
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_find_key)
        self.entry.add_controller(keys)
        nav = Gtk.Box(spacing=4, margin_start=10, margin_end=10)
        self.status = Gtk.Label(xalign=0, hexpand=True)
        self.status.add_css_class("caption")
        self.status.add_css_class("dim-label")
        prev_b = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Previous (Shift+Enter)")
        next_b = Gtk.Button(icon_name="go-down-symbolic", tooltip_text="Next (Enter)")
        for b in (prev_b, next_b):
            b.add_css_class("flat")
        prev_b.connect("clicked", lambda *_: self.step(-1))
        next_b.connect("clicked", lambda *_: self.step(+1))
        nav.append(self.status)
        nav.append(prev_b)
        nav.append(next_b)
        self.results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.results.add_css_class("navigation-sidebar")
        self.results.connect("row-activated", lambda _b, row: self.select_hit(row.hit_index))
        box.append(self.entry)
        box.append(nav)
        box.append(_vscroll(self.results))
        self.hits: list[tuple[int, Rect]] = []
        self.current_hit = -1
        self._search_gen = 0
        return box

    def focus_find(self, text: str | None = None) -> None:
        self.show_tab("find")
        if text:
            self.entry.set_text(text)
        self.entry.grab_focus()
        self.entry.select_region(0, -1)

    def _on_find_key(self, _c, keyval: int, _code: int, state) -> bool:
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.SHIFT_MASK:
            self.step(-1)
            return True
        return False

    def search(self, query: str) -> None:
        self._search_gen += 1
        gen = self._search_gen
        self.hits = []
        self.current_hit = -1
        child = self.results.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.results.remove(child)
            child = nxt
        query = query.strip()
        self.view.canvas.queue_draw()
        if len(query) < 2:
            self.status.set_label("Type at least two letters" if query else "")
            return
        self.status.set_label("Searching…")
        pages = list(enumerate(self.view.canvas.pages))
        doc = self.view.editor.text.document()

        def tick() -> bool:
            if gen != self._search_gen:
                return False
            for _ in range(FIND_BATCH):
                if not pages:
                    self._search_done()
                    return False
                i, p = pages.pop(0)
                if p.source_index is None or p.source_index >= doc.page_count:
                    continue
                page = doc[p.source_index]
                for r in page.search_for(query):
                    rect = Rect(r.x0, r.y0, r.x1, r.y1)
                    self._add_hit(i, rect, self._snippet(p.source_index, rect, query))
            self.status.set_label(f"{len(self.hits)} found, searching…")
            return True
        GLib.idle_add(tick)

    def _snippet(self, src: int, rect: Rect, query: str) -> str:
        """The line around a hit, from the cached word boxes (pure Python —
        no extra PyMuPDF calls on the UI thread)."""
        words = self.view.editor.text.words(src)
        lines = {w.line for w in words if w.rect.intersects(rect.inflated(-0.5))}
        line = " ".join(w.text for w in words if w.line in lines)
        k = line.lower().find(query.lower())
        if k < 0:
            return line[:70]
        start = max(0, k - 28)
        end = min(len(line), k + len(query) + 32)
        return ("…" if start else "") + line[start:end] + ("…" if end < len(line) else "")

    def _add_hit(self, i: int, rect: Rect, snippet: str) -> None:
        idx = len(self.hits)
        self.hits.append((i, rect))
        row = Gtk.ListBoxRow()
        row.hit_index = idx
        vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=6, margin_end=6,
                     margin_top=4, margin_bottom=4)
        pl = Gtk.Label(label=f"Page {i + 1}", xalign=0, max_width_chars=1, hexpand=True)
        pl.add_css_class("caption-heading")
        # single line + ellipsis: wrapping labels inside a width-fraction sidebar
        # can ping-pong the size allocation forever
        sl = Gtk.Label(label=snippet, xalign=0, ellipsize=3, max_width_chars=1,
                       hexpand=True, tooltip_text=snippet)
        sl.add_css_class("caption")
        vb.append(pl)
        vb.append(sl)
        row.set_child(vb)
        self.results.append(row)
        if idx == 0:
            self.select_hit(0, scroll=True)

    def _search_done(self) -> None:
        n = len(self.hits)
        self.status.set_label("No matches" if n == 0 else
                              f"{self.current_hit + 1} of {n}" if self.current_hit >= 0 else f"{n} found")

    def step(self, delta: int) -> None:
        if not self.hits:
            return
        self.select_hit((self.current_hit + delta) % len(self.hits))

    def select_hit(self, k: int, scroll: bool = True) -> None:
        if not 0 <= k < len(self.hits):
            return
        self.current_hit = k
        row = self.results.get_row_at_index(k)
        if row is not None:
            self.results.select_row(row)
        i, rect = self.hits[k]
        canvas = self.view.canvas
        L = canvas.layout
        if scroll and i < len(L.rects):
            r = L.rect_from_page(i, rect)
            canvas.scroll_to_y(r.y0 - canvas.get_height() / 3)
        self.status.set_label(f"{k + 1} of {len(self.hits)}")
        canvas.queue_draw()

    def _paint_hits(self, snapshot: Gtk.Snapshot) -> None:
        if not self.hits:
            return
        from . import gpu_draw
        canvas = self.view.canvas
        L = canvas.layout
        vis = set(L.visible(canvas.scroll_y, canvas.scroll_y + canvas.get_height()))
        accent = canvas.theme.accent
        soft = gpu_draw.with_alpha(accent, 0.2)
        strong = gpu_draw.with_alpha(accent, 0.42)
        ring = gpu_draw.with_alpha(accent, 0.95)
        for k, (i, rect) in enumerate(self.hits):
            if i not in vis or i >= len(L.rects):
                continue
            r = L.rect_from_page(i, rect).inflated(1.5)
            cur = k == self.current_hit
            gpu_draw.outline_box(snapshot, r.x0, r.y0, r.width, r.height, 3,
                                 ring if cur else gpu_draw.with_alpha(accent, 0.0),
                                 1.5 if cur else 0.0, strong if cur else soft)

    def shutdown(self) -> None:
        self.thumbs.shutdown()

