"""Dialogs: add an album, paste lyrics, settings."""
import re
import threading

import requests
from gi.repository import GLib, Gtk

from ..sources import musicbrainz


def _parse_manual_tracklist(text):
    """One track per line, optionally ending with a length: 'Song name 3:45'."""
    tracks = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        secs = None
        m = re.search(r"\s+(\d{1,2}):(\d{2})\s*$", line)
        if m:
            secs = int(m.group(1)) * 60 + int(m.group(2))
            line = line[:m.start()].strip()
        line = re.sub(r"^\d+[.)\-\s]+", "", line).strip() or line
        tracks.append((len(tracks) + 1, line, secs))
    return tracks


class AddAlbumDialog(Gtk.Dialog):
    def __init__(self, parent, library):
        super().__init__(title="Add album", transient_for=parent, modal=True)
        self.library = library
        self.created = None
        self.releases = []
        self.set_default_size(720, 540)
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.ok = self.add_button("Add album", Gtk.ResponseType.OK)
        self.ok.set_sensitive(False)
        self.connect("response", self._on_response)

        box = self.get_content_area()
        box.set_spacing(6)
        box.set_border_width(10)
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        self.artist = Gtk.Entry(hexpand=True, placeholder_text="e.g. AFI")
        self.title = Gtk.Entry(hexpand=True, placeholder_text="e.g. Decemberunderground")
        grid.attach(Gtk.Label(label="Artist", xalign=1), 0, 0, 1, 1)
        grid.attach(self.artist, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="Album", xalign=1), 0, 1, 1, 1)
        grid.attach(self.title, 1, 1, 1, 1)
        self.search_btn = Gtk.Button(label="Search MusicBrainz")
        self.search_btn.connect("clicked", lambda *_: self._search())
        grid.attach(self.search_btn, 2, 0, 1, 2)
        for e in (self.artist, self.title):
            e.connect("activate", lambda *_: self._search())
        box.pack_start(grid, False, False, 0)

        self.results = Gtk.ListBox()
        self.results.connect("row-selected", lambda *_: self._update_ok())
        sc = Gtk.ScrolledWindow(vexpand=True)
        sc.add(self.results)
        box.pack_start(sc, True, True, 0)

        exp = Gtk.Expander(label="Not on MusicBrainz? Type the tracklist yourself")
        self.manual = Gtk.TextView()
        self.manual.get_buffer().connect("changed", lambda *_: self._update_ok())
        msc = Gtk.ScrolledWindow(min_content_height=120)
        msc.add(self.manual)
        mbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        mbox.pack_start(Gtk.Label(label="One song per line, with its length at the end if you know it — "
                                        "e.g. “Miss Murder 3:27”", xalign=0), False, False, 0)
        mbox.pack_start(msc, True, True, 0)
        exp.add(mbox)
        exp.connect("notify::expanded", lambda *_: self._update_ok())
        self.expander = exp
        box.pack_start(exp, False, False, 0)

        self.status = Gtk.Label(xalign=0, label="Lyrics are saved to <library>/<Artist>/<Album>/. "
                                                "If that folder already holds your music, lyrics go next to it.")
        self.status.set_line_wrap(True)
        box.pack_start(self.status, False, False, 0)
        self.show_all()

    def _manual_text(self):
        b = self.manual.get_buffer()
        return b.get_text(b.get_start_iter(), b.get_end_iter(), False)

    def _update_ok(self):
        names_ok = bool(self.artist.get_text().strip() and self.title.get_text().strip())
        manual = self.expander.get_expanded() and bool(_parse_manual_tracklist(self._manual_text()))
        self.ok.set_sensitive(names_ok and (manual or self.results.get_selected_row() is not None))

    def _search(self):
        artist, title = self.artist.get_text().strip(), self.title.get_text().strip()
        if not title:
            return
        self.search_btn.set_sensitive(False)
        self.status.set_text("Searching MusicBrainz…")

        def work():
            try:
                res, err = musicbrainz.search_releases(artist, title), None
            except requests.RequestException as e:
                res, err = [], str(e)
            GLib.idle_add(self._show_results, res, err)

        threading.Thread(target=work, daemon=True).start()

    def _show_results(self, releases, err):
        self.search_btn.set_sensitive(True)
        for r in self.results.get_children():
            self.results.remove(r)
        self.releases = releases
        for rel in releases:
            row = Gtk.ListBoxRow()
            row.release = rel
            row.add(Gtk.Label(label=rel.label(), xalign=0, margin=4))
            self.results.add(row)
        self.results.show_all()
        if err:
            self.status.set_text(f"MusicBrainz search failed: {err}")
        elif not releases:
            self.status.set_text("Nothing found. Check the spelling, or type the tracklist yourself below.")
        else:
            self.status.set_text("Pick the release that matches yours: CD, vinyl and digital versions "
                                 "can have different tracks.")
        self._update_ok()

    def _on_response(self, _dlg, resp):
        if resp != Gtk.ResponseType.OK or self.created:
            return
        self.stop_emission_by_name("response")  # keep the dialog open while we fetch the tracklist
        artist, title = self.artist.get_text().strip(), self.title.get_text().strip()
        row = self.results.get_selected_row()
        use_manual = self.expander.get_expanded() and (row is None or self._manual_text().strip())
        if use_manual:
            self._create(artist, title, _parse_manual_tracklist(self._manual_text()), None)
            return
        rel = row.release
        self.ok.set_sensitive(False)
        self.status.set_text("Fetching the tracklist…")

        def work():
            try:
                tracks, err = musicbrainz.tracklist(rel.id), None
            except requests.RequestException as e:
                tracks, err = None, str(e)
            GLib.idle_add(self._got_tracks, artist, title, rel.id, tracks, err)

        threading.Thread(target=work, daemon=True).start()

    def _got_tracks(self, artist, title, mbid, tracks, err):
        if err or not tracks:
            self.status.set_text(f"Couldn't get the tracklist: {err or 'it was empty'}")
            self.ok.set_sensitive(True)
            return
        self._create(artist, title, tracks, mbid)

    def _create(self, artist, title, tracks, mbid):
        try:
            self.created = self.library.create_album(artist, title, tracks, mbid)
        except OSError as e:
            self.status.set_text(f"Couldn't create the album folder: {e}")
            self.ok.set_sensitive(True)
            return
        self.response(Gtk.ResponseType.OK)


