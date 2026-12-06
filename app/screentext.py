"""Find text laid over the picture (captions, titles, labels) with macOS's built-in text recognition.

Used to skip footage that already has text on it: the goal is clean, unlabeled footage. It reads the
frames that are extracted for the vision model anyway, so it adds under a second per video and needs
no extra model.

Modes:
- "middle" (default): captions, titles and labels: text over the middle of the picture, or wide text
  anywhere (a title banner at the top, subtitles at the bottom). Small text near the edges (corner logos,
  @handles, camera info like REC or 4K 60FPS) is ignored.
- "any": any text anywhere, small corner text too.
"""

import logging
import sys
from pathlib import Path

log = logging.getLogger("analyzer.screentext")

MODES = ("off", "middle", "any")
DEFAULT_MODE = "middle"

MIN_CONFIDENCE = 0.5
MIN_CHARS = 3  # letters or digits in a line; shorter finds are mostly noise
# "Middle" of the picture: the line's center is inside this box (0..1 from the left, 0..1 from the bottom).
MIDDLE_X = (0.2, 0.8)
MIDDLE_Y = (0.15, 0.85)
# Text at least this wide (share of the frame width) is a title or caption wherever it is.
WIDE = 0.4

_vision = None


def _load():
    global _vision
    if _vision is None:
        if sys.platform != "darwin":
            _vision = False
        else:
            try:
                import objc  # noqa: F401
                import Vision
                from Foundation import NSURL
                _vision = (Vision, NSURL)
            except ImportError as e:
                log.warning("text check unavailable: %s", e)
                _vision = False
    return _vision


def available() -> bool:
    return bool(_load())


def read_frame(path: Path) -> list[dict]:
    """The text lines in one image: text, confidence and box (x, y, w, h; 0..1, origin bottom-left)."""
    loaded = _load()
    if not loaded:
        return []
    Vision, NSURL = loaded
    import objc

    with objc.autorelease_pool():
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(False)
        if hasattr(request, "setAutomaticallyDetectsLanguage_"):
            request.setAutomaticallyDetectsLanguage_(True)
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(str(path)), None)
        ok, _err = handler.performRequests_error_([request], None)
        if not ok:
            return []
        lines = []
        for r in request.results() or []:
            candidates = r.topCandidates_(1)
            if not candidates:
                continue
            c = candidates[0]
            box = r.boundingBox()
            lines.append({
                "text": str(c.string()), "confidence": float(c.confidence()),
                "x": float(box.origin.x), "y": float(box.origin.y),
                "w": float(box.size.width), "h": float(box.size.height),
            })
        return lines


def _counts(line: dict) -> bool:
    return line["confidence"] >= MIN_CONFIDENCE and sum(ch.isalnum() for ch in line["text"]) >= MIN_CHARS


def _is_label(line: dict) -> bool:
    """A caption, title or label: over the middle of the picture, or wide. Small edge text is not."""
    if line["w"] >= WIDE:
        return True
    cx, cy = line["x"] + line["w"] / 2, line["y"] + line["h"] / 2
    return MIDDLE_X[0] <= cx <= MIDDLE_X[1] and MIDDLE_Y[0] <= cy <= MIDDLE_Y[1]


def verdict(frames: list[list[dict]], mode: str) -> tuple[bool, list[str]]:
    """Should the video be discarded for text on screen? Also returns the text that was found.

    Discarded when the text shows in 2+ frames (it stays on screen) or a frame has 2+ lines (several labels).
    "middle" counts captions, titles and labels (see _is_label); "any" counts text anywhere.
    """
    if mode not in ("middle", "any"):
        return False, []
    per_frame = [
        [line for line in lines if _counts(line) and (mode == "any" or _is_label(line))] for lines in frames
    ]
    with_text = sum(1 for lines in per_frame if lines)
    most = max((len(lines) for lines in per_frame), default=0)
    found: list[str] = []
    for lines in per_frame:
        for line in lines:
            text = line["text"].strip()
            if text and text not in found:
                found.append(text)
    return (with_text >= 2 or most >= 2), found[:12]


def check(frame_paths: list[Path], mode: str) -> tuple[bool, list[str]]:
    if mode not in ("middle", "any") or not available():
        return False, []
    return verdict([read_frame(p) for p in frame_paths], mode)
