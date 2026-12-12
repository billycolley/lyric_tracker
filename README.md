# Lyric Tracker

An always-on-top lyric overlay for Linux (X11) that follows music you play anywhere:
on this PC, your phone or a CD player.

## Run

```bash
./run.sh
```

First-time setup, already done on this machine:
`python3 -m venv --system-site-packages .venv && .venv/bin/pip install mutagen`.
GTK3, `requests` and `python-xlib` come from the system.

## How it works

- **Library window**: lists `<library>/<Artist>/<Album>/` folders (the default is `~/Music`; change it in ⚙ Settings).
  - **➕ Add album**: search MusicBrainz for the tracklist and track lengths, or type the tracklist in yourself.
  - **⬇ Fetch missing lyrics**: looks each song up on [LRCLIB](https://lrclib.net). Timestamped lyrics are saved as `NN Title.lrc`, plain ones as `NN Title.txt`.
  - **📋 Paste lyrics** / **🔎 Search the web**: for songs LRCLIB doesn't have.
  - Click a track's length to correct it. Double-click a track to play it.
- **Overlay**: a small window that stays on top and never takes focus. Drag it anywhere; it remembers where you put it.
  - **Ticker view**: the current line, a progress bar for that line, and the next line dimmed. The buttons appear when you hover over it.
  - **Notepad view**: press ▶ when the song starts, then click a line when it's sung to *anchor* it. Lines between anchors fill in automatically. Right-click a line to remove its anchor.
  - Albums move to the next track on their own when a track's length runs out (the gap between tracks is set in Settings).
- **Following players on this PC** (🔗 in the overlay, or ⚙ Settings): when Strawberry, VLC, Spotify,
  or a browser tab (Qobuz, YouTube…) plays music, the overlay loads that song and follows it.
  - Local files are matched by path; streamed songs by artist + title (+ album).
  - Players that report their position (most desktop players) are followed exactly, including seeking.
    Browsers often don't, so the overlay says "timed from track start" and starts the clock when the track changes. Use ±1s if it drifts.
  - While following, ▶/⏮/⏭ and their hotkeys control the player itself. ±1s shifts the lyric timing, and ⟲ undoes the shift.
  - Streamed songs that aren't in your library get their lyrics saved to `~/.local/share/lyric-tracker/streamed/`
    (they appear in the library marked ☁). Library songs with no lyrics yet are looked up and saved next to the music.
  - Choosing a track by hand in the library stops following until the player moves to a new song.
  - Videos with no album and no lyrics found online are ignored, so a YouTube vlog won't take over the overlay.
- **Global hotkeys**: click ⌨ in the overlay for the cheat sheet. Change the keys in `~/.config/lyric-tracker/config.json`.

## Your files are safe

- Fetched lyrics never overwrite an existing `.lrc` or `.txt`.
- Anchors are stored in `<album>/.lyric-tracker.json`. Anchoring never rewrites your `.lrc` files.
- Editing or replacing lyric text first keeps the original as `<name>.lrc.bak` / `.txt.bak`.

## Tests

```bash
.venv/bin/python -m pytest -q tests
```
