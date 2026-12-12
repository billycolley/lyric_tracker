"""What's playing right now: an album, a position in it, and the lyric clock."""
from .timing import Clock, compute_times, current_line, next_line, ordered, set_anchor

FALLBACK_LEN = 240.0  # used only for the progress display when a track's length is unknown


class Session:
    def __init__(self, config):
        self.config = config
        self.album = None
        self.index = 0
        self.clock = Clock()
        self.listeners = []     # called with no args when the track changes
        self.external = None    # a media player driving the clock (see sync.py), or None for manual
        self._times_key = None
        self._times = {}

    # ---------- track selection ----------
    @property
    def track(self):
        if self.album and 0 <= self.index < len(self.album.tracks):
            return self.album.tracks[self.index]
        return None

    def load(self, album, index=0, autoplay=False):
        self.album = album.load()
        self.index = index
        self.external = None
        self.clock.reset()
        if autoplay:
            self.clock.play()
        self._changed()

    def step(self, delta, keep_running=None, start_at=0.0):
        if not self.album:
            return
        new = self.index + delta
        if not 0 <= new < len(self.album.tracks):
            return False
        running = self.clock.running if keep_running is None else keep_running
        self.index = new
        self.clock.reset()
        self.clock.set(start_at)
        if running:
            self.clock.play()
        self._changed()
        return True

    def _changed(self):
        self._times_key = None
        for cb in self.listeners:
            cb()

    # ---------- timing ----------
    @property
    def duration(self):
        t = self.track
        return t.duration if t and t.duration else None

    def times(self):
        t = self.track
        if not t:
            return {}
        key = (id(t), tuple(sorted(t.anchors.items())), len(t.lines), t.duration)
        if key != self._times_key:
            self._times = compute_times(t.lines, t.anchors, t.duration)
            self._times_key = key
        return self._times

    def now(self):
        return self.clock.now()

    def tick(self):
        """Advance to the next album track when this one runs out. Returns True if it advanced."""
        dur = self.duration
        if self.external is not None:
            return False  # the player moves between tracks itself
        if self.clock.running and dur and self.clock.now() >= dur:
            gap = float(self.config.get("track_gap", 2.0))
            over = self.clock.now() - dur
            if not self.step(+1, keep_running=True, start_at=over - gap):
                self.clock.pause()
                self.clock.set(dur)
            return True
        return False

    def state(self):
        """Everything the views need for one frame."""
        t = self.track
        now = self.clock.now()
        times = self.times()
        cur = current_line(times, now)
        nxt = next_line(t.lines, times, now) if t else None
        order = ordered(times)
        if cur is not None:
            pos = order.index(cur)
            end = times[order[pos + 1]] if pos + 1 < len(order) else (self.duration or times[cur] + 5)
            span = max(0.01, end - times[cur])
            line_frac = min(1.0, max(0.0, (now - times[cur]) / span))
        else:
            line_frac = 0.0
        return {"track": t, "now": now, "times": times, "current": cur, "next": nxt,
                "line_frac": line_frac, "duration": self.duration}

    # ---------- anchoring ----------
    def anchor(self, line):
        t = self.track
        if not t or not t.lines[line].strip():
            return
        if not self.clock.running:
            self.clock.play()
        anchors = dict(t.anchors)
        set_anchor(anchors, line, self.clock.now())
        t.set_anchors(anchors)
        self._times_key = None

    def anchor_next(self):
        st = self.state()
        if st["track"] and st["next"] is not None:
            self.anchor(st["next"])

    def remove_anchor(self, line):
        t = self.track
        if t and line in t.anchors:
            anchors = dict(t.anchors)
            del anchors[line]
            t.set_anchors(anchors)
            self._times_key = None

    def clear_anchors(self):
        t = self.track
        if t:
            t.set_anchors({})
            self._times_key = None
