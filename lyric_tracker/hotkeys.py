"""Global hotkeys on X11: shortcuts that work while a game or other app has focus.

Uses XGrabKey on the root window from a background thread and hands each
keypress to the GTK main loop. If something else already owns a combo, it's
reported in `failed` instead of crashing.

Note: a game that grabs the whole keyboard (rare under Proton; some native
fullscreen games do) blocks these shortcuts while it has focus.
"""
import re
import threading
import time

from gi.repository import GLib
from Xlib import X, XK, display, error

_MODS = {
    "ctrl": X.ControlMask, "control": X.ControlMask, "primary": X.ControlMask,
    "alt": X.Mod1Mask, "shift": X.ShiftMask, "super": X.Mod4Mask, "win": X.Mod4Mask,
}
# Also grab with NumLock / CapsLock / both, so the shortcut works whatever lock is on.
_LOCKS = (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask)
_REPEATABLE = {"nudge_back", "nudge_fwd"}


def parse_accel(accel):
    """'<Ctrl><Alt>space' -> (modmask, keysym)."""
    mods = 0
    for m in re.findall(r"<([^>]+)>", accel):
        mods |= _MODS.get(m.lower(), 0)
    key = re.sub(r"<[^>]+>", "", accel).strip()
    sym = XK.string_to_keysym(key)
    if sym == 0 and len(key) == 1:
        sym = XK.string_to_keysym(key.lower())
    return mods, sym


def pretty(accel):
    mods = [m.capitalize() for m in re.findall(r"<([^>]+)>", accel)]
    key = re.sub(r"<[^>]+>", "", accel).strip()
    key = {"space": "Space", "Left": "←", "Right": "→", "Up": "↑", "Down": "↓",
           "Page_Up": "PgUp", "Page_Down": "PgDn"}.get(key, key.upper() if len(key) == 1 else key)
    return "+".join(mods + [key])


class Hotkeys:
    def __init__(self, bindings, callback):
        """bindings: {action: accel}; callback(action) runs on the GTK main thread."""
        self.callback = callback
        self.failed = []
        self._map = {}
        self._last = {}
        try:
            self.d = display.Display()
        except Exception as e:  # no X display (e.g. Wayland-only)
            self.d = None
            self.failed = [(a, accel, str(e)) for a, accel in bindings.items()]
            return
        self.root = self.d.screen().root
        for action, accel in bindings.items():
            mods, sym = parse_accel(accel)
            code = self.d.keysym_to_keycode(sym) if sym else 0
            if not code or not mods:
                self.failed.append((action, accel, "unknown key"))
                continue
            catcher = error.CatchError(error.BadAccess)
            for lock in _LOCKS:
                self.root.grab_key(code, mods | lock, True, X.GrabModeAsync, X.GrabModeAsync,
                                   onerror=catcher)
            self.d.sync()
            if catcher.get_error():
                self.failed.append((action, accel, "already used by another program"))
                for lock in _LOCKS:
                    self.root.ungrab_key(code, mods | lock)
                continue
            self._map[(code, mods)] = action
        self.d.sync()
        threading.Thread(target=self._loop, daemon=True, name="hotkeys").start()

    def _loop(self):
        relevant = X.ControlMask | X.Mod1Mask | X.ShiftMask | X.Mod4Mask
        while True:
            ev = self.d.next_event()
            if ev.type != X.KeyPress:
                continue
            action = self._map.get((ev.detail, ev.state & relevant))
            if not action:
                continue
            now = time.monotonic()
            if action not in _REPEATABLE and now - self._last.get(action, 0) < 0.3:
                continue  # ignore key auto-repeat for toggles
            self._last[action] = now
            GLib.idle_add(self.callback, action)
