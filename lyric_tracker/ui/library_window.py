"""The library window: browse albums, add new ones, fetch/paste lyrics, start playback."""
import threading

from gi.repository import GLib, Gtk, Pango

from .. import lrc
from ..sources import find_lyrics, web_search_url
from ..timing import fmt
from .dialogs import AddAlbumDialog, PasteLyricsDialog, SettingsDialog

STATUS_TEXT = {
    "synced": "⏱ Timed",
    "anchored": "⚓ Anchored",
    "plain": "📝 Needs anchoring",
    "missing": "— No lyrics",
    "instrumental": "🎸 Instrumental",
}


def parse_length(text):
    text = text.strip()
    if not text:
        return None
    try:
        if ":" in text:
            m, s = text.split(":", 1)
            return int(m) * 60 + float(s)
        return float(text)
    except ValueError:
        return None


class LibraryWindow(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="Lyric Tracker")
        self.app = app
        self.album = None
        self.set_default_size(980, 620)
        self.connect("delete-event", self._on_close)

        hb = Gtk.HeaderBar(show_close_button=True, title="Lyric Tracker")
        self.set_titlebar(hb)
        add = Gtk.Button(label="➕ Add album…")
        add.connect("clicked", lambda *_: self._add_album())
        hb.pack_start(add)
        settings = Gtk.Button(label="⚙ Settings")
        settings.connect("clicked", lambda *_: self._settings())
        hb.pack_end(settings)
        rescan = Gtk.Button(label="⟳ Rescan")
        rescan.connect("clicked", lambda *_: self.refresh_albums())
        hb.pack_end(rescan)
        overlay = Gtk.Button(label="Show overlay")
        overlay.connect("clicked", lambda *_: self.app.overlay.show_overlay())
        hb.pack_end(overlay)

        paned = Gtk.Paned()
        self.add(paned)

        # ---- left: albums ----
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin=6)
        self.search = Gtk.SearchEntry(placeholder_text="Filter albums…")
        self.search.connect("search-changed", lambda *_: self.album_list.invalidate_filter())
        left.pack_start(self.search, False, False, 0)
        self.album_list = Gtk.ListBox()
        self.album_list.set_filter_func(self._filter_album)
        self.album_list.connect("row-selected", self._on_album_selected)
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.add(self.album_list)
        left.pack_start(sc, True, True, 0)
        self.root_label = Gtk.Label(xalign=0)
        self.root_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.root_label.get_style_context().add_class("dim-label")
        left.pack_start(self.root_label, False, False, 0)
        left.set_size_request(320, -1)
        paned.pack1(left, False, False)

        # ---- right: album detail ----
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        self.header = Gtk.Label(xalign=0)
        self.header.set_ellipsize(Pango.EllipsizeMode.END)
        right.pack_start(self.header, False, False, 0)

        bar = Gtk.Box(spacing=6)
        self.btn_play_album = self._button(bar, "▶ Play album", lambda: self._play(0))
        self.btn_play_sel = self._button(bar, "▶ Play from selected", self._play_selected)
        self.btn_fetch_all = self._button(bar, "⬇ Fetch missing lyrics", self._fetch_missing)
        right.pack_start(bar, False, False, 0)

        # number, title, length, status, stem-index
        self.store = Gtk.ListStore(str, str, str, str, int)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.connect("row-activated", lambda tv, path, col: self._play(int(path.to_string())))
        for i, (title, expand) in enumerate((("#", False), ("Title", True), ("Length", False),
                                             ("Lyrics", False))):
            cell = Gtk.CellRendererText()
            if i == 2:
                cell.set_property("editable", True)
                cell.connect("edited", self._on_length_edited)
            if i == 1:
                cell.set_property("ellipsize", Pango.EllipsizeMode.END)
            col = Gtk.TreeViewColumn(title, cell, text=i)
            col.set_expand(expand)
            self.tree.append_column(col)
        self.tree.get_selection().connect("changed", lambda *_: self._update_buttons())
        sc2 = Gtk.ScrolledWindow()
        sc2.add(self.tree)
        right.pack_start(sc2, True, True, 0)

        tbar = Gtk.Box(spacing=6)
        self.btn_find = self._button(tbar, "⬇ Find lyrics (LRCLIB)", self._fetch_selected)
        self.btn_paste = self._button(tbar, "📋 Paste lyrics…", self._paste_selected)
        self.btn_web = self._button(tbar, "🔎 Search the web", self._web_selected)
        hint = Gtk.Label(label="Double-click a track to play · click a length to edit it", xalign=1)
        hint.get_style_context().add_class("dim-label")
        tbar.pack_end(hint, False, False, 0)
        right.pack_start(tbar, False, False, 0)

        self.status = Gtk.Label(xalign=0)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        right.pack_start(self.status, False, False, 0)
        paned.pack2(right, True, False)

        self.refresh_albums()
        self._show_album(None)

    def _button(self, box, label, cb):
        b = Gtk.Button(label=label)
        b.connect("clicked", lambda *_: cb())
        box.pack_start(b, False, False, 0)
        return b

    def _on_close(self, *_):
        if self.app.overlay.get_visible():
            self.hide()
            return True
        self.app.quit()
        return True

    # ---------------- albums ----------------
    def refresh_albums(self, select=None):
        lib = self.app.library
        lib.root = self.app.config.library_root
        lib.streamed_root = self.app.config.streamed_root
        lib.scan()
        for row in self.album_list.get_children():
            self.album_list.remove(row)
        for album in lib.albums:
            self._add_album_row(album)
        self.album_list.show_all()
        self.root_label.set_text(f"{len(lib.albums)} albums in {lib.root}")
        if select:
            for row in self.album_list.get_children():
                if row.album.path == select.path:
                    self.album_list.select_row(row)
                    break

    def album_added(self, album):
        """A streamed album appeared (or gained a track): add or refresh its row."""
        for row in self.album_list.get_children():
            if row.album is album:
                if self.album is album:
                    self._show_album(album)
                return
        self._add_album_row(album)
        self.album_list.show_all()

    def _add_album_row(self, album):
        n, have = album.quick_status()
        row = Gtk.ListBoxRow()
        row.album = album
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=4)
        t = Gtk.Label(xalign=0)
        t.set_markup(f"<b>{GLib.markup_escape_text(album.title)}</b>")
        t.set_ellipsize(Pango.EllipsizeMode.END)
        tag = "   ·   ☁ streamed" if album.streamed else ""
        sub = Gtk.Label(label=f"{album.artist}   ·   lyrics {have}/{n}{tag}", xalign=0)
        sub.set_ellipsize(Pango.EllipsizeMode.END)
        sub.get_style_context().add_class("dim-label")
        box.pack_start(t, False, False, 0)
        box.pack_start(sub, False, False, 0)
        row.add(box)
        self.album_list.add(row)

    def _filter_album(self, row):
        q = self.search.get_text().strip().lower()
        return not q or q in f"{row.album.artist} {row.album.title}".lower()

    def _on_album_selected(self, _lb, row):
        self._show_album(row.album if row else None)

    def _show_album(self, album):
        self.album = album
        self.store.clear()
        if not album:
            self.header.set_markup("<big>Pick an album on the left, or ➕ Add album…</big>")
        else:
            album.load()
            c = album.status_counts()
            self.header.set_markup(
                f"<big><b>{GLib.markup_escape_text(album.title)}</b></big>  —  "
                f"{GLib.markup_escape_text(album.artist)}\n"
                f"<small>{c['synced']} timed · {c['anchored']} anchored · {c['plain']} need anchoring · "
                f"{c['missing']} missing · {c['instrumental']} instrumental</small>")
            for i, t in enumerate(album.tracks):
                self.store.append([str(t.number or i + 1), t.title, fmt(t.duration) if t.duration else "?",
                                   STATUS_TEXT[t.status], i])
        self._update_buttons()

    def refresh_track(self, track):
        if self.album is not track.album:
            return
        for row in self.store:
            if self.album.tracks[row[4]] is track:
                row[2] = fmt(track.duration) if track.duration else "?"
                row[3] = STATUS_TEXT[track.status]
        sel = self.album_list.get_selected_row()
        if sel:
            # refresh the header counts too
            self._show_album_header_only()

    def _show_album_header_only(self):
        a = self.album
        c = a.status_counts()
        self.header.set_markup(
            f"<big><b>{GLib.markup_escape_text(a.title)}</b></big>  —  {GLib.markup_escape_text(a.artist)}\n"
            f"<small>{c['synced']} timed · {c['anchored']} anchored · {c['plain']} need anchoring · "
            f"{c['missing']} missing · {c['instrumental']} instrumental</small>")

    def _selected_index(self):
        model, it = self.tree.get_selection().get_selected()
        return model[it][4] if it else None

    def _selected_track(self):
        i = self._selected_index()
        return self.album.tracks[i] if (self.album and i is not None) else None

    def _update_buttons(self):
        has_album = bool(self.album and self.album.tracks)
        has_sel = self._selected_track() is not None
        for b in (self.btn_play_album, self.btn_fetch_all):
            b.set_sensitive(has_album)
        for b in (self.btn_play_sel, self.btn_find, self.btn_paste, self.btn_web):
            b.set_sensitive(has_sel)

    # ---------------- actions ----------------
    def _play(self, index):
        if self.album:
            self.app.play(self.album, index)

    def _play_selected(self):
        i = self._selected_index()
        if i is not None:
            self._play(i)

    def _on_length_edited(self, _cell, path, text):
        t = self.album.tracks[int(path)]
        secs = parse_length(text)
        if secs and secs > 0:
            t.set_duration(round(secs, 1))
            self.refresh_track(t)
            self.app.track_updated(t)

    def _set_status(self, text):
        self.status.set_text(text)

    def _fetch(self, tracks, overwrite=False):
        if not tracks:
            self._set_status("Every track already has lyrics.")
            return
        album = self.album
        self.btn_fetch_all.set_sensitive(False)

        def work():
            found = 0
            for n, t in enumerate(tracks, 1):
                GLib.idle_add(self._set_status, f"Looking up {n}/{len(tracks)}: {t.title}…")
                res = find_lyrics(album.artist, t.title, album.title, t.duration)
                if res and (res.lines or res.instrumental):
                    found += 1
                    GLib.idle_add(self._store_result, t, res, overwrite)
            GLib.idle_add(self._fetch_done, found, len(tracks))

        threading.Thread(target=work, daemon=True).start()

    def _store_result(self, t, res, overwrite):
        if res.instrumental:
            ok = t.mark_instrumental()
        else:
            ok = t.save_lyrics(res.lines, res.anchors or None, overwrite=overwrite)
        if ok:
            self.refresh_track(t)
            self.app.track_updated(t)

    def _fetch_done(self, found, total):
        self._set_status(f"Found lyrics for {found} of {total} track(s). "
                         + ("" if found == total else "For the rest: 🔎 Search the web, then 📋 Paste lyrics."))
        self._update_buttons()

    def _fetch_missing(self):
        if self.album:
            self._fetch([t for t in self.album.tracks if t.status == "missing"])

    def _fetch_selected(self):
        t = self._selected_track()
        if not t:
            return
        if t.has_lyrics and not self._confirm(
                f"“{t.title}” already has lyrics. Replace them with LRCLIB's? (The original is kept as a .bak file.)"):
            return
        self._fetch([t], overwrite=True)

    def _paste_selected(self):
        t = self._selected_track()
        if not t:
            return
        dlg = PasteLyricsDialog(self, t)
        if dlg.run() == Gtk.ResponseType.OK:
            text = dlg.text()
            if text.strip():
                if lrc.looks_like_lrc(text):
                    lines, anchors, _ = lrc.parse(text)
                    t.save_lyrics(lines, anchors)
                else:
                    t.save_lyrics([l.rstrip() for l in text.strip().splitlines()], None)
                self.refresh_track(t)
                self.app.track_updated(t)
        dlg.destroy()

    def _web_selected(self):
        t = self._selected_track()
        if t:
            Gtk.show_uri_on_window(self, web_search_url(self.album.artist, t.title), Gtk.get_current_event_time())

    def _confirm(self, text):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.YES_NO, text=text)
        ok = d.run() == Gtk.ResponseType.YES
        d.destroy()
        return ok

    def _add_album(self):
        dlg = AddAlbumDialog(self, self.app.library)
        resp = dlg.run()
        album = dlg.created
        dlg.destroy()
        if resp == Gtk.ResponseType.OK and album:
            self.refresh_albums(select=album)
            self._fetch_missing()

    def _settings(self):
        dlg = SettingsDialog(self, self.app.config)
        if dlg.run() == Gtk.ResponseType.OK:
            dlg.apply()
            self.app.config.save()
            self.refresh_albums()
            self._show_album(None)
        dlg.destroy()
