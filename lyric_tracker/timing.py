"""Turning a handful of anchors into a start time for every lyric line."""
import time


def lyric_indices(lines):
    return [i for i, l in enumerate(lines) if l.strip()]


def compute_times(lines, anchors, duration=None):
    """Return {line_index: start_seconds} for every lyric line at or after the first anchor.

    - Anchored lines keep their exact times.
    - Lines between two anchors are spread out by text length, so a long line
      gets more time than a short "oh-oh".
    - Lines after the last anchor continue at the average pace seen so far.
      With only one anchor they spread out to the end of the song.
    - Lines before the first anchor get no time, so they aren't shown yet.
    """
    idx = lyric_indices(lines)
    pos = {li: p for p, li in enumerate(idx)}
    pts = sorted((pos[i], t) for i, t in anchors.items() if i in pos)
    if not pts:
        return {}
    weight = [max(4, len(lines[i])) for i in idx]
    times = {}
    paces = []  # seconds per character
    for (pa, ta), (pb, tb) in zip(pts, pts[1:]):
        span = sum(weight[pa:pb])
        if tb > ta and span:
            paces.append((tb - ta) / span)
        acc = 0
        for p in range(pa, pb):
            times[idx[p]] = ta + (tb - ta) * acc / span
            acc += weight[p]
    plast, tlast = pts[-1]
    tail = weight[plast:]
    if paces:
        pace = sum(paces) / len(paces)
    elif duration and duration > tlast:
        pace = (duration - tlast) / sum(tail)
    else:
        pace = 0.12  # ~3.5s for a 30-character line
    acc = 0
    for p in range(plast, len(idx)):
        t = tlast + pace * acc
        if duration:
            t = min(t, duration)
        times[idx[p]] = t
        acc += weight[p]
    return times


def ordered(times):
    return sorted(times, key=lambda i: (times[i], i))


def current_line(times, t):
    """Line index active at time t, or None before the first lyric."""
    best = None
    for i in ordered(times):
        if times[i] <= t:
            best = i
        else:
            break
    return best


def next_line(lines, times, t):
    """The upcoming lyric line: the one after the current line, or the first line."""
    idx = lyric_indices(lines)
    cur = current_line(times, t)
    if cur is None:
        later = [i for i in idx if i in times and times[i] > t]
        return later[0] if later else (idx[0] if idx else None)
    after = [i for i in idx if i > cur]
    return after[0] if after else None


def set_anchor(anchors, line, t):
    """Anchor `line` at time t, dropping anchors that would put lines out of order."""
    for i in list(anchors):
        if (i < line and anchors[i] >= t) or (i > line and anchors[i] <= t):
            del anchors[i]
    anchors[line] = round(max(0.0, t), 2)


class Clock:
    """A pausable stopwatch. It can go negative to count down a gap before a track."""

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

    def toggle(self):
        self.pause() if self.running else self.play()

    def set(self, t):
        self._offset = t
        self._start = time.monotonic()

    def reset(self):
        self.running = False
        self._offset = 0.0

    def nudge(self, secs):
        self.set(self.now() + secs)


def fmt(t):
    neg = t < 0
    t = abs(int(t))
    return f"{'-' if neg else ''}{t // 60}:{t % 60:02d}"
