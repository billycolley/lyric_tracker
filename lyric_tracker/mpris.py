"""Watch media players on this computer over MPRIS (the Linux 'now playing' D-Bus API).

Spotify, VLC, Strawberry, Rhythmbox, Elisa and browsers (Firefox/Chrome, for web
players like Qobuz or YouTube) all publish what they're playing here.

Some players report the exact playback position; others (often browsers) only
report the song and play/pause. For those we time the song ourselves from the
moment it changes, and `position_reliable` stays False.
"""
import time

from gi.repository import Gio, GLib

PREFIX = "org.mpris.MediaPlayer2."
PATH = "/org/mpris/MediaPlayer2"
IFACE = "org.mpris.MediaPlayer2.Player"
PROPS = "org.freedesktop.DBus.Properties"


def _unpack(v):
    return v.unpack() if isinstance(v, GLib.Variant) else v


class Player:
    def __init__(self, bus_name):
        self.bus_name = bus_name
        self.owner = None
        self.status = "Stopped"
        self.meta = {}
        self.played_at = 0.0             # when it last started playing (to pick the active player)
        # position as reported by the player
        self._pos = 0.0
        self._pos_at = time.monotonic()
        self.position_reliable = None    # None = don't know yet
        # our own stopwatch for the current track (fallback)
        self._local = 0.0
        self._local_since = None

    @property
    def name(self):
        """'org.mpris.MediaPlayer2.firefox.instance_1_164' -> 'firefox'."""
        return self.bus_name[len(PREFIX):].split(".")[0]

    @property
    def playing(self):
        return self.status == "Playing"

    @property
    def artist(self):
        a = self.meta.get("xesam:artist") or self.meta.get("xesam:albumArtist") or ""
        return ", ".join(a) if isinstance(a, (list, tuple)) else str(a)

    @property
    def title(self):
        return str(self.meta.get("xesam:title") or "")

    @property
    def album(self):
        return str(self.meta.get("xesam:album") or "")

    @property
    def url(self):
        return str(self.meta.get("xesam:url") or "")

    @property
    def track_number(self):
        try:
            return int(self.meta.get("xesam:trackNumber") or 0) or None
        except (TypeError, ValueError):
            return None

    @property
    def length(self):
        us = self.meta.get("mpris:length")
        try:
            return float(us) / 1e6 if us else None
        except (TypeError, ValueError):
            return None

    @property
    def key(self):
        """Identifies the current song; changes when the track changes."""
        return (self.bus_name, self.meta.get("mpris:trackid"), self.artist, self.title, self.album, self.url)

    def position(self):
        now = time.monotonic()
        if self.position_reliable:
            return self._pos + (now - self._pos_at if self.playing else 0.0)
        return self._local + (now - self._local_since if self._local_since is not None else 0.0)

    # ---- updates from D-Bus ----
    def _set_status(self, status):
        now = time.monotonic()
        if status == self.status:
            return
        if self.playing:  # leaving Playing
            self._pos += now - self._pos_at
            if self._local_since is not None:
                self._local += now - self._local_since
                self._local_since = None
        self._pos_at = now
        self.status = status
        if self.playing:
            self.played_at = now
            self._local_since = now
        if status == "Stopped":
            self._local, self._pos = 0.0, 0.0

    def _set_meta(self, meta):
        old_key = self.key
        self.meta = meta
        if self.key != old_key:
            now = time.monotonic()
            self._local = 0.0
            self._local_since = now if self.playing else None
            self._pos, self._pos_at = 0.0, now

    def _set_position(self, us, from_seek=False):
        secs = max(0.0, us / 1e6)
        now = time.monotonic()
        if from_seek:
            self.position_reliable = True
        elif self.position_reliable is None:
            # A player that never reports anything but 0 while playing doesn't support positions.
            if secs > 0.5:
                self.position_reliable = True
            elif self.playing and (self._local + (now - (self._local_since or now))) > 4.0:
                self.position_reliable = False
        if self.position_reliable:
            self._pos, self._pos_at = secs, now
        if from_seek:
            self._local, self._local_since = secs, (now if self.playing else None)