class PasteLyricsDialog(Gtk.Dialog):
    def __init__(self, parent, track):
        super().__init__(title=f"Lyrics — {track.title}", transient_for=parent, modal=True)
        self.set_default_size(520, 600)
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.add_button("Save", Gtk.ResponseType.OK)
        box = self.get_content_area()
        box.set_spacing(6)
        box.set_border_width(10)
        box.pack_start(Gtk.Label(
            label="Paste plain lyrics (leave a blank line between sections) or LRC text with timestamps.\n"
                  "Existing lyrics are replaced; the original file is kept as a .bak.",
            xalign=0), False, False, 0)
        self.view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD, left_margin=6, top_margin=6)
        self.view.get_buffer().set_text("\n".join(track.lines))
        sc = Gtk.ScrolledWindow(vexpand=True)
        sc.add(self.view)
        box.pack_start(sc, True, True, 0)
        self.show_all()

    def text(self):
        b = self.view.get_buffer()
        return b.get_text(b.get_start_iter(), b.get_end_iter(), False)


class SettingsDialog(Gtk.Dialog):
    def __init__(self, parent, config):
        super().__init__(title="Settings", transient_for=parent, modal=True)
        self.config = config
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.add_button("Save", Gtk.ResponseType.OK)
        grid = Gtk.Grid(column_spacing=10, row_spacing=8, margin=12)
        self.get_content_area().add(grid)

        grid.attach(Gtk.Label(label="Lyrics library folder", xalign=1), 0, 0, 1, 1)
        self.folder = Gtk.FileChooserButton(title="Lyrics library folder",
                                            action=Gtk.FileChooserAction.SELECT_FOLDER)
        self.folder.set_filename(str(config.library_root))
        self.folder.set_hexpand(True)
        grid.attach(self.folder, 1, 0, 1, 1)
        note = Gtk.Label(label="Albums live in <folder>/<Artist>/<Album>/, next to your music if it's there.",
                         xalign=0)
        note.get_style_context().add_class("dim-label")
        grid.attach(note, 1, 1, 1, 1)

        grid.attach(Gtk.Label(label="Gap between tracks (s)", xalign=1), 0, 2, 1, 1)
        self.gap = Gtk.SpinButton.new_with_range(0, 30, 0.5)
        self.gap.set_value(float(config.get("track_gap", 2.0)))
        grid.attach(self.gap, 1, 2, 1, 1)

        self.follow = Gtk.CheckButton(label="Follow media players on this computer "
                                            "(Spotify, VLC, Strawberry, Qobuz/YouTube in the browser…)")
        self.follow.set_active(bool(config.get("follow_players", True)))
        grid.attach(self.follow, 1, 3, 1, 1)
        note2 = Gtk.Label(label=f"Lyrics for streamed songs that aren't in your library are kept in\n"
                                f"{config.streamed_root}", xalign=0)
        note2.get_style_context().add_class("dim-label")
        grid.attach(note2, 1, 4, 1, 1)

        reset = Gtk.Button(label="Reset overlay position to bottom-left")
        reset.connect("clicked", lambda *_: config.update(overlay_pos=None))
        grid.attach(reset, 1, 5, 1, 1)
        self.show_all()

    def apply(self):
        folder = self.folder.get_filename()
        if folder:
            self.config["library_root"] = folder
        self.config["track_gap"] = self.gap.get_value()
        self.config["follow_players"] = self.follow.get_active()
