"""Text on screen: find footage with captions, titles, subtitles, watermarks or other text over the picture.

Reads the frames already extracted for the vision model (data/frames/<id>/frame_*.jpg), so it needs no extra
model and adds well under a second per video. The reading is done by macOS's own Vision framework through a
small Swift helper (app/screentext.swift), built once on first use with the Xcode Command Line Tools; no
Python package is needed.

A video "has text" when readable text shows in 2 or more frames (it stays on screen) or one frame has 2 or
more lines of it. A single short word in one frame (a passing sign, a shirt) does not count. Every line that
was read is kept per frame in library.db (`video_text.frames_json`), so the rule can change later without
reading the frames again.
"""

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Self

from . import config

log = logging.getLogger("analyzer.screentext")

# Bump when the rule or the helper changes, so earlier results can be found and checked again.
RULE = 1
MIN_CONFIDENCE = 0.3   # Vision reports 0.3 / 0.5 / 1.0 for most lines; 0.3 still reads Chinese captions right
MIN_CHARS = 3          # letters or digits in a line; shorter finds are mostly noise
MIN_FRAMES = 2         # text in this many frames stays on screen
MIN_LINES = 2          # or this many lines in one frame

SOURCE = Path(__file__).with_name("screentext.swift")
_lock = threading.Lock()
_problem: str | None = None


def _binary_path() -> Path:
    digest = hashlib.sha1(SOURCE.read_bytes()).hexdigest()[:10]
    return config.DATA_DIR / "bin" / f"textscan-{digest}"


def helper() -> Path | None:
    """The built helper, building it the first time (about 10 s). None when this Mac can't build it."""
    global _problem
    if sys.platform != "darwin":
        _problem = "The text check uses macOS text recognition and only runs on a Mac."
        return None
    with _lock:
        target = _binary_path()
        if target.exists():
            return target
        compiler = shutil.which("xcrun") or shutil.which("swiftc")
        if not compiler:
            _problem = "Install Apple's Command Line Tools to check for text: run xcode-select --install in Terminal."
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        cmd = ([compiler, "swiftc"] if compiler.endswith("xcrun") else [compiler]) + ["-O", str(SOURCE), "-o", str(tmp)]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=300, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            _problem = f"Couldn't build the text reader: {e}"
            return None
        if res.returncode != 0 or not tmp.exists():
            _problem = "Couldn't build the text reader: " + (res.stderr.strip().splitlines() or ["unknown error"])[-1]
            log.warning("building %s failed: %s", SOURCE.name, res.stderr.strip()[-2000:])
            return None
        os.replace(tmp, target)
        for old in target.parent.glob("textscan-*"):
            if old != target:
                old.unlink(missing_ok=True)
        _problem = None
        log.info("built the text reader: %s", target.name)
        return target


def status() -> dict:
    """{"ok": bool, "hint": why not}, without building anything (the first check builds the helper)."""
    if sys.platform != "darwin":
        return {"ok": False, "hint": "The text check uses macOS text recognition and only runs on a Mac."}
    if _binary_path().exists() or shutil.which("xcrun") or shutil.which("swiftc"):
        return {"ok": _problem is None or _binary_path().exists(), "hint": None if _binary_path().exists() else _problem}
    return {"ok": False, "hint": "Install Apple's Command Line Tools to check for text: run xcode-select --install in Terminal."}


class Reader:
    """One helper process reading many frames: `with Reader() as r: r.read(paths)`."""

    def __init__(self) -> None:
        binary = helper()
        if binary is None:
            raise RuntimeError(_problem or "The text reader isn't available.")
        self.proc = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1)

    def read(self, frames: list[Path]) -> list[dict]:
        """Per frame: {"boxes": n, "lines": [...]} (or {"error": ...})."""
        assert self.proc.stdin and self.proc.stdout
        out = []
        for p in frames:
            self.proc.stdin.write(str(p).replace("\n", " ") + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("The text reader stopped unexpectedly.")
            out.append(json.loads(line))
        return out

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _counts(line: dict) -> bool:
    return line.get("conf", 0) >= MIN_CONFIDENCE and sum(ch.isalnum() for ch in line.get("text", "")) >= MIN_CHARS


def verdict(frames: list[dict]) -> tuple[bool, list[str]]:
    """Does the video have text on screen? Also the distinct text that was read (up to 12 lines)."""
    per_frame = [[ln for ln in f.get("lines", []) if _counts(ln)] for f in frames]
    with_text = sum(1 for lines in per_frame if lines)
    most = max((len(lines) for lines in per_frame), default=0)
    found: list[str] = []
    for lines in per_frame:
        for ln in lines:
            text = " ".join(ln["text"].split())
            if text and text not in found:
                found.append(text)
    return (with_text >= MIN_FRAMES or most >= MIN_LINES), found[:12]


# Reels are stricter: footage with any clearly readable line (a caption shown once, a title card) is left out of
# them, even when it stays in the library. Measured on 1,447 videos: it adds 6, all with real captions.
REEL_CONFIDENCE = 0.5
REEL_CHARS = 4


def unfit_for_reels(frames: list[dict]) -> bool:
    """Text a viewer would read in a reel: one clearly readable line in any frame is enough."""
    return any(ln.get("conf", 0) >= REEL_CONFIDENCE and sum(ch.isalnum() for ch in ln.get("text", "")) >= REEL_CHARS
               for f in frames for ln in f.get("lines") or [])


def frame_files(video_id: int) -> list[Path]:
    folder = config.FRAMES_DIR / str(video_id)
    if not folder.is_dir():
        return []
    return sorted(folder.glob("frame_*.jpg"), key=lambda p: int(p.stem.split("_")[1]))


def check(reader: Reader, frames: list[Path]) -> dict:
    """Read the frames and decide: {"has_text", "found", "frames"}."""
    results = reader.read(frames)
    has_text, found = verdict(results)
    return {"has_text": has_text, "found": found, "frames": results}
