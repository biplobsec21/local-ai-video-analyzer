"""The text shown in a reel's own video, read for its SEO.

A reel that keeps its own video can say its subject only on screen: reel 30 teaches five words of Surah Al-Fatihah,
shows "Al-Fatihah 1:2" and the Arabic, and never says Arabic, salah or Fatihah. Library footage is not read: it is
stock video, and what it shows is not what the reel is about.

Frames are taken every couple of seconds, only where the reel's own video is on the timeline, and read by the text
reader of app/screentext.py (macOS, Latin and Arabic among others; nothing leaves this Mac). The result is kept in
the reel's folder until the video or its place on the timeline changes.
"""

import json
import logging
import re
import tempfile
from pathlib import Path

from .. import media, screentext
from . import store, timeline

log = logging.getLogger("reelgen.onscreen")

RULE = 1          # raise it when what is read or kept changes, so reels are read again
EVERY = 2.0       # seconds between frames
MAX_FRAMES = 45   # a longer video is sampled more thinly
FRAME_SIDE = 1280  # small lines ("Al-Fatihah 1:2") still read right at this size
HANDLE = re.compile(r"^@|^\W*(https?://|www\.)|\.(com|net|org)\b", re.IGNORECASE)  # a channel's mark, not the subject


def samples(p: dict) -> list[tuple[float, float]]:
    """(time in the reel, time in its own video) of each frame to read; [] when the reel doesn't show its own video."""
    duration = p.get("duration") or 0
    own = [c for c in p.get("timeline") or [] if c["video_id"] == timeline.ORIGINAL]
    if not own or duration <= 0 or p.get("source_width") == 0:  # 0: checked, the file has no picture
        return []
    count = max(1, min(MAX_FRAMES, round(duration / EVERY)))
    out = []
    for at in media.frame_times(duration, count):
        clip = next((c for c in own if c["start"] <= at < c["end"]), None)
        if clip:
            out.append((round(at, 2), round(clip["in_point"] + at - clip["start"], 2)))
    return out


def readable(line: dict) -> bool:
    """A line worth keeping. The reader is unsure (0.3) of nearly all vowelled Arabic, which it still reads right;
    Latin letters at that confidence are noise."""
    text = line.get("text") or ""
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) < screentext.MIN_CHARS or HANDLE.search(text):
        return False
    latin = sum(ch.isascii() for ch in letters) > len(letters) / 2
    return line.get("conf", 0) >= (screentext.REEL_CONFIDENCE if latin else screentext.MIN_CONFIDENCE)


def _cache(p: dict) -> Path:
    return store.project_dir(p["id"]) / "onscreen.json"


def _key(p: dict, frames: list) -> list | None:
    """What the kept result depends on: the file and the frames taken."""
    try:
        s = Path(p.get("audio_path") or "").stat()
    except OSError:
        return None
    return [RULE, s.st_size, int(s.st_mtime), [list(f) for f in frames]]


def cached(p: dict) -> list[dict]:
    """What was read before: [{"at": seconds, "lines": [text, ...]}]. [] when it wasn't, or the reel changed since."""
    frames = samples(p) if p.get("id") else []
    if not frames:
        return []
    try:
        kept = json.loads(_cache(p).read_text(encoding="utf-8"))
        return kept["frames"] if kept["key"] == _key(p, frames) else []
    except (OSError, ValueError, KeyError, TypeError):
        return []


def read(p: dict) -> list[dict]:
    """Read the text on screen (a few seconds), or take what was read before. Never raises: the SEO can be written
    without it."""
    frames = samples(p) if p.get("id") else []
    key = _key(p, frames) if frames else None
    if not key:
        return []
    try:
        if json.loads(_cache(p).read_text(encoding="utf-8"))["key"] == key:
            return cached(p)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        with tempfile.TemporaryDirectory(prefix="onscreen-") as tmp:
            taken = []
            for i, (at, source) in enumerate(frames):
                out = Path(tmp) / f"frame_{i}.jpg"
                if media.grab(Path(p["audio_path"]), source, out, FRAME_SIDE):
                    taken.append((at, out))
            with screentext.Reader() as reader:
                results = reader.read([f for _, f in taken])
    except (RuntimeError, OSError, ValueError) as e:  # not a Mac, no Command Line Tools, or the reader stopped
        log.warning("the text on screen of reel %s could not be read: %s", p["id"], e)
        return []
    shown = []
    for (at, _), r in zip(taken, results, strict=True):
        lines = [" ".join(ln["text"].split()) for ln in r.get("lines") or [] if readable(ln)]
        if lines:
            shown.append({"at": at, "lines": lines})
    if taken:
        try:
            _cache(p).write_text(json.dumps({"key": key, "frames": shown}, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            log.warning("could not keep the text on screen of reel %s: %s", p["id"], e)
    log.info("text on screen of reel %s: %d of %d frames have some", p["id"], len(shown), len(taken))
    return shown
