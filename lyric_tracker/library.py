"""The on-disk lyric library: <root>/<Artist>/<Album>/.

Each album folder holds the user's audio files (if any), lyric files next to
them named after the track (`01 Title.lrc` for timestamped lyrics,
`01 Title.txt` for plain lyrics), and a small `.lyric-tracker.json` with
anything that doesn't fit in those files: track order and lengths for albums
with no audio here (CD/phone), and anchors you've tapped in.

Rules for your files:
  * Fetched lyrics never overwrite an existing .lrc/.txt.
  * Editing lyric text in the app first copies the original to .lrc.bak/.txt.bak (once).
  * Anchors live in the JSON, so tapping anchors never rewrites your .lrc files.
"""
import difflib
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import lrc
from .timing import compute_times

META_NAME = ".lyric-tracker.json"
AUDIO_EXTS = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav", ".aac", ".wma", ".ape", ".wv"}
_NUM = re.compile(r"^\s*(?:(\d+)[-.])?(\d+)\s*(?:[-.]\s*)?")


def natural_key(s):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


def split_stem(stem):
    """'01 - Awakening' -> (1, 'Awakening'); '1-03 Song' -> (3, 'Song')."""
    m = _NUM.match(stem)
    if m and m.end() < len(stem):
        return int(m.group(2)), stem[m.end():].strip()
    return None, stem


