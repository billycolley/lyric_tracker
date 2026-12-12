"""A fake MPRIS media player for testing player sync.

Usage: python fake_mpris.py NAME [--no-position]
Then send commands on stdin, one per line:
    meta {"xesam:title": "...", "xesam:artist": ["..."], "xesam:album": "...", "mpris:length": 123000000, "xesam:url": "file:///..."}
    play | pause | stop
    seek SECONDS
--no-position makes it act like a browser that always reports Position 0.
"""
import json
import sys
import threading
import time

from gi.repository import Gio, GLib

XML = """<node><interface name="org.mpris.MediaPlayer2.Player">
<method name="PlayPause"/><method name="Next"/><method name="Previous"/>
<signal name="Seeked"><arg type="x" name="Position"/></signal>
<property name="PlaybackStatus" type="s" access="read"/>
<property name="Metadata" type="a{sv}" access="read"/>
<property name="Position" type="x" access="read"/>
</interface></node>"""
PATH = "/org/mpris/MediaPlayer2"
IFACE = "org.mpris.MediaPlayer2.Player"


class Fake:
    def __init__(self, name, report_position):
        self.name = name
        self.report_position = report_position
        self.status = "Stopped"
        self.meta = {}
        self.pos = 0.0
        self.pos_at = time.monotonic()
        self.calls = []
        self.conn = None

    def position(self):
        return self.pos + (time.monotonic() - self.pos_at if self.status == "Playing" else 0)

    def meta_variant(self):
        out = {}
        for k, v in self.meta.items():
            if isinstance(v, list):
                out[k] = GLib.Variant("as", v)
            elif isinstance(v, int):
                out[k] = GLib.Variant("x", v)
            elif k == "mpris:trackid":
                out[k] = GLib.Variant("o", v)
            else:
                out[k] = GLib.Variant("s", str(v))
        return out

    def get_prop(self, conn, sender, path, iface, prop):
        if prop == "PlaybackStatus":
            return GLib.Variant("s", self.status)
        if prop == "Metadata":
            return GLib.Variant("a{sv}", self.meta_variant())
        if prop == "Position":
            return GLib.Variant("x", int(self.position() * 1e6) if self.report_position else 0)

    def method(self, conn, sender, path, iface, method, params, inv):
        self.calls.append(method)
        print("CALL", method, flush=True)
        if method == "PlayPause":
            self.set_status("Paused" if self.status == "Playing" else "Playing")
        inv.return_value(None)

    def changed(self, props):
        self.conn.emit_signal(None, PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                              GLib.Variant("(sa{sv}as)", (IFACE, props, [])))

    def set_status(self, st):
        self.pos, self.pos_at = self.position(), time.monotonic()
        self.status = st
        self.changed({"PlaybackStatus": GLib.Variant("s", st)})

    def command(self, line):
        cmd, _, arg = line.strip().partition(" ")
        if cmd == "meta":
            self.meta = json.loads(arg)
            self.pos, self.pos_at = 0.0, time.monotonic()
            self.changed({"Metadata": GLib.Variant("a{sv}", self.meta_variant())})
        elif cmd in ("play", "pause", "stop"):
            self.set_status({"play": "Playing", "pause": "Paused", "stop": "Stopped"}[cmd])
        elif cmd == "seek":
            self.pos, self.pos_at = float(arg), time.monotonic()
            if self.report_position:
                self.conn.emit_signal(None, PATH, IFACE, "Seeked", GLib.Variant("(x)", (int(self.pos * 1e6),)))
        return False

    def run(self):
        node = Gio.DBusNodeInfo.new_for_xml(XML)

        def on_bus(conn, name):
            self.conn = conn
            conn.register_object(PATH, node.interfaces[0], self.method, self.get_prop, None)

        Gio.bus_own_name(Gio.BusType.SESSION, f"org.mpris.MediaPlayer2.{self.name}",
                         Gio.BusNameOwnerFlags.NONE, on_bus, lambda *a: print("READY", flush=True), None)

        def stdin():
            for line in sys.stdin:
                GLib.idle_add(self.command, line)
            GLib.idle_add(loop.quit)

        threading.Thread(target=stdin, daemon=True).start()
        loop = GLib.MainLoop()
        loop.run()


if __name__ == "__main__":
    Fake(sys.argv[1], "--no-position" not in sys.argv).run()
