"""The always-on-top overlay: a small 'ticker' view and a 'notepad' view for anchoring."""
from gi.repository import Gdk, GLib, Gtk, Pango

from ..config import HOTKEY_LABELS
from ..hotkeys import pretty
from ..timing import fmt

CSS = b"""
.overlay-root { background-color: rgba(12, 12, 18, 0.82); border-radius: 10px; }
.overlay-root label { color: #e8e8f0; }
.overlay-root .now   { font-size: 17pt; font-weight: bold; }
.overlay-root .next  { font-size: 11pt; color: rgba(232,232,240,0.55); }
.overlay-root .meta  { font-size: 9pt;  color: rgba(232,232,240,0.60); }
.overlay-root .time  { font-size: 9pt;  font-family: monospace; color: #9fd0ff; }
.overlay-root .warn  { font-size: 9pt;  color: #ffd479; }
.overlay-root button { background: rgba(255,255,255,0.08); color: #e8e8f0; border: none;
         box-shadow: none; text-shadow: none; padding: 1px 7px; min-height: 0; min-width: 0; }
.overlay-root button:hover { background: rgba(255,255,255,0.22); }
.overlay-root progressbar trough   { min-height: 3px; background: rgba(255,255,255,0.12); }
.overlay-root progressbar progress { min-height: 3px; background: #9fd0ff; }
.overlay-root list, .overlay-root row { background: transparent; }
.overlay-root row { padding: 1px 0; }
.overlay-root row:hover { background: rgba(255,255,255,0.08); }
.overlay-root row.active { background: rgba(159,208,255,0.22); }
.overlay-root row label.anchored { color: #ffd479; }
.overlay-root row label.before { color: rgba(232,232,240,0.45); }
.overlay-root textview, .overlay-root textview text { background: rgba(0,0,0,0.35); color: #e8e8f0; }
"""

TICKER_SIZE = (640, 122)
NOTEPAD_SIZE = (420, 580)


def _btn(label, cb, tip=None):
    b = Gtk.Button(label=label)
    b.set_can_focus(False)
    b.connect("clicked", lambda *_: cb())
    if tip:
        b.set_tooltip_text(tip)
    return b


def _cls(widget, *names):
    for n in names:
        widget.get_style_context().add_class(n)
    return widget