def norm_title(s):
    """Loose form for matching titles across sources:
    'Miss Murder (Remastered 2011) - Live' -> 'missmurder'."""
    s = (s or "").lower()
    s = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", s)                      # (Remastered), [Live]
    s = re.sub(r"\s+-\s+.*\b(remaster|version|live|mono|stereo|edit|mix|demo)\b.*$", "", s)
    s = re.sub(r"\s+(feat\.?|ft\.?|featuring)\s.*$", "", s)
    s = s.replace("&", "and")
    s = re.sub(r"^the\s+", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def norm_artist(s):
    s = (s or "").lower().split(",")[0]
    s = s.replace("&", "and")
    s = re.sub(r"^the\s+", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def safe_name(name):
    name = re.sub(r'[/\\:*?"<>|]', "_", name).strip().rstrip(".")
    return name or "Unknown"


def audio_duration(path):
    try:
        import mutagen
        f = mutagen.File(str(path))
        if f is not None and f.info and f.info.length:
            return float(f.info.length)
    except Exception:
        pass
    return None


@dataclass
class Track:
    album: "Album"
    stem: str
    number: int = None
    title: str = ""
    audio: Path = None
    duration: float = None
    lines: list = field(default_factory=list)
    anchors: dict = field(default_factory=dict)
    kind: str = None            # 'lrc' | 'txt' | None
    synced_file: bool = False   # anchors came straight from an .lrc
    instrumental: bool = False  # marked with [au: instrumental]

    @property
    def has_lyrics(self):
        return any(l.strip() for l in self.lines)

    @property
    def is_timed(self):
        return bool(self.anchors)

    @property
    def status(self):
        if self.instrumental:
            return "instrumental"
        if not self.has_lyrics:
            return "missing"
        if self.synced_file:
            return "synced"
        if self.anchors:
            return "anchored"
        return "plain"

    def lyric_path(self, kind):
        return self.album.path / f"{self.stem}.{kind}"

    # -- mutation (always followed by album.save_meta()) --
    def set_anchors(self, anchors):
        self.anchors = dict(anchors)
        self.synced_file = False
        self.album.meta_track(self)["anchors"] = {str(k): v for k, v in self.anchors.items()}
        self.album.save_meta()

    def set_duration(self, secs):
        self.duration = secs
        self.album.meta_track(self)["duration"] = secs
        self.album.save_meta()

    def mark_instrumental(self):
        """Record that a song has no lyrics, the same way the user's existing files do."""
        path = self.lyric_path("lrc")
        if path.exists() or self.lyric_path("txt").exists():
            return False
        path.write_text("[au: instrumental]\n", encoding="utf-8")
        self.instrumental, self.kind = True, "lrc"
        return True

    def _backup(self, path):
        """Keep the very first version of a file as <name>.bak before we touch it."""
        bak = path.with_name(path.name + ".bak")
        if path.exists() and not bak.exists():
            shutil.copy2(path, bak)

    def save_lyrics(self, lines, anchors=None, overwrite=True):
        """Write lyrics: timed -> `<stem>.lrc`, untimed -> `<stem>.txt`.

        The other kind of file is retired (backed up, then removed) so it can't
        shadow the new one. With overwrite=False nothing happens if any lyric file exists.
        """
        kind = "lrc" if anchors else "txt"
        path, other = self.lyric_path(kind), self.lyric_path("txt" if anchors else "lrc")
        if not overwrite and (path.exists() or other.exists()):
            return False
        if kind == "lrc":
            text = lrc.format(lines, compute_times(lines, anchors, self.duration),
                              {"ar": self.album.artist, "al": self.album.title, "ti": self.title})
        else:
            text = "\n".join(lines).strip() + "\n"
        self._backup(path)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
        if other.exists():
            self._backup(other)
            other.unlink()
        self.lines, self.kind, self.instrumental = list(lines), kind, False
        self.anchors, self.synced_file = dict(anchors or {}), bool(anchors)
        mt = self.album.meta_track(self)
        mt.pop("anchors", None)
        self.album.save_meta()
        return True

    def edit_lines(self, new_lines):
        """Replace the lyric text, keeping anchors on lines whose text didn't change."""
        sm = difflib.SequenceMatcher(a=self.lines, b=new_lines, autojunk=False)
        remap = {}
        for tag, a0, a1, b0, _ in sm.get_opcodes():
            if tag == "equal":
                for k in range(a1 - a0):
                    remap[a0 + k] = b0 + k
        anchors = {remap[i]: t for i, t in self.anchors.items()
                   if i in remap and new_lines[remap[i]].strip()}
        if self.synced_file:
            # timestamps live in the file itself: rewrite it as .lrc (or .txt if none survive)
            self.save_lyrics(new_lines, anchors or None)
        else:
            self.save_lyrics(new_lines, None)
            if anchors:
                self.set_anchors(anchors)


class Album:
    def __init__(self, path: Path, artist=None, title=None, streamed=False):
        self.path = Path(path)
        self.streamed = streamed   # created automatically from a streaming player, outside the main library
        self.meta = {}
        self._load_meta()
        self.artist = self.meta.get("artist") or artist or self.path.parent.name
        self.title = self.meta.get("album") or title or self.path.name
        self.tracks = []
        self.loaded = False

    @property
    def meta_path(self):
        return self.path / META_NAME

    def _load_meta(self):
        try:
            self.meta = json.loads(self.meta_path.read_text())
        except (OSError, ValueError):
            self.meta = {}
        self.meta.setdefault("version", 1)
        self.meta.setdefault("tracks", [])

    def save_meta(self):
        self.meta["artist"] = self.artist
        self.meta["album"] = self.title
        self.path.mkdir(parents=True, exist_ok=True)
        tmp = self.meta_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.meta, indent=2, ensure_ascii=False))
        tmp.replace(self.meta_path)

    def meta_track(self, track):
        for mt in self.meta["tracks"]:
            if mt.get("stem") == track.stem:
                return mt
        mt = {"stem": track.stem, "number": track.number, "title": track.title}
        self.meta["tracks"].append(mt)
        return mt

    def load(self, force=False):
        """Read track list, durations and lyrics from disk."""
        if self.loaded and not force:
            return self
        files = [p for p in self.path.iterdir() if p.is_file()] if self.path.is_dir() else []
        audio = {p.stem: p for p in files if p.suffix.lower() in AUDIO_EXTS}
        lyric_stems = {p.stem for p in files if p.suffix.lower() in (".lrc", ".txt")}
        meta_by_stem = {mt["stem"]: mt for mt in self.meta["tracks"] if "stem" in mt}

        stems = [mt["stem"] for mt in self.meta["tracks"] if "stem" in mt]
        extra = audio.keys() if audio else lyric_stems
        stems += sorted((s for s in extra if s not in meta_by_stem), key=natural_key)
        if self.meta["tracks"] and not self.meta.get("ordered", False):
            stems.sort(key=lambda s: (meta_by_stem.get(s, {}).get("number") or split_stem(s)[0] or 999,
                                      natural_key(s)))

        self.tracks = []
        for stem in stems:
            mt = meta_by_stem.get(stem, {})
            num, title = split_stem(stem)
            t = Track(self, stem, mt.get("number") or num, mt.get("title") or title, audio.get(stem))
            t.duration = mt.get("duration") or (audio_duration(t.audio) if t.audio else None)
            self._read_lyrics(t)
            if "anchors" in mt:
                t.anchors = {int(k): float(v) for k, v in mt["anchors"].items()}
                t.synced_file = False
            self.tracks.append(t)
        self.loaded = True
        return self

    def _read_lyrics(self, t: Track):
        lrc_p, txt_p = t.lyric_path("lrc"), t.lyric_path("txt")
        if lrc_p.exists():
            text = lrc_p.read_text(encoding="utf-8", errors="replace")
            lines, anchors, tags = lrc.parse(text)
            if (not lines and "instrumental" in tags.get("au", "").lower()) or lrc.is_instrumental_text(lines):
                t.instrumental, t.kind = True, "lrc"
                return
            if lines:
                t.lines, t.anchors, t.kind, t.synced_file = lines, anchors, "lrc", True
                if not t.duration and tags.get("length"):
                    try:
                        m, s = tags["length"].split(":")
                        t.duration = int(m) * 60 + float(s)
                    except ValueError:
                        pass
                return
        if txt_p.exists():
            text = txt_p.read_text(encoding="utf-8", errors="replace")
            if lrc.is_instrumental_text(text.splitlines()):
                t.instrumental, t.kind = True, "txt"
                return
            if lrc.looks_like_lrc(text):
                lines, anchors, _ = lrc.parse(text)
                t.lines, t.anchors, t.kind, t.synced_file = lines, anchors, "txt", True
            else:
                t.lines = [l.rstrip() for l in text.strip().splitlines()]
                t.kind = "txt"

    def quick_status(self):
        """(tracks, tracks_with_lyrics) from a directory listing only: cheap enough for the album list."""
        try:
            files = [p for p in self.path.iterdir() if p.is_file()]
        except OSError:
            return 0, 0
        stems = {p.stem for p in files if p.suffix.lower() in AUDIO_EXTS}
        stems |= {mt["stem"] for mt in self.meta["tracks"] if "stem" in mt}
        lyr = {p.stem for p in files if p.suffix.lower() in (".lrc", ".txt")}
        if not stems:
            stems = lyr
        return len(stems), len(stems & lyr)

    def status_counts(self):
        self.load()
        c = {"synced": 0, "anchored": 0, "plain": 0, "missing": 0, "instrumental": 0}
        for t in self.tracks:
            c[t.status] += 1
        return c


