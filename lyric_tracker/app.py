"""Wires everything together."""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk  # noqa: E402

from .config import Config  # noqa: E402
from .library import Library  # noqa: E402
from .session import Session  # noqa: E402


class App:
    def __init__(self):
        self.config = Config()
        self.library = Library(self.config.library_root, self.config.streamed_root)
        self.session = Session(self.config)

        from .sync import PlayerSync
        self.sync = PlayerSync(self)

        from .ui.library_window import LibraryWindow
        from .ui.overlay import Overlay
        self.overlay = Overlay(self)
        self.library_window = LibraryWindow(self)

        self.hotkeys = None
        try:
            from .hotkeys import Hotkeys
            self.hotkeys = Hotkeys(self.config["hotkeys"], self.on_hotkey)
        except Exception as e:  # never let hotkeys stop the app from starting
            print(f"Global hotkeys unavailable: {e}")

    def hotkey_failures(self):
        if self.hotkeys is None:
            return [(a, k, "hotkeys not available") for a, k in self.config["hotkeys"].items()]
        return self.hotkeys.failed

    def on_hotkey(self, action):
        """Hotkeys and overlay buttons both land here. While following a media player,
        play/pause and prev/next control that player, and nudges shift the lyric timing."""
        s, sync = self.session, self.sync
        following = sync.following
        if action == "toggle_window":
            self.overlay.toggle()
        elif action == "play_pause":
            sync.command("PlayPause") if following else s.clock.toggle()
        elif action in ("nudge_back", "nudge_fwd"):
            d = -1 if action == "nudge_back" else 1
            sync.nudge(d) if following else s.clock.nudge(d)
        elif action == "restart":
            sync.reset_offset() if following else s.clock.reset()
        elif action == "anchor_next":
            s.anchor_next()
            self.track_updated(s.track)
        elif action == "prev_track":
            sync.command("Previous") if following else s.step(-1)
        elif action == "next_track":
            sync.command("Next") if following else s.step(+1)
        return False

    def play(self, album, index=0):
        """Load a track by hand and show the overlay. The clock waits for ▶ so you can
        start it with your music. This stops following a media player until it changes songs."""
        self.sync.manual_override()
        self.session.load(album, index)
        self.overlay.show_overlay()

    def track_updated(self, track):
        if track is None:
            return
        self.library_window.refresh_track(track)
        if track is self.session.track:
            self.overlay._rebuild_rows()

    def show_library(self):
        self.library_window.show_all()
        self.library_window.present()

    def quit(self):
        Gtk.main_quit()

    def run(self):
        self.library_window.show_all()
        Gtk.main()
