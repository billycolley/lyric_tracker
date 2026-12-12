#!/usr/bin/env python3
"""
Lyric Tracker — proof of concept overlay.

Goal: verify a small, always-on-top, click-able window stays visible over a
Proton game (e.g. WoW) on X11/GNOME, and try out the "anchor" interaction.

Run:   python3 poc_overlay.py              (normal: keep-above window, never steals focus)
       python3 poc_overlay.py --popup      (fallback: override-redirect window, bypasses the WM)
       python3 poc_overlay.py --focus      (allow the window to take keyboard focus)

Controls:
  - Drag anywhere on the dark background to move the window.
  - Ticker view:  ▶/⏸ play-pause, ⟲ restart, −1s/+1s nudge, ☰ switch to notepad view, ✕ quit
  - Notepad view: Start the clock, then click a lyric line the moment it's sung to anchor it.
                  Unanchored lines are interpolated between anchors.
"""
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

# ---------------------------------------------------------------------------
# Fake data (original placeholder lyrics). Blank strings separate blocks.
# ---------------------------------------------------------------------------
SONG = {
    "artist": "The Placeholders",
    "album": "Demo Tape",
    "title": "Paper Lanterns",
    "duration": 180.0,
    "lines": [
        "Paper lanterns on the river",
        "Floating slow beneath the bridge",
        "Every light a little promise",
        "Drifting past the water's edge",
        "",
        "And oh, we let them go",
        "Into the dark below",
        "And oh, they burn so low",
        "But still they glow",
        "",
        "Morning comes and finds them sinking",
        "Paper soft and candles out",
        "But I remember how they flickered",
        "Every single doubt",
        "",
        "And oh, we let them go",
        "Into the dark below",
        "And oh, they burn so low",
        "But still they glow",
        "",
        "Still they glow",
        "Still they glow",
    ],
    # line index -> seconds. Pre-anchored so the ticker works out of the box.
    # (Block starts only — everything else is interpolated.)
    "anchors": {0: 14.0, 5: 42.0, 10: 78.0, 15: 112.0, 20: 150.0},
}


# ---------------------------------------------------------------------------
# Timing model
# ---------------------------------------------------------------------------
def lyric_indices(lines):
    return [i for i, l in enumerate(lines) if l.strip()]


def compute_times(lines, anchors, duration):
    """Return {line_index: start_seconds} for every non-blank line.

    Anchored lines are fixed. Lines between two anchors are spread evenly.
    Lines after the last anchor use the average seconds-per-line seen so far
    (or spread to the song end if there's only one anchor).
    Lines before the first anchor get no time (not shown yet).
    """
    idx = lyric_indices(lines)
    if not anchors:
        return {}
    pts = sorted((idx.index(i), t) for i, t in anchors.items() if i in idx)
    times = {}
    # between anchors
    rates = []
    for (pa, ta), (pb, tb) in zip(pts, pts[1:]):
        n = pb - pa
        rates.append((tb - ta) / n)
        for k in range(n):
            times[idx[pa + k]] = ta + (tb - ta) * k / n
    # after last anchor
    plast, tlast = pts[-1]
    remaining = len(idx) - plast
    if rates:
        rate = sum(rates) / len(rates)
    else:
        rate = max(1.0, (duration - tlast) / max(1, remaining))
    for k in range(remaining):
        times[idx[plast + k]] = min(tlast + rate * k, duration)
    return times


def current_line(times, t):
    """Index of the line active at time t, or None (before first lyric)."""
    best = None
    for i, start in sorted(times.items(), key=lambda kv: kv[1]):
        if start <= t:
            best = i
        else:
            break
    return best


class Clock:
    def __init__(self):
        self.running = False
        self._start = 0.0
        self._offset = 0.0

    def now(self):
        if self.running:
            return self._offset + (time.monotonic() - self._start)
        return self._offset

    def play(self):
        if not self.running:
            self._start = time.monotonic()
            self.running = True

    def pause(self):
        if self.running:
            self._offset = self.now()
            self.running = False

    def reset(self):
        self.running = False
        self._offset = 0.0

    def nudge(self, secs):
        self._offset += secs
        if self.now() < 0:
            self._offset -= self.now()