class Library:
    def __init__(self, root: Path, streamed_root: Path = None):
        self.root = Path(root).expanduser()
        # songs heard in streaming players (Qobuz, Spotify…) that aren't in the main library
        self.streamed_root = Path(streamed_root).expanduser() if streamed_root else None
        self.albums = []

    def scan(self):
        """Find album folders (<root>/<Artist>/<Album>) that have audio, lyrics or our metadata."""
        albums = self._scan_root(self.root, False)
        if self.streamed_root:
            albums += self._scan_root(self.streamed_root, True)
        self.albums = albums
        return albums

    def _scan_root(self, root, streamed):
        albums = []
        if not root.is_dir():
            return albums
        for artist in sorted(root.iterdir(), key=lambda p: natural_key(p.name)):
            if not artist.is_dir() or artist.name.startswith("."):
                continue
            for album in sorted(artist.iterdir(), key=lambda p: natural_key(p.name)):
                if not album.is_dir() or album.name.startswith("."):
                    continue
                try:
                    ok = any(p.suffix.lower() in AUDIO_EXTS or p.suffix.lower() in (".lrc", ".txt")
                             or p.name == META_NAME for p in album.iterdir())
                except OSError:
                    ok = False
                if ok:
                    albums.append(Album(album, artist.name, album.name, streamed=streamed))
        return albums

    # ---------------- matching what a player is playing ----------------
    def find(self, artist, title, album_title=None, url=None):
        """Find (album, track_index) for a song. Returns None if it's not here."""
        hit = self._find_by_url(url)
        if hit:
            return hit
        na, nt, nal = norm_artist(artist), norm_title(title), norm_title(album_title)
        if not nt:
            return None
        best, best_score = None, 0
        for album in self.albums:
            aa = norm_artist(album.artist)
            if not na or not aa or not (aa == na or aa.startswith(na) or na.startswith(aa)):
                continue
            album.load()
            for i, t in enumerate(album.tracks):
                tt = norm_title(t.title)
                if tt == nt:
                    score = 3
                elif tt and difflib.SequenceMatcher(a=tt, b=nt).ratio() >= 0.88:
                    score = 1
                else:
                    continue
                if nal and norm_title(album.title) == nal:
                    score += 2
                if t.has_lyrics or t.instrumental:
                    score += 0.5
                if not album.streamed:
                    score += 0.25
                if score > best_score:
                    best, best_score = (album, i), score
        return best

    def _find_by_url(self, url):
        if not url or not url.startswith("file://"):
            return None
        from urllib.parse import unquote, urlparse
        path = Path(unquote(urlparse(url).path))
        folder = path.parent
        album = next((a for a in self.albums if a.path == folder), None)
        if album is None:
            if not folder.is_dir():
                return None
            album = Album(folder)  # a file outside the library: still use lyrics next to it
        album.load()
        for i, t in enumerate(album.tracks):
            if t.stem == path.stem:
                return album, i
        return None

    def add_streamed_track(self, artist, album_title, title, number=None, duration=None):
        """Remember a song from a streaming player in <streamed_root>/<Artist>/<Album>/."""
        album_title = album_title or "Singles"
        path = self.streamed_root / safe_name(artist) / safe_name(album_title)
        album = next((a for a in self.albums if a.path == path), None)
        if album is None:
            album = Album(path, artist, album_title, streamed=True)
            album.artist, album.title = artist, album_title
            self.albums.append(album)
        album.load(force=True)
        for i, t in enumerate(album.tracks):
            if norm_title(t.title) == norm_title(title):
                return album, i
        stem = safe_name(f"{number:02d} {title}" if number else title)
        album.meta["tracks"].append({"stem": stem, "number": number, "title": title, "duration": duration})
        album.save_meta()
        album.load(force=True)
        return album, next(i for i, t in enumerate(album.tracks) if t.stem == stem)

    def create_album(self, artist, title, tracks, mbid=None):
        """Create (or extend) an album folder from a tracklist [(number, title, seconds)]."""
        path = self.root / safe_name(artist) / safe_name(title)
        album = Album(path, artist, title)
        album.artist, album.title = artist, title
        if mbid:
            album.meta["mbid"] = mbid
        existing = album.load(force=True).tracks if path.is_dir() else []
        if existing:
            # the folder already has music: just record lengths for tracks we can match
            by_num = {t.number: t for t in existing}
            for num, name, secs in tracks:
                t = by_num.get(num)
                if t and secs and not t.duration:
                    album.meta_track(t)["duration"] = secs
        else:
            width = 2 if len(tracks) < 100 else 3
            album.meta["tracks"] = [
                {"stem": safe_name(f"{num:0{width}d} {name}"), "number": num, "title": name,
                 "duration": secs}
                for num, name, secs in tracks
            ]
        album.save_meta()
        album.load(force=True)
        return album
