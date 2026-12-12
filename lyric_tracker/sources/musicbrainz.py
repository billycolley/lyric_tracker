"""MusicBrainz lookups for album tracklists and track lengths."""
import threading
import time
from dataclasses import dataclass

from . import TIMEOUT, http

API = "https://musicbrainz.org/ws/2"
_lock = threading.Lock()
_last = 0.0


def _get(path, **params):
    """MusicBrainz asks clients to send at most one request per second."""
    global _last
    with _lock:
        wait = 1.1 - (time.monotonic() - _last)
        if wait > 0:
            time.sleep(wait)
        _last = time.monotonic()
    r = http().get(f"{API}/{path}", params={**params, "fmt": "json"}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def _q(s):
    return '"' + s.replace("\\", "").replace('"', "") + '"'


@dataclass
class Release:
    id: str
    title: str
    artist: str
    date: str
    country: str
    formats: str
    track_count: int
    disambiguation: str = ""

    def label(self):
        bits = [self.date or "????", self.country or "", self.formats, f"{self.track_count} tracks"]
        extra = f" ({self.disambiguation})" if self.disambiguation else ""
        return f"{self.artist} — {self.title}{extra}   ·   " + " · ".join(b for b in bits if b)


def search_releases(artist, album, limit=15):
    q = f"release:{_q(album)}"
    if artist:
        q += f" AND artist:{_q(artist)}"
    data = _get("release/", query=q, limit=limit)
    out = []
    for r in data.get("releases", []):
        credit = "".join(c.get("name", "") + c.get("joinphrase", "") for c in r.get("artist-credit", []))
        fmts = sorted({m.get("format") or "?" for m in r.get("media", [])})
        out.append(Release(r["id"], r.get("title", ""), credit, r.get("date", ""), r.get("country", ""),
                           "+".join(fmts), r.get("track-count", 0), r.get("disambiguation", "")))
    return out


def tracklist(release_id):
    """Return [(number, title, seconds_or_None)], numbered straight through across discs."""
    data = _get(f"release/{release_id}", inc="recordings")
    tracks, n = [], 0
    for medium in data.get("media", []):
        for t in medium.get("tracks", []):
            n += 1
            ms = t.get("length") or (t.get("recording") or {}).get("length")
            tracks.append((n, t.get("title", f"Track {n}"), round(ms / 1000, 1) if ms else None))
    return tracks
