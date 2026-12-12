"""LRCLIB (https://lrclib.net): a free, open lyrics database with timestamped lyrics."""
import re

from .. import lrc
from . import TIMEOUT, LyricResult, http

API = "https://lrclib.net/api"


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _to_result(rec):
    if rec.get("instrumental") or lrc.is_instrumental_text(
            (rec.get("plainLyrics") or "").splitlines() + lrc.parse(rec.get("syncedLyrics") or "")[0]):
        return LyricResult("LRCLIB", [], {}, instrumental=True)
    if rec.get("syncedLyrics"):
        lines, anchors, _ = lrc.parse(rec["syncedLyrics"])
        if lines:
            return LyricResult("LRCLIB", lines, anchors)
    if rec.get("plainLyrics"):
        return LyricResult("LRCLIB", [l.rstrip() for l in rec["plainLyrics"].strip().splitlines()], {})
    return None


def find(artist, title, album=None, duration=None):
    s = http()
    if duration:
        params = {"artist_name": artist, "track_name": title, "duration": round(duration)}
        if album:
            params["album_name"] = album
        r = s.get(f"{API}/get", params=params, timeout=TIMEOUT)
        if r.status_code == 200:
            res = _to_result(r.json())
            if res and (res.anchors or res.instrumental):
                return res
    r = s.get(f"{API}/search", params={"artist_name": artist, "track_name": title}, timeout=TIMEOUT)
    if r.status_code != 200:
        return None
    cands = [c for c in r.json() if _norm(c.get("artistName")) == _norm(artist)
             or _norm(artist) in _norm(c.get("artistName"))]
    if not cands:
        return None

    def score(c):
        d = abs((c.get("duration") or 0) - duration) if duration else 0
        return (
            0 if (not duration or d <= 3) else 1,      # length matches the track
            0 if c.get("syncedLyrics") else 1,          # prefer timestamped
            0 if _norm(c.get("trackName")) == _norm(title) else 1,
            0 if album and _norm(c.get("albumName")) == _norm(album) else 1,
            d,
        )

    for c in sorted(cands, key=score):
        res = _to_result(c)
        if res:
            # synced lyrics from a different-length version (live/remaster) would drift
            if res.anchors and duration and c.get("duration") and abs(c["duration"] - duration) > 3:
                res = LyricResult("LRCLIB (plain; timing was for another version)", res.lines, {})
            return res
    return None
