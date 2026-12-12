"""Online lookups: LRCLIB (lyrics), MusicBrainz (tracklists and lengths).

Each lyric source exposes `find(artist, title, album, duration) -> LyricResult | None`.
To add a fallback source later, write a module with that function and list it in LYRIC_SOURCES.
"""
from dataclasses import dataclass

import requests

USER_AGENT = "LyricTracker/0.1 (personal desktop lyric overlay)"
TIMEOUT = 15

_session = None


def http():
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers["User-Agent"] = USER_AGENT
    return _session


@dataclass
class LyricResult:
    source: str
    lines: list
    anchors: dict          # line index -> seconds; empty if the lyrics are plain text
    instrumental: bool = False


def find_lyrics(artist, title, album=None, duration=None):
    from . import lrclib
    for src in (lrclib,):
        try:
            res = src.find(artist, title, album, duration)
        except requests.RequestException:
            res = None
        if res:
            return res
    return None


def web_search_url(artist, title):
    from urllib.parse import quote_plus
    return "https://duckduckgo.com/?q=" + quote_plus(f'"{artist}" "{title}" lyrics')