def fmt(t):
    t = max(0, int(t))
    return f"{t // 60}:{t % 60:02d}"


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
CSS = b"""
#root { background-color: rgba(12, 12, 18, 0.80); border-radius: 10px; }
#root label { color: #e8e8f0; }
.now   { font-size: 17pt; font-weight: bold; }
.next  { font-size: 11pt; color: rgba(232,232,240,0.55); }
.meta  { font-size: 9pt;  color: rgba(232,232,240,0.55); }
.time  { font-size: 9pt;  font-family: monospace; color: #9fd0ff; }
button { background: rgba(255,255,255,0.08); color: #e8e8f0; border: none;
         box-shadow: none; text-shadow: none; padding: 2px 8px; min-height: 0; }
button:hover { background: rgba(255,255,255,0.20); }
progressbar trough   { min-height: 3px; background: rgba(255,255,255,0.12); }
progressbar progress { min-height: 3px; background: #9fd0ff; }
list, row { background: transparent; }
row:hover { background: rgba(255,255,255,0.08); }
row.active { background: rgba(159,208,255,0.22); }
row label.anchored { color: #ffd479; }
"""


class Overlay(Gtk.Window):
    def __init__(self, popup=False, allow_focus=False):
        super().__init__(type=Gtk.WindowType.POPUP if popup else Gtk.WindowType.TOPLEVEL)
        self.popup = popup
        self.song = SONG
        self.anchors = dict(SONG["anchors"])
        self.clock = Clock()
        self.mode = "ticker"

        # --- window behaviour: small, undecorated, on top, out of the way ---
        self.set_title("Lyric Tracker")
        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.stick()  # all workspaces
        self.set_accept_focus(allow_focus)  # clicking won't steal focus from the game
        if not popup:
            self.set_type_hint(Gdk.WindowTypeHint.UTILITY)

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual and screen.is_composited():
            self.set_visual(visual)
            self.set_app_paintable(True)

        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(screen, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        # --- drag-to-move (manual, so it works for override-redirect too) ---
        self.ebox = Gtk.EventBox()
        self.ebox.set_name("root")
        self.ebox.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.POINTER_MOTION_MASK
                             | Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.ebox.connect("button-press-event", self._drag_start)
        self.ebox.connect("motion-notify-event", self._drag_move)
        self.ebox.connect("button-release-event", lambda *a: setattr(self, "_drag", None))
        self._drag = None
        self.add(self.ebox)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.ebox.add(self.stack)
        self.stack.add_named(self._build_ticker(), "ticker")
        self.stack.add_named(self._build_notepad(), "notepad")

        self.connect("destroy", Gtk.main_quit)
        self.show_all()
        self._set_mode("ticker")
        GLib.timeout_add(100, self._tick)

    # ---------------- ticker view ----------------
    def _build_ticker(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=10)
        top = Gtk.Box(spacing=6)
        self.t_meta = Gtk.Label(xalign=0)
        self.t_meta.get_style_context().add_class("meta")
        self.t_meta.set_ellipsize(Pango.EllipsizeMode.END)
        self.t_time = Gtk.Label()
        self.t_time.get_style_context().add_class("time")
        top.pack_start(self.t_meta, True, True, 0)
        top.pack_start(self.t_time, False, False, 0)
        for text, cb in (("−1s", lambda *_: self.clock.nudge(-1)),
                         ("+1s", lambda *_: self.clock.nudge(1)),
                         ("⟲", lambda *_: self.clock.reset()),
                         ("▶", self._toggle_play),
                         ("☰", lambda *_: self._set_mode("notepad")),
                         ("✕", lambda *_: Gtk.main_quit())):
            b = Gtk.Button(label=text)
            b.set_can_focus(False)
            b.connect("clicked", cb)
            if text == "▶":
                self.t_play = b
            top.pack_start(b, False, False, 0)
        box.pack_start(top, False, False, 0)

        self.t_now = Gtk.Label(xalign=0)
        self.t_now.get_style_context().add_class("now")
        self.t_now.set_ellipsize(Pango.EllipsizeMode.END)
        self.t_next = Gtk.Label(xalign=0)
        self.t_next.get_style_context().add_class("next")
        self.t_next.set_ellipsize(Pango.EllipsizeMode.END)
        self.t_line_prog = Gtk.ProgressBar()
        box.pack_start(self.t_now, False, False, 2)
        box.pack_start(self.t_line_prog, False, False, 0)
        box.pack_start(self.t_next, False, False, 0)
        return box

    # ---------------- notepad view ----------------
    def _build_notepad(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        top = Gtk.Box(spacing=6)
        self.n_time = Gtk.Label()
        self.n_time.get_style_context().add_class("time")
        top.pack_start(self.n_time, False, False, 0)
        top.pack_start(Gtk.Label(), True, True, 0)
        for text, cb in (("Start", self._toggle_play),
                         ("Clear anchors", self._clear_anchors),
                         ("⟲", lambda *_: self.clock.reset()),
                         ("Ticker", lambda *_: self._set_mode("ticker")),
                         ("✕", lambda *_: Gtk.main_quit())):
            b = Gtk.Button(label=text)
            b.set_can_focus(False)
            b.connect("clicked", cb)
            if text == "Start":
                self.n_play = b
            top.pack_start(b, False, False, 0)
        box.pack_start(top, False, False, 0)

        hint = Gtk.Label(label="Start the clock with your music, then click a line when it's sung.",
                         xalign=0, wrap=True)
        hint.get_style_context().add_class("meta")
        box.pack_start(hint, False, False, 0)

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.listbox.set_can_focus(False)
        self.listbox.connect("row-activated", self._on_row)
        self.rows = {}
        for i, line in enumerate(self.song["lines"]):
            row = Gtk.ListBoxRow()
            row.set_can_focus(False)
            row.idx = i
            h = Gtk.Box(spacing=8, margin_start=4, margin_end=4)
            stamp = Gtk.Label(xalign=1, width_chars=5)
            stamp.get_style_context().add_class("time")
            text = Gtk.Label(label=line or " ", xalign=0)
            h.pack_start(stamp, False, False, 0)
            h.pack_start(text, True, True, 0)
            row.add(h)
            row.set_activatable(bool(line.strip()))
            row.stamp, row.text = stamp, text
            self.rows[i] = row
            self.listbox.add(row)
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.add(self.listbox)
        self.n_scroll = sc
        box.pack_start(sc, True, True, 0)
        return box

    # ---------------- behaviour ----------------
    def _set_mode(self, mode):
        self.mode = mode
        self.stack.set_visible_child_name(mode)
        if mode == "ticker":
            w, h = 560, 96
        else:
            w, h = 380, 520
        self.resize(w, h)
        self.set_size_request(w, h)
        # default position: bottom-left with a margin
        mon = Gdk.Display.get_default().get_primary_monitor() or \
            Gdk.Display.get_default().get_monitor(0)
        g = mon.get_workarea() if not self.popup else mon.get_geometry()
        if not getattr(self, "_moved", False):
            self.move(g.x + 24, g.y + g.height - h - 24)

    def _toggle_play(self, *_):
        self.clock.pause() if self.clock.running else self.clock.play()

    def _clear_anchors(self, *_):
        self.anchors.clear()
        self.clock.reset()

    def _on_row(self, _lb, row):
        if not self.clock.running:
            self.clock.play()
        self.anchors[row.idx] = round(self.clock.now(), 2)

    def _tick(self):
        t = self.clock.now()
        dur = self.song["duration"]
        times = compute_times(self.song["lines"], self.anchors, dur)
        cur = current_line(times, t)
        label_play = "⏸" if self.clock.running else "▶"
        self.t_play.set_label(label_play)
        self.n_play.set_label("Pause" if self.clock.running else "Start")
        clock_txt = f"{fmt(t)} / {fmt(dur)}"

        if self.mode == "ticker":
            s = self.song
            self.t_meta.set_text(f"{s['title']} — {s['artist']} · {s['album']}"
                                 + ("" if self.anchors else "   (no anchors!)"))
            self.t_time.set_text(clock_txt)
            ordered = sorted(times, key=times.get)
            if cur is None:
                self.t_now.set_text("♪")
                nxt = ordered[0] if ordered else None
                self.t_line_prog.set_fraction(0)
            else:
                self.t_now.set_text(self.song["lines"][cur])
                pos = ordered.index(cur)
                nxt = ordered[pos + 1] if pos + 1 < len(ordered) else None
                end = times[nxt] if nxt is not None else dur
                span = max(0.01, end - times[cur])
                self.t_line_prog.set_fraction(min(1, max(0, (t - times[cur]) / span)))
            self.t_next.set_text(self.song["lines"][nxt] if nxt is not None else "")
        else:
            self.n_time.set_text(clock_txt)
            for i, row in self.rows.items():
                ctx = row.get_style_context()
                (ctx.add_class if i == cur else ctx.remove_class)("active")
                tctx = row.text.get_style_context()
                if i in self.anchors:
                    row.stamp.set_text(fmt(self.anchors[i]) + "⚓")
                    tctx.add_class("anchored")
                else:
                    row.stamp.set_text(fmt(times[i]) if i in times else "")
                    tctx.remove_class("anchored")
        return True

    def _drag_start(self, _w, ev):
        if ev.button == 1:
            x, y = self.get_position()
            self._drag = (ev.x_root - x, ev.y_root - y)
        return False

    def _drag_move(self, _w, ev):
        if self._drag:
            self._moved = True
            self.move(int(ev.x_root - self._drag[0]), int(ev.y_root - self._drag[1]))
        return False


if __name__ == "__main__":
    Overlay(popup="--popup" in sys.argv, allow_focus="--focus" in sys.argv)
    Gtk.main()
