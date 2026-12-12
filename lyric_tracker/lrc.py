"""Reading and writing LRC (timestamped lyrics) files."""
import re

_TS = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]")
_TAG = re.compile(r"^\[([a-zA-Z#]+):(.*)\]\s*$")


def is_instrumental_text(lines) -> bool:
    """True for placeholder 'lyrics' like '♪', '[Instrumental]' or '(instrumental)'."""
    words = " ".join(l.strip() for l in lines if l.strip())
    if not words:
        return False
    stripped = re.sub(r"[\s♪♫♩♬🎵🎶\[\]\(\)*.\-]+", " ", words).strip().lower()
    return stripped in ("", "instrumental")


def looks_like_lrc(text: str) -> bool:
    hits = sum(1 for l in text.splitlines() if _TS.match(l.strip()))
    return hits >= 3


def parse(text: str):
    """Parse LRC text.

    Returns (lines, anchors, tags): `lines` is the list of lyric strings in time
    order, `anchors` maps line index -> seconds, and `tags` holds metadata such
    as ar/ti/al/length. Empty timestamped lines become blank lines (block
    separators) with no anchor.
    """
    tags = {}
    entries = []  # (time, order, text)
    order = 0
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        stamps = []
        rest = raw
        while True:
            m = _TS.match(rest)
            if not m:
                break
            mins, secs = m.groups()
            stamps.append(int(mins) * 60 + float(secs.replace(":", ".")))
            rest = rest[m.end():]
        if stamps:
            # strip enhanced-LRC word timings like <00:12.34>
            rest = re.sub(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>", "", rest).strip()
            for t in stamps:
                entries.append((t, order, rest))
                order += 1
            continue
        m = _TAG.match(raw)
        if m:
            tags[m.group(1).lower()] = m.group(2).strip()
    offset = 0.0
    try:
        offset = float(tags.get("offset", 0)) / 1000.0
    except ValueError:
        pass
    entries.sort()
    lines, anchors = [], {}
    for t, _, txt in entries:
        if txt:
            anchors[len(lines)] = max(0.0, round(t + offset, 2))
            lines.append(txt)
        elif lines and lines[-1] != "":
            lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return lines, anchors, tags


def fmt_ts(t: float) -> str:
    t = max(0.0, t)
    m = int(t // 60)
    s = t - m * 60
    return f"[{m:02d}:{s:05.2f}]"


def format(lines, times, tags=None) -> str:
    """Build LRC text. `times` maps line index -> seconds for lyric lines;
    blank lines get the timestamp of the next timed line (or are skipped)."""
    out = [f"[{k}:{v}]" for k, v in (tags or {}).items()]
    for i, line in enumerate(lines):
        if line.strip():
            if i in times:
                out.append(fmt_ts(times[i]) + line)
        else:
            nxt = next((times[j] for j in range(i + 1, len(lines)) if j in times), None)
            if nxt is not None:
                out.append(fmt_ts(nxt))
    return "\n".join(out) + "\n"
