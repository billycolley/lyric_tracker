"""Follow a media player on this computer: load the song it's playing and keep the lyric clock in step."""
import threading

from gi.repository import GLib

from .mpris import Watcher
from .sources import find_lyrics


class PlayerSync:
    def __init__(self, app):
        self.app = app
        self.watcher = Watcher()
        self.player = None          # the player we're following right now
        self.key = None             # the song (player.key) we last handled
        self.ignored_key = None     # song the user overrode by picking a track by hand
        self.offsets = {}           # player name -> seconds; ±1s nudges while following
        self.note = ""              # short status for the overlay ("no lyrics found…")

    @property
    def enabled(self):
        return bool(self.app.config.get("follow_players", True))

    def set_enabled(self, on):
        self.app.config["follow_players"] = bool(on)
        self.app.config.save()
        if not on:
            self.release()
        else:
            self.key = None  # re-check what's playing right away

    @property
    def following(self):
        return self.player is not None and self.app.session.external is self.player

    @property
    def offset(self):
        return self.offsets.get(self.player.name, 0.0) if self.player else 0.0

    def nudge(self, secs):
        if self.player:
            self.offsets[self.player.name] = round(self.offset + secs, 2)

    def reset_offset(self):
        if self.player:
            self.offsets[self.player.name] = 0.0

    def command(self, method):
        self.watcher.command(self.player, method)

    def release(self):
        """Stop following; the clock goes back to manual control."""
        if self.app.session.external is not None:
            self.app.session.external = None
            self.app.session.clock.pause()
        self.player = None

    def manual_override(self):
        """The user picked a track by hand: stop following until the player changes songs."""
        p = self.watcher.active()
        self.ignored_key = p.key if p else None
        self.key = self.ignored_key
        self.release()

    # ---------------- called ~10x a second from the overlay ----------------
    def tick(self):
        if not self.enabled or self.watcher.bus is None:
            return
        if self.player and self.player.bus_name not in self.watcher.players:
            self.release()  # the player quit
        p = self.watcher.active()
        if p is not None and p.key != self.key:
            self.key = p.key
            if p.key != self.ignored_key:
                self._resolve(p)
        if self.following:
            self._drive_clock()

    def _drive_clock(self):
        p, clock = self.player, self.app.session.clock
        clock.set(p.position() + self.offset)
        if p.playing and not clock.running:
            clock.play()
        elif not p.playing and clock.running:
            clock.pause()

    def _resolve(self, p):
        """Find the song in the library; otherwise look it up online."""
        self.note = ""
        lib = self.app.library
        hit = lib.find(p.artist, p.title, p.album, p.url)
        if hit:
            self._follow(p, *hit)
            return
        if not p.artist or not p.title:
            return
        self.note = f"Looking up lyrics for “{p.title}”…"
        key = p.key

        def work():
            res = find_lyrics(p.artist, p.title, p.album or None, p.length)
            GLib.idle_add(self._looked_up, p, key, res)

        threading.Thread(target=work, daemon=True).start()

    def _looked_up(self, p, key, res):
        if p.key != key:
            return False  # the song changed while we were looking
        found = res and (res.lines or res.instrumental)
        if not found and not p.album:
            # no lyrics and no album: probably a video or podcast, not music. Leave the overlay alone.
            self.note = ""
            return False
        lib = self.app.library
        album, i = lib.add_streamed_track(p.artist, p.album, p.title, p.track_number, p.length)
        t = album.tracks[i]
        if found and not t.has_lyrics and not t.instrumental:
            if res.instrumental:
                t.mark_instrumental()
            else:
                t.save_lyrics(res.lines, res.anchors or None, overwrite=False)
        self.note = "" if found else "No lyrics found online. Use Edit text to paste them."
        self._follow(p, album, i)
        self.app.library_window.album_added(album)
        return False

    def _follow(self, p, album, index):
        if p.key != self.key:
            return
        t = album.load().tracks[index]
        if not t.duration and p.length:
            t.duration = p.length
        self.player = p
        s = self.app.session
        s.load(album, index)
        s.external = p
        self._drive_clock()
        if not self.note.startswith("No lyrics"):
            self.note = ""
        ov = self.app.overlay
        if not ov.get_visible() and not ov.user_hidden:
            ov.show_overlay()
        if t.status == "missing":
            self._fetch_for(p, t)

    def _fetch_for(self, p, t):
        """A library song with no lyrics yet: look it up and save it next to the music."""
        key = p.key
        self.note = f"Looking up lyrics for “{t.title}”…"

        def work():
            res = find_lyrics(t.album.artist, t.title, t.album.title, t.duration)
            GLib.idle_add(done, res)

        def done(res):
            if p.key == key:
                self.note = "" if res else "No lyrics found online. Use Edit text to paste them."
            if res and t.status == "missing":
                ok = t.mark_instrumental() if res.instrumental else \
                    t.save_lyrics(res.lines, res.anchors or None, overwrite=False)
                if ok:
                    self.app.track_updated(t)
                    if t is self.app.session.track:
                        self.app.overlay.track_changed()
            return False

        threading.Thread(target=work, daemon=True).start()
