"""User settings, stored in ~/.config/lyric-tracker/config.json."""
import json
import os
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "lyric-tracker"
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULT_HOTKEYS = {
    "play_pause": "<Ctrl><Alt>space",
    "nudge_back": "<Ctrl><Alt>Left",
    "nudge_fwd": "<Ctrl><Alt>Right",
    "anchor_next": "<Ctrl><Alt>a",
    "toggle_window": "<Ctrl><Alt>h",
    "prev_track": "<Ctrl><Alt>Page_Up",
    "next_track": "<Ctrl><Alt>Page_Down",
}

HOTKEY_LABELS = {
    "play_pause": "Play / pause the lyric clock",
    "nudge_back": "Nudge timing back 1 second",
    "nudge_fwd": "Nudge timing forward 1 second",
    "anchor_next": "Anchor the dimmed “next” line now",
    "toggle_window": "Show / hide the overlay",
    "prev_track": "Previous track",
    "next_track": "Next track",
}

DEFAULTS = {
    "library_root": str(Path.home() / "Music"),
    "track_gap": 2.0,          # seconds between tracks when auto-advancing an album
    "overlay_pos": None,       # [x, y] once the user drags the overlay
    "hotkeys": DEFAULT_HOTKEYS,
    "follow_players": True,    # follow media players on this computer (MPRIS)
    "streamed_root": str(Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
                         / "lyric-tracker" / "streamed"),
}


class Config(dict):
    def __init__(self):
        super().__init__(json.loads(json.dumps(DEFAULTS)))
        try:
            saved = json.loads(CONFIG_FILE.read_text())
            hk = {**DEFAULT_HOTKEYS, **saved.pop("hotkeys", {})}
            self.update(saved)
            self["hotkeys"] = hk
        except (OSError, ValueError):
            pass

    def save(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self, indent=2))
        tmp.replace(CONFIG_FILE)

    @property
    def library_root(self) -> Path:
        return Path(self["library_root"]).expanduser()

    @property
    def streamed_root(self) -> Path:
        return Path(self["streamed_root"]).expanduser()