class Overlay(Gtk.Window):
    def __init__(self, app):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.app = app
        self.session = app.session
        self.mode = "ticker"
        self.editing = False
        self.user_hidden = False   # hidden with the hotkey: don't pop back up on its own
        self._last_cur = object()
        self._drag = None
        self._dragging = False

        self.set_title("Lyric Tracker overlay")
        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.stick()
        self.set_accept_focus(False)   # clicking never takes focus from the game

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual and screen.is_composited():
            self.set_visual(visual)
            self.set_app_paintable(True)
        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(screen, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        ebox = Gtk.EventBox()
        _cls(ebox, "overlay-root")
        ebox.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.POINTER_MOTION_MASK
                        | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
                        | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        ebox.connect("enter-notify-event", lambda *_: self._hover(True))
        ebox.connect("leave-notify-event", self._on_leave)
        ebox.connect("button-press-event", self._drag_start)
        ebox.connect("motion-notify-event", self._drag_move)
        ebox.connect("button-release-event", self._drag_end)
        self.add(ebox)

        self.stack = Gtk.Stack()
        self.stack.set_homogeneous(False)   # each view keeps its own size
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        ebox.add(self.stack)
        self.stack.add_named(self._build_ticker(), "ticker")
        self.stack.add_named(self._build_notepad(), "notepad")
        self.stack.show_all()

        self.session.listeners.append(self._on_track_changed)
        self.connect("delete-event", lambda *_: self.hide() or True)
        GLib.timeout_add(100, self._tick)

    # ================= building =================
    def _transport(self, box):
        act = self.app.on_hotkey
        for w in (_btn("⏮", lambda: act("prev_track"), "Previous track"),
                  _btn("−1s", lambda: act("nudge_back"), "Lyrics are early: nudge back"),
                  _btn("+1s", lambda: act("nudge_fwd"), "Lyrics are late: nudge forward"),
                  _btn("⟲", lambda: act("restart"),
                       "Restart this track's clock (when following a player: undo your nudges)")):
            box.pack_start(w, False, False, 0)
        play = _btn("▶", lambda: act("play_pause"), "Play / pause")
        box.pack_start(play, False, False, 0)
        box.pack_start(_btn("⏭", lambda: act("next_track"), "Next track"), False, False, 0)
        follow = _btn("🔗", lambda: self.app.sync.set_enabled(not self.app.sync.enabled),
                      "Follow media players on this computer (Spotify, VLC, Qobuz in the browser…)")
        box.pack_start(follow, False, False, 0)
        self._follow_btns = getattr(self, "_follow_btns", []) + [follow]
        return play

    def _build_ticker(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=10)
        top = Gtk.Box(spacing=4)
        self.t_meta = _cls(Gtk.Label(xalign=0), "meta")
        self.t_meta.set_ellipsize(Pango.EllipsizeMode.END)
        self.t_time = _cls(Gtk.Label(), "time")
        top.pack_start(self.t_meta, True, True, 0)
        top.pack_start(self.t_time, False, False, 4)
        btns = Gtk.Box(spacing=4)
        self.t_play = self._transport(btns)
        btns.pack_start(_btn("☰", lambda: self.set_mode("notepad"), "Notepad view (anchor lyrics)"), False, False, 0)
        self._extra_buttons(btns)
        # buttons only appear while the mouse is over the ticker, to keep it clean while playing
        self.t_buttons = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT,
                                      transition_duration=150)
        self.t_buttons.add(btns)
        top.pack_start(self.t_buttons, False, False, 0)
        box.pack_start(top, False, False, 0)

        self.t_now = _cls(Gtk.Label(xalign=0), "now")
        self.t_now.set_line_wrap(True)
        self.t_now.set_lines(2)
        self.t_now.set_ellipsize(Pango.EllipsizeMode.END)
        self.t_prog = Gtk.ProgressBar()
        self.t_next = _cls(Gtk.Label(xalign=0), "next")
        self.t_next.set_ellipsize(Pango.EllipsizeMode.END)
        box.pack_start(self.t_now, True, True, 2)
        box.pack_start(self.t_prog, False, False, 0)
        box.pack_start(self.t_next, False, False, 0)
        return box

    def _extra_buttons(self, box):
        box.pack_start(_btn("⌨", self._show_hotkeys, "Show / hide the hotkey cheat sheet"), False, False, 0)
        box.pack_start(_btn("📚", self.app.show_library, "Open the library"), False, False, 0)
        box.pack_start(_btn("✕", self.app.quit, "Quit Lyric Tracker"), False, False, 0)

    def _build_notepad(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        r1 = Gtk.Box(spacing=4)
        self.n_meta = _cls(Gtk.Label(xalign=0), "meta")
        self.n_meta.set_ellipsize(Pango.EllipsizeMode.END)
        self.n_time = _cls(Gtk.Label(), "time")
        r1.pack_start(self.n_meta, True, True, 0)
        r1.pack_start(self.n_time, False, False, 0)
        box.pack_start(r1, False, False, 0)

        r2 = Gtk.Box(spacing=4)
        self.n_play = self._transport(r2)
        box.pack_start(r2, False, False, 0)

        r3 = Gtk.Box(spacing=4)
        self.n_clear = _btn("Clear ⚓", self._clear_anchors, "Remove all anchors from this track")
        self.n_edit = _btn("Edit text", self._start_edit, "Fix or paste the lyric text")
        self.n_save = _btn("Save", self._save_edit)
        self.n_cancel = _btn("Cancel", self._end_edit)
        for w in (self.n_clear, self.n_edit, self.n_save, self.n_cancel):
            r3.pack_start(w, False, False, 0)
        r3.pack_start(Gtk.Label(), True, True, 0)
        r3.pack_start(_btn("Ticker", lambda: self.set_mode("ticker"), "Ticker view"), False, False, 0)
        self._extra_buttons(r3)
        box.pack_start(r3, False, False, 0)

        self.n_hint = _cls(Gtk.Label(xalign=0, wrap=True), "meta")
        box.pack_start(self.n_hint, False, False, 0)

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.listbox.set_can_focus(False)
        self.listbox.connect("row-activated", lambda _lb, row: self.session.anchor(row.idx))
        self.listbox.connect("button-press-event", self._list_right_click)
        self.rows = []
        self.textview = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD, left_margin=6, top_margin=6)

        self.n_stack = Gtk.Stack()
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.add(self.listbox)
        self.n_scroll = sc
        sc2 = Gtk.ScrolledWindow()
        sc2.add(self.textview)
        self.n_stack.add_named(sc, "list")
        self.n_stack.add_named(sc2, "edit")
        box.pack_start(self.n_stack, True, True, 0)
        return box

    # ================= behaviour =================
    def set_mode(self, mode):
        if self.editing:
            self._end_edit()
        bl = self._bottom_left()
        self.mode = mode
        self.stack.set_visible_child_name(mode)
        w, h = TICKER_SIZE if mode == "ticker" else NOTEPAD_SIZE
        self.set_size_request(w, h)
        self.resize(w, h)
        self._place(bl, h)
        # GTK3 on X11 sometimes ignores a shrink until after layout; repeat it once things settle
        GLib.idle_add(self._settle_size, w, h, bl)

    def _settle_size(self, w, h, bl):
        if self.get_size() != (w, h):
            self.resize(w, h)
            self._place(bl, h)
        return False

    def _bottom_left(self):
        pos = self.app.config.get("overlay_pos")
        if pos:
            return pos
        mon = Gdk.Display.get_default().get_primary_monitor() or Gdk.Display.get_default().get_monitor(0)
        g = mon.get_workarea()
        return [g.x + 24, g.y + g.height - 24]

    def _place(self, bottom_left, h):
        x, y = bottom_left
        self.move(int(x), max(0, int(y - h)))

    def show_overlay(self):
        self.set_mode(self.mode)
        self.show_all()
        self._update_edit_buttons()
        self.set_keep_above(True)

    def toggle(self):
        if self.get_visible():
            self.hide()
            self.user_hidden = True
        else:
            self.user_hidden = False
            self.show_overlay()

    def track_changed(self):
        """Lyrics for the current track changed (fetched/pasted): redraw and pick the right view."""
        self._on_track_changed()

    def _on_track_changed(self):
        t = self.session.track
        if self.editing:
            self._end_edit()
        self._rebuild_rows()
        # untimed lyrics open the notepad view; timed ones open the ticker
        want = "ticker" if (t and (t.is_timed or t.instrumental)) else "notepad"
        if not self.get_visible():
            self.mode = want
        elif want != self.mode:
            self.set_mode(want)

    def _rebuild_rows(self):
        for r in self.rows:
            self.listbox.remove(r)
        self.rows = []
        t = self.session.track
        for i, line in enumerate(t.lines if t else []):
            row = Gtk.ListBoxRow()
            row.set_can_focus(False)
            row.idx = i
            h = Gtk.Box(spacing=8, margin_start=4, margin_end=4)
            row.stamp = _cls(Gtk.Label(xalign=1, width_chars=6), "time")
            row.text = Gtk.Label(label=line or " ", xalign=0)
            row.text.set_line_wrap(True)
            h.pack_start(row.stamp, False, False, 0)
            h.pack_start(row.text, True, True, 0)
            row.add(h)
            row.set_activatable(bool(line.strip()))
            self.rows.append(row)
            self.listbox.add(row)
        self.listbox.show_all()
        self._last_cur = object()

    def _list_right_click(self, _lb, ev):
        if ev.button == 3:
            row = self.listbox.get_row_at_y(int(ev.y))
            if row:
                self.session.remove_anchor(row.idx)
            return True
        return False

    def _clear_anchors(self):
        self.session.clear_anchors()
        self.session.clock.reset()

    # ---------- editing lyric text ----------
    def _start_edit(self):
        t = self.session.track
        if not t:
            return
        self.editing = True
        self.textview.get_buffer().set_text("\n".join(t.lines))
        self.n_stack.set_visible_child_name("edit")
        # editing needs the keyboard: let this window take focus while editing
        self.set_accept_focus(True)
        self.present()
        self.textview.grab_focus()
        self._update_edit_buttons()

    def _save_edit(self):
        t = self.session.track
        buf = self.textview.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        lines = [l.rstrip() for l in text.strip("\n").splitlines()]
        if t:
            from .. import lrc
            if not t.has_lyrics and lrc.looks_like_lrc(text):
                new_lines, anchors, _ = lrc.parse(text)
                t.save_lyrics(new_lines, anchors)
            else:
                t.edit_lines(lines)
            self.app.track_updated(t)
        self._end_edit()
        self._rebuild_rows()

    def _end_edit(self):
        self.editing = False
        self.n_stack.set_visible_child_name("list")
        self.set_accept_focus(False)
        self._update_edit_buttons()

    def _update_edit_buttons(self):
        e = self.editing
        self.n_save.set_visible(e)
        self.n_cancel.set_visible(e)
        self.n_clear.set_visible(not e)
        self.n_edit.set_visible(not e)

    # ---------- hotkey cheat sheet ----------
    def _show_hotkeys(self, _button=None):
        """Toggle a small always-on-top cheat sheet next to the overlay."""
        if getattr(self, "_help", None) and self._help.get_visible():
            self._help.hide()
            return
        if not getattr(self, "_help", None):
            self._help = self._build_hotkey_help()
        self._help.show_all()
        x, y = self.get_position()
        hw, hh = self._help.get_size()
        _, oh = self.get_size()
        # sit just above the overlay, or below it if there's no room
        self._help.move(x, y - hh - 8 if y - hh - 8 > 0 else y + oh + 8)

    def _build_hotkey_help(self):
        win = Gtk.Window(title="Lyric Tracker hotkeys")
        win.set_keep_above(True)
        win.set_accept_focus(False)
        win.set_skip_taskbar_hint(True)
        win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        win.set_decorated(False)
        win.connect("delete-event", lambda *_: win.hide() or True)
        ebox = _cls(Gtk.EventBox(), "overlay-root")
        win.add(ebox)
        grid = Gtk.Grid(column_spacing=14, row_spacing=4, margin=12)
        ebox.add(grid)
        title = Gtk.Label(xalign=0)
        title.set_markup("<b>Global hotkeys</b>  (they work while a game has focus)")
        grid.attach(title, 0, 0, 2, 1)
        failed = {a: why for a, _, why in self.app.hotkey_failures()}
        r = 0
        for r, (action, accel) in enumerate(self.app.config["hotkeys"].items(), start=1):
            key = _cls(Gtk.Label(xalign=0), "time")
            key.set_text(pretty(accel))
            desc = HOTKEY_LABELS.get(action, action)
            if action in failed:
                desc += f"   ⚠ unavailable: {failed[action]}"
            grid.attach(key, 0, r, 1, 1)
            grid.attach(Gtk.Label(label=desc, xalign=0), 1, r, 1, 1)
        tips = _cls(Gtk.Label(xalign=0, wrap=True, max_width_chars=60), "meta")
        tips.set_text("Notepad view: click a line when it's sung to anchor it · right-click a line to remove "
                      "its anchor · drag the dark background to move the overlay.\n"
                      "Change the keys in ~/.config/lyric-tracker/config.json (restart to apply).")
        grid.attach(tips, 0, r + 1, 2, 1)
        close = _btn("Close", win.hide)
        close.set_halign(Gtk.Align.END)
        grid.attach(close, 1, r + 2, 1, 1)
        return win

    # ---------- per-frame update ----------
    def _tick(self):
        s = self.session
        self.app.sync.tick()
        s.tick()
        if not self.get_visible():
            return True
        st = s.state()
        t, now, dur = st["track"], st["now"], st["duration"]
        play_lbl = "⏸" if s.clock.running else "▶"
        self.t_play.set_label(play_lbl)
        self.n_play.set_label(play_lbl)
        sync = self.app.sync
        clock_txt = f"{fmt(now)} / {fmt(dur) if dur else '?:??'}"
        if sync.following and sync.offset:
            clock_txt = f"{sync.offset:+.0f}s  " + clock_txt
        if t:
            pos = f"{s.index + 1}/{len(s.album.tracks)}"
            meta = f"{pos}  {t.title} — {t.album.artist} · {t.album.title}"
            if sync.following:
                p = sync.player
                how = "" if p.position_reliable is not False else ", timed from track start"
                meta = f"🔗 {p.name}{how} · " + meta
        else:
            meta = "Nothing loaded — play something, or open the library (📚)"
        if sync.note:
            meta = sync.note
        for b in self._follow_btns:
            b.set_opacity(1.0 if sync.enabled else 0.4)
            b.set_tooltip_text("Following media players: ON (click to turn off)" if sync.enabled
                               else "Following media players: OFF (click to turn on)")
        self.t_meta.set_text(meta)
        self.n_meta.set_text(meta)
        self.t_time.set_text(clock_txt)
        self.n_time.set_text(clock_txt)
        if self.mode == "ticker":
            self._tick_ticker(st)
        elif not self.editing:
            self._tick_notepad(st)
        return True

    def _tick_ticker(self, st):
        t, now = st["track"], st["now"]
        lines = t.lines if t else []
        if not t:
            now_txt, next_txt = "♪", ""
        elif t.instrumental:
            now_txt, next_txt = "♪  (instrumental)", ""
        elif not t.has_lyrics:
            now_txt, next_txt = "♪  (no lyrics for this track)", "Add them from the library or the notepad view (☰)"
        elif not t.is_timed:
            now_txt, next_txt = "♪", "Not timed yet: open the notepad (☰) and click lines as they're sung"
        elif now < 0:
            now_txt, next_txt = f"♪  next track in {-now:.0f}s", lines[st["next"]] if st["next"] is not None else ""
        elif st["current"] is None:
            now_txt = "♪"
            next_txt = lines[st["next"]] if st["next"] is not None else ""
        else:
            now_txt = lines[st["current"]]
            next_txt = lines[st["next"]] if st["next"] is not None else ""
        if self.t_now.get_text() != now_txt:
            self.t_now.set_text(now_txt)
        self.t_next.set_text(next_txt)
        self.t_prog.set_fraction(st["line_frac"])

    def _tick_notepad(self, st):
        t, times, cur = st["track"], st["times"], st["current"]
        if not t or not t.has_lyrics:
            self.n_hint.set_text("No lyrics yet. Use “Edit text” to paste them, or fetch them from the library (📚).")
        elif not t.anchors:
            self.n_hint.set_text("Press ▶ when the song starts (or just click the first line when it's sung). "
                                 "Click each section's first line as you hear it; the lines in between fill in.")
        else:
            self.n_hint.set_text(f"{len(t.anchors)} anchor(s). Click a line to anchor it · right-click to remove an anchor.")
        for row in self.rows:
            i = row.idx
            ctx = row.get_style_context()
            (ctx.add_class if i == cur else ctx.remove_class)("active")
            tctx = row.text.get_style_context()
            if i in t.anchors:
                row.stamp.set_text(fmt(t.anchors[i]) + "⚓")
                tctx.add_class("anchored")
            else:
                row.stamp.set_text(fmt(times[i]) if i in times else "")
                tctx.remove_class("anchored")
        if cur is not None and cur != self._last_cur and cur < len(self.rows):
            row = self.rows[cur]
            alloc = row.get_allocation()
            adj = self.n_scroll.get_vadjustment()
            target = alloc.y - adj.get_page_size() / 3
            adj.set_value(max(0, min(target, adj.get_upper() - adj.get_page_size())))
        self._last_cur = cur

    # ---------- hover ----------
    def _hover(self, inside):
        self.t_buttons.set_reveal_child(inside)
        return False

    def _on_leave(self, _w, ev):
        if ev.detail != Gdk.NotifyType.INFERIOR:  # really left the window, not just entered a child
            self._hover(False)
        return False

    # ---------- dragging ----------
    def _drag_start(self, _w, ev):
        if ev.button == 1 and ev.type == Gdk.EventType.BUTTON_PRESS:
            x, y = self.get_position()
            self._drag = (ev.x_root - x, ev.y_root - y, ev.x_root, ev.y_root)
            self._dragging = False
        return False

    def _drag_move(self, _w, ev):
        if self._drag:
            ox, oy, sx, sy = self._drag
            if not self._dragging and abs(ev.x_root - sx) + abs(ev.y_root - sy) < 6:
                return False  # just a click, not a drag
            self._dragging = True
            self.move(int(ev.x_root - ox), int(ev.y_root - oy))
        return False

    def _drag_end(self, *_):
        moved = self._drag and self._dragging
        self._drag = None
        if moved:
            x, y = self.get_position()
            _, h = self.get_size()
            self.app.config["overlay_pos"] = [x, y + h]
            self.app.config.save()
        return False