class Watcher:
    """Keeps an up-to-date list of players. Call `active()` for the one to follow."""

    def __init__(self, on_change=None):
        self.players = {}        # bus_name -> Player
        self.on_change = on_change
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            self.bus = None
            return
        self.bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
                                  "/org/freedesktop/DBus", None, Gio.DBusSignalFlags.NONE,
                                  self._on_name_owner, None)
        self.bus.signal_subscribe(None, PROPS, "PropertiesChanged", PATH, IFACE,
                                  Gio.DBusSignalFlags.NONE, self._on_props, None)
        self.bus.signal_subscribe(None, IFACE, "Seeked", PATH, None,
                                  Gio.DBusSignalFlags.NONE, self._on_seeked, None)
        names = self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                   "ListNames", None, GLib.VariantType("(as)"),
                                   Gio.DBusCallFlags.NONE, -1, None).unpack()[0]
        for n in names:
            if n.startswith(PREFIX):
                self._add(n)
        GLib.timeout_add(1000, self._poll_positions)

    # ---- player list ----
    def _add(self, bus_name):
        p = Player(bus_name)
        self.players[bus_name] = p
        try:
            p.owner = self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                         "GetNameOwner", GLib.Variant("(s)", (bus_name,)),
                                         GLib.VariantType("(s)"), Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
        except GLib.Error:
            pass
        self.bus.call(bus_name, PATH, PROPS, "GetAll", GLib.Variant("(s)", (IFACE,)),
                      GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 2000, None,
                      self._got_all, bus_name)

    def _got_all(self, bus, res, bus_name):
        try:
            props = bus.call_finish(res).unpack()[0]
        except GLib.Error:
            return
        p = self.players.get(bus_name)
        if p:
            self._apply(p, props)

    def _on_name_owner(self, _c, _s, _p, _i, _sig, params, _d):
        name, old, new = params.unpack()
        if not name.startswith(PREFIX):
            return
        if old and name in self.players:
            del self.players[name]
        if new:
            self._add(name)
        self._notify()

    def _by_owner(self, sender):
        for p in self.players.values():
            if p.owner == sender or p.bus_name == sender:
                return p
        return None

    # ---- signals ----
    def _on_props(self, _c, sender, _p, _i, _sig, params, _d):
        iface, changed, _inv = params.unpack()
        p = self._by_owner(sender)
        if p and iface == IFACE:
            self._apply(p, changed)

    def _on_seeked(self, _c, sender, _p, _i, _sig, params, _d):
        p = self._by_owner(sender)
        if p:
            p._set_position(params.unpack()[0], from_seek=True)
            self._notify()

    def _apply(self, p, props):
        props = {k: _unpack(v) for k, v in props.items()}
        if "Metadata" in props:
            p._set_meta(dict(props["Metadata"] or {}))
        if "PlaybackStatus" in props:
            p._set_status(props["PlaybackStatus"])
        if "Position" in props:
            p._set_position(props["Position"])
        self._notify()

    def _notify(self):
        if self.on_change:
            self.on_change()

    def _poll_positions(self):
        for p in list(self.players.values()):
            if p.playing and p.position_reliable is not False:
                self.bus.call(p.bus_name, PATH, PROPS, "Get", GLib.Variant("(ss)", (IFACE, "Position")),
                              GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 1000, None,
                              self._got_position, p.bus_name)
        return True

    def _got_position(self, bus, res, bus_name):
        try:
            us = bus.call_finish(res).unpack()[0]
        except GLib.Error:
            return
        p = self.players.get(bus_name)
        if p and isinstance(us, int):
            p._set_position(us)

    # ---- queries / control ----
    def active(self):
        """The player to follow: the most recently started one that's playing,
        else the most recently played one that's paused."""
        playing = [p for p in self.players.values() if p.playing and p.title]
        if playing:
            return max(playing, key=lambda p: p.played_at)
        paused = [p for p in self.players.values() if p.status == "Paused" and p.title and p.played_at]
        return max(paused, key=lambda p: p.played_at) if paused else None

    def command(self, player, method):
        """method: 'PlayPause', 'Next', 'Previous'."""
        if self.bus and player:
            self.bus.call(player.bus_name, PATH, IFACE, method, None, None,
                          Gio.DBusCallFlags.NONE, 1000, None, None, None)
