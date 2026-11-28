"""Main window: header bar, start page, and the open document."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from ..persistence import ProjectLocked, SidecarDamaged  # noqa: E402
from ..project import SIDECAR, BundleDamaged, Project, XoppMissingPdf  # noqa: E402
from ..persistence import backups as backups_mod  # noqa: E402
from . import recent  # noqa: E402
from .document_view import DocumentView  # noqa: E402

log = logging.getLogger(__name__)


class Window(Adw.ApplicationWindow):
    __gtype_name__ = "CyanideWindow"

    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="Cyanide")
        st = app.settings
        self.set_default_size(st.window_width, st.window_height)
        if st.window_maximized:
            self.maximize()
        self.set_size_request(360, 360)
        self.view: DocumentView | None = None
        self.pdf_path: Path | None = None
        self._opening = False
        self._closing = False

        # --- header bar
        self.header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title="Cyanide", subtitle="")
        self.header.set_title_widget(self.title)

        open_btn = Gtk.Button(icon_name="document-open-symbolic", tooltip_text="Open… (Ctrl+O)",
                              action_name="win.open")
        self.header.pack_start(open_btn)
        self.sidebar_btn = Gtk.ToggleButton(icon_name="sidebar-show-symbolic",
                                            tooltip_text="Pages, Outline & Find (F9)",
                                            sensitive=False)
        self.header.pack_start(self.sidebar_btn)

        export_menu = Gio.Menu()
        export_menu.append("Annotated PDF…", "win.export::annotated")
        export_menu.append("Flattened PDF…", "win.export::flattened")
        hint = Gio.Menu()
        hint.append("Editable Copy (Save As)…", "win.save-as")
        export_menu.append_section(None, hint)
        self.export_btn = Gtk.MenuButton(icon_name="document-send-symbolic",
                                         tooltip_text="Export", menu_model=export_menu,
                                         sensitive=False)

        menu = Gio.Menu()
        page_section = Gio.Menu()
        page_section.append("Find…", "win.find")
        page_section.append("Insert Blank Page", "win.insert-page")
        page_section.append("Delete Inserted Page", "win.delete-page")
        page_section.append("Insert Image…", "win.insert-image")
        file_section = Gio.Menu()
        file_section.append("Save Now", "win.save")
        file_section.append("Save As…", "win.save-as")
        menu.append_section(None, file_section)
        menu.append_section(None, page_section)
        section = Gio.Menu()
        section.append("New Window", "app.new-window")
        section.append("Preferences", "app.preferences")
        section.append("Keyboard Shortcuts", "app.shortcuts")
        menu.append_section(None, section)
        about = Gio.Menu()
        about.append("About Cyanide", "app.about")
        menu.append_section(None, about)
        main_menu = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                   tooltip_text="Main Menu", primary=True)
        self.header.pack_end(main_menu)
        self.header.pack_end(self.export_btn)

        self.save_status = Gtk.Label(label="Saved")
        self.save_status.add_css_class("save-status")
        self.header.pack_end(self.save_status)
        self._status_timer = 0

        # --- banner for "PDF changed since annotating"
        self.banner = Adw.Banner(revealed=False, button_label="Keep Annotations")
        self.banner.connect("button-clicked", self._accept_pdf_change)

        # --- content stack
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=200)
        self.stack.add_named(self._build_start_page(), "start")
        loading = Adw.Spinner(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                              width_request=32, height_request=32)
        self.stack.add_named(loading, "loading")

        toolbar_view = Adw.ToolbarView()
        toolbar_view.add_top_bar(self.header)
        toolbar_view.add_top_bar(self.banner)
        toolbar_view.set_content(self.stack)
        self.toasts = Adw.ToastOverlay(child=toolbar_view)
        self.set_content(self.toasts)
        self.add_css_class("cyanide")

        # --- actions
        self._action("open", lambda *_: self.choose_file())
        self._action("zoom-in", lambda *_: self.view and self.view.canvas.zoom_in())
        self._action("zoom-out", lambda *_: self.view and self.view.canvas.zoom_out())
        self._action("zoom-reset", lambda *_: self.view and self.view.canvas.zoom_reset())
        self._action("zoom-fit", lambda *_: self.view and self.view.canvas.set_fit_width())
        self._action("save", lambda *_: self.save_now())
        export = Gio.SimpleAction.new("export", GLib.VariantType.new("s"))
        export.connect("activate", lambda _a, v: self.export(v.get_string()))
        self.add_action(export)
        self._action("toggle-sidebar", lambda *_: self.view and self.sidebar_btn.set_active(
            not self.sidebar_btn.get_active()))
        self._action("find", lambda *_: self.find())
        self._action("insert-page", lambda *_: self.view and self.view.editor.insert_blank_page())
        self._action("delete-page", lambda *_: self.view and self.view.editor.delete_page())
        self._action("insert-image", lambda *_: self.view and self.view.editor.choose_image())
        self._action("save-as", lambda *_: self.save_as())
        self._action("undo", lambda *_: self.view and self.view.editor.undo())
        self._action("redo", lambda *_: self.view and self.view.editor.redo())

        # --- drag & drop a PDF onto the window
        drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

        # --- durability hooks
        self.connect("notify::is-active", self._on_active_changed)
        self.connect("close-request", self._on_close_request)

    def _action(self, name: str, cb) -> Gio.SimpleAction:
        a = Gio.SimpleAction.new(name, None)
        a.connect("activate", cb)
        self.add_action(a)
        return a

    # ---------------------------------------------------------- start page
    def _build_start_page(self) -> Gtk.Widget:
        from .start_page import StartPage
        self.start_page = StartPage(lambda path: self.get_application().open_path(path, self))
        return self.start_page

    # ------------------------------------------------------------ opening
    def choose_file(self) -> None:
        dialog = Gtk.FileDialog(title="Open", modal=True)
        f = Gtk.FileFilter(name="PDF and Xournal++ documents")
        f.add_mime_type("application/pdf")
        f.add_suffix("pdf")
        f.add_mime_type("application/x-xopp")
        f.add_suffix("xopp")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dialog.set_filters(filters)
        dialog.set_default_filter(f)
        if self.pdf_path is not None:
            dialog.set_initial_folder(Gio.File.new_for_path(str(self.pdf_path.parent)))
        dialog.open(self, None, self._on_file_chosen)

    def _on_file_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return  # cancelled
        if gfile is not None and gfile.get_path():
            self.get_application().open_path(Path(gfile.get_path()), self)

    def _on_drop(self, _target: Gtk.DropTarget, value: Gio.File, _x: float, _y: float) -> bool:
        path = value.get_path()
        if not path or not path.lower().endswith((".pdf", ".xopp")):
            self.toast("Cyanide opens PDF and Xournal++ (.xopp) files")
            return False
        self.get_application().open_path(Path(path), self)
        return True

    @property
    def is_empty(self) -> bool:
        return self.view is None and not self._opening

    def load(self, path: Path, *, recover_from: Path | None = None,
             start_fresh: bool = False, force_sidecar: bool = False,
             xopp_pdf: Path | None = None) -> None:
        """Open ``path`` in this (empty) window. Heavy work runs off the main thread."""
        self._opening = True
        self.pdf_path = path
        self.stack.set_visible_child_name("loading")
        self.title.set_title(path.name)
        self.title.set_subtitle("")
        default_mode = SIDECAR if force_sidecar else self.get_application().settings.storage_mode

        def work() -> None:
            try:
                project = Project.open(path, default_mode=default_mode,
                                       recover_from=recover_from, start_fresh=start_fresh,
                                       plain=force_sidecar, xopp_pdf=xopp_pdf)
                GLib.idle_add(self._loaded, path, project)
            except Exception as e:  # noqa: BLE001 — every failure is reported to the user
                GLib.idle_add(self._load_failed, path, e)

        threading.Thread(target=work, daemon=True, name="cyanide-open").start()

    def identities(self) -> set[Path]:
        """Paths that should bring this window forward instead of opening again."""
        out = {self.pdf_path} if self.pdf_path else set()
        if self.view is not None:
            out.add(self.view.project.path)
            if self.view.project.source_pdf:
                out.add(self.view.project.source_pdf)
        return out

    def _loaded(self, path: Path, project: Project) -> bool:
        self._opening = False
        if self._closing:  # window was closed while the file was loading
            project.close()
            return False
        session, info = project.session, project.info
        self.view = DocumentView(project, self.get_application())
        self.view.editor.connect("hint", lambda _e, msg: self.toast(msg))
        self.pdf_path = project.path
        self.view.connect("bundle-written", self._on_bundle_written)
        self.view.connect("saved", lambda *_: self.flash_saved())
        self.view.connect("save-failed", lambda _v, msg: self.toast(
            "Couldn’t save — your changes are safe in the recovery journal. " + msg[:80]))
        self.view.connect("page-changed", self._on_page_changed)
        self.stack.add_named(self.view, "doc")
        self.view.split.bind_property("show-sidebar", self.sidebar_btn, "active",
                                      GObject.BindingFlags.BIDIRECTIONAL
                                      | GObject.BindingFlags.SYNC_CREATE)
        self.sidebar_btn.set_sensitive(True)
        self.export_btn.set_sensitive(True)
        self.stack.set_visible_child_name("doc")
        name = project.path.name
        if name.lower().endswith(".cyanide.pdf"):
            name = name[:-len(".cyanide.pdf")] + ".pdf"
        self.title.set_title(info.title or name)
        self.title.set_tooltip_text(str(project.path))
        self.view.canvas.grab_focus()
        recent.add(self._recent_path(project), info.title)
        for note in project.notes:
            self.toast(note)
        r = session.report
        if r.pdf_changed:
            self.banner.set_title("This PDF changed since you annotated it. "
                                  "Check that your notes are still in the right place.")
            self.banner.set_revealed(True)
        if r.restored_from_backup:
            self.toast(f"Restored from backup; recovered {r.journal_replayed} later changes")
        elif r.journal_replayed:
            self.toast(f"Recovered {r.journal_replayed} unsaved changes from last time")
        if r.journal_problem:
            log.warning("journal: %s", r.journal_problem)
        if session.paths.fallback and r.created_new:
            self.toast("This folder is read-only — notes are kept in your data folder")
        return False

    def _load_failed(self, path: Path, error: Exception) -> bool:
        self._opening = False
        if isinstance(error, SidecarDamaged):
            self._ask_recovery(path, error)
            return False
        if isinstance(error, XoppMissingPdf):
            self._ask_locate_pdf(path, error)
            return False
        if isinstance(error, BundleDamaged):
            self._ask_open_plain(path, error)
            return False
        self._back_to_start()
        self.title.set_title("Cyanide")
        self.pdf_path = None
        if isinstance(error, ProjectLocked):
            self.toast(f"{path.name} is already open")
        elif isinstance(error, PermissionError):
            self.toast(str(error))
        else:
            log.exception("could not open %s", path, exc_info=error)
            self.toast(f"Couldn’t open {path.name}: {error}")
        return False

    def _ask_recovery(self, path: Path, err: SidecarDamaged) -> None:
        if err.backups:
            b, doc = err.backups[0]
            body = (f"Cyanide couldn’t read the saved notes for “{path.name}” ({err.reason}).\n\n"
                    f"The newest good backup is from {backups_mod.age_text(b)} and has "
                    f"{len(doc)} annotations. Any later changes in the recovery journal "
                    f"will be replayed on top.")
        else:
            body = (f"Cyanide couldn’t read the saved notes for “{path.name}” ({err.reason}) "
                    f"and found no backup.\n\nStarting empty keeps the damaged file "
                    f"next to the PDF so nothing is deleted.")
        dlg = Adw.AlertDialog(heading="Saved Notes Are Damaged", body=body)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("fresh", "Start Empty")
        dlg.set_response_appearance("fresh", Adw.ResponseAppearance.DESTRUCTIVE)
        if err.backups:
            dlg.add_response("restore", "Restore Backup")
            dlg.set_response_appearance("restore", Adw.ResponseAppearance.SUGGESTED)
            dlg.set_default_response("restore")
        dlg.set_close_response("cancel")

        def done(d: Adw.AlertDialog, res: Gio.AsyncResult) -> None:
            choice = d.choose_finish(res)
            if choice == "restore":
                self.load(path, recover_from=err.backups[0][0].path)
            elif choice == "fresh":
                self.load(path, start_fresh=True)
            else:
                self.stack.set_visible_child_name("start")
                self.title.set_title("Cyanide")
                self.pdf_path = None
        dlg.choose(self, None, done)

    def _ask_locate_pdf(self, path: Path, err: XoppMissingPdf) -> None:
        written = Path(err.written).name if err.written else "its PDF"
        dlg = Adw.AlertDialog(
            heading="Where Is the PDF?",
            body=(f"“{path.name}” annotates “{written}”, which isn’t where it used to be. "
                  f"Point Cyanide to the PDF to import your notes."))
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("locate", "Locate PDF…")
        dlg.set_response_appearance("locate", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("locate")
        dlg.set_close_response("cancel")

        def done(d: Adw.AlertDialog, res: Gio.AsyncResult) -> None:
            if d.choose_finish(res) != "locate":
                self._back_to_start()
                return
            fd = Gtk.FileDialog(title=f"Locate {written}", modal=True)
            f = Gtk.FileFilter(name="PDF documents")
            f.add_mime_type("application/pdf")
            f.add_suffix("pdf")
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(f)
            fd.set_filters(filters)
            fd.set_initial_folder(Gio.File.new_for_path(str(path.parent)))

            def picked(dialog: Gtk.FileDialog, r: Gio.AsyncResult) -> None:
                try:
                    g = dialog.open_finish(r)
                except GLib.Error:
                    g = None
                if g is None or not g.get_path():
                    self._back_to_start()
                    return
                self.load(path, xopp_pdf=Path(g.get_path()))
            fd.open(self, None, picked)
        dlg.choose(self, None, done)

    def _ask_open_plain(self, path: Path, err: BundleDamaged) -> None:
        dlg = Adw.AlertDialog(
            heading="Can’t Read Cyanide Notes",
            body=(f"“{path.name}” was saved by Cyanide, but the editable notes inside it are "
                  f"damaged and no local copy exists.\n\nYou can still open it as a normal "
                  f"PDF: its annotations stay visible, but they won’t be editable."))
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("open", "Open as PDF")
        dlg.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("open")
        dlg.set_close_response("cancel")

        def done(d: Adw.AlertDialog, res: Gio.AsyncResult) -> None:
            if d.choose_finish(res) == "open":
                self.load(path, force_sidecar=True)
            else:
                self._back_to_start()
        dlg.choose(self, None, done)

    def _back_to_start(self) -> None:
        self.start_page.refresh()
        self.stack.set_visible_child_name("start")
        self.title.set_title("Cyanide")
        self.pdf_path = None

    def _on_bundle_written(self, _view: DocumentView, ok: bool, msg: str) -> None:
        if not ok:
            self.toast("Couldn’t update the annotated PDF yet — your notes are safe; "
                       "Cyanide will retry")

    def _accept_pdf_change(self, _banner: Adw.Banner) -> None:
        if self.view:
            self.view.session.accept_pdf_change()
        self.banner.set_revealed(False)

    def _on_page_changed(self, _view: DocumentView, index: int, total: int) -> None:
        self.title.set_subtitle(f"Page {index + 1} of {total}")

    # ------------------------------------------------------------ feedback
    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    def flash_saved(self, text: str = "Saved", ms: int = 1600) -> None:
        self.save_status.set_label(text)
        self.save_status.add_css_class("visible")
        if self._status_timer:
            GLib.source_remove(self._status_timer)
        self._status_timer = GLib.timeout_add(ms, self._hide_saved)

    def _hide_saved(self) -> bool:
        self._status_timer = 0
        self.save_status.remove_css_class("visible")
        return False

    # ---------------------------------------------------------- durability
    def _on_active_changed(self, *_a: object) -> None:
        if not self.is_active() and self.view is not None:
            self.view.flush()

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        self._closing = True
        app = self.get_application()
        if app is not None:
            st = app.settings
            st.window_maximized = self.is_maximized()
            if not st.window_maximized:
                w, h = self.get_default_size()
                st.window_width, st.window_height = max(480, w), max(400, h)
            app.save_settings()
        self.close_document()
        return False  # always allow closing; everything is saved

    @staticmethod
    def _recent_path(project) -> Path:
        """The file to list under Recent: the annotated copy once it exists,
        otherwise the PDF that was opened."""
        if project.path.exists() or project.source_pdf is None:
            return project.path
        return project.source_pdf

    def close_document(self) -> None:
        if self.view is not None:
            view, self.view = self.view, None
            view.close()
            p = view.project
            if p.source_pdf is not None and p.path != p.source_pdf and p.path.exists():
                recent.remove(p.source_pdf)  # now listed as its annotated copy
                recent.add(p.path, view.info.title)
            if view.get_parent() is self.stack:
                self.stack.remove(view)
            self.sidebar_btn.set_active(False)
            self.sidebar_btn.set_sensitive(False)
            self.export_btn.set_sensitive(False)

    def find(self) -> None:
        if self.view is None:
            return
        ed = self.view.editor
        text = ed.text_selection[1].text if ed.text_selection else None
        self.sidebar_btn.set_active(True)
        self.view.sidebar.focus_find(text if text and len(text) < 120 else None)

    # ---------------------------------------------------------------- saving
    def save_now(self) -> None:
        """Ctrl+S. Everything already saves itself; this forces it right now and
        says where the file lives."""
        if self.view is None:
            return
        self.view.text_editor.commit()
        self.view.flush()
        p = self.view.project
        where = p.path.name if p.mode == "bundle" else f"{p.path.name}.annot.json"
        self.flash_saved(f"Saved to {where}", 2600)

    def export(self, mode: str) -> None:
        """Export an annotated (real, editable annotations) or flattened copy."""
        if self.view is None or mode not in ("annotated", "flattened"):
            return
        self.view.text_editor.commit()
        p = self.view.project
        stem = p.path.name
        for suffix in (".cyanide.pdf", ".pdf"):
            if stem.lower().endswith(suffix):
                stem = stem[:-len(suffix)]
                break
        label = "annotated" if mode == "annotated" else "flattened"
        dialog = Gtk.FileDialog(title="Export Annotated PDF" if mode == "annotated"
                                else "Export Flattened PDF", modal=True,
                                initial_name=f"{stem} ({label}).pdf")
        dialog.set_initial_folder(Gio.File.new_for_path(str(p.path.parent)))

        def chosen(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                g = d.save_finish(res)
            except GLib.Error:
                return
            if g is None or not g.get_path() or self.view is None:
                return
            target = Path(g.get_path())
            if not target.name.lower().endswith(".pdf"):
                target = target.with_name(target.name + ".pdf")
            target = target.resolve()
            protected = {p.render_path.resolve(), p.path.resolve()}
            if p.source_pdf is not None:
                protected.add(p.source_pdf.resolve())
            if target in protected:
                self.toast("Choose a new file name — Cyanide won’t overwrite this document")
                return
            self.view.save_now()
            self._run_export_job(p.export_job(target, mode), target,
                                 lambda: self.toast(f"Exported {target.name}"))
        dialog.save(self, None, chosen)

    def _run_export_job(self, job: dict, target: Path, on_ok) -> None:
        """Write a PDF in a separate process (the UI stays smooth)."""
        self.toast(f"Exporting {target.name}…")

        def work() -> None:
            from ..pdf import export_worker
            proc, conn = export_worker.start()
            try:
                conn.send((1, job))
                reply = conn.recv()
                conn.send(("quit",))
            except (EOFError, OSError) as e:
                reply = ("error", 1, str(e))
            finally:
                proc.join(timeout=5)

            def done() -> bool:
                if reply[0] == "ok":
                    on_ok()
                else:
                    self.toast(f"Couldn’t write {target.name}: {reply[2][:120]}")
                return False
            GLib.idle_add(done)

        threading.Thread(target=work, daemon=True, name="cyanide-export").start()

    def save_as(self) -> None:
        """Ctrl+Shift+S: write an annotated, still-editable PDF wherever you like
        and keep working on that copy."""
        if self.view is None:
            return
        self.view.text_editor.commit()
        p = self.view.project
        stem = p.path.name
        for suffix in (".cyanide.pdf", ".pdf"):
            if stem.lower().endswith(suffix):
                stem = stem[:-len(suffix)]
                break
        dialog = Gtk.FileDialog(title="Save As", modal=True, initial_name=f"{stem}.cyanide.pdf")
        dialog.set_initial_folder(Gio.File.new_for_path(str(p.path.parent)))
        f = Gtk.FileFilter(name="PDF documents")
        f.add_suffix("pdf")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dialog.set_filters(filters)
        dialog.save(self, None, self._on_save_as_chosen)

    def _on_save_as_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error:
            return
        if gfile is None or not gfile.get_path() or self.view is None:
            return
        target = Path(gfile.get_path())
        if not target.name.lower().endswith(".pdf"):
            target = target.with_name(target.name + ".pdf")
        target = target.resolve()
        p = self.view.project
        protected = {p.render_path.resolve()}
        if p.source_pdf is not None:
            protected.add(p.source_pdf.resolve())
        if target in protected:
            self.toast("Cyanide never overwrites the original PDF — pick another name")
            return
        if target == p.path.resolve():
            self.save_now()
            return
        self.view.save_now()
        job = p.bundle_job()
        job["out"] = str(target)
        self.toast(f"Saving {target.name}…")

        def work() -> None:
            from ..pdf import export_worker
            proc, conn = export_worker.start()  # a separate process: the UI stays smooth
            try:
                conn.send((1, job))
                reply = conn.recv()
                conn.send(("quit",))
            except (EOFError, OSError) as e:
                reply = ("error", 1, str(e))
            finally:
                proc.join(timeout=5)
            GLib.idle_add(self._save_as_done, target, reply)

        threading.Thread(target=work, daemon=True, name="cyanide-save-as").start()

    def _save_as_done(self, target: Path, reply: tuple) -> bool:
        if reply[0] != "ok":
            self.toast(f"Couldn’t save {target.name}: {reply[2][:120]}")
            return False
        # continue working on the new copy (its own journal/backups from here on)
        self.close_document()
        self.load(target)
        return False
