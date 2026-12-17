"""The footage track: clips that cover the reel from start to end, with no black gaps.

A clip is {"video_id", "start", "end", "in_point", "segment", "manual"} plus where it sits in the frame (crop, scale,
position: framing.KEYS, defaults framing.DEFAULT): library video `video_id` plays from
`in_point` (seconds into the source) during start..end of the reel. video_id ORIGINAL (0) is the reel's own video:
the narration file's picture, for a reel that keeps it instead of library footage. By default each clip covers one transcript
segment, from its start to the next segment's start, so pauses are covered by the clip before them.
"""

import itertools

from . import framing

MIN_CLIP = 0.1
ORIGINAL = 0  # the reel's own video (library ids start at 1)
# A clip shorter than its time on screen is slowed down to this speed at most, then looped.
MIN_SPEED = 0.6


def slots(segments: list[dict], duration: float) -> list[tuple[float, float]]:
    """Time on screen for each segment's clip."""
    if not segments:
        return []
    starts = [0.0] + [s["start"] for s in segments[1:]]
    ends = [s["start"] for s in segments[1:]] + [duration]
    return [(round(a, 3), round(max(b, a), 3)) for a, b in zip(starts, ends, strict=True)]


def build(segments: list[dict], duration: float, picks: dict[int, int]) -> list[dict]:
    """One clip per segment with a pick (segment index -> video id); segments without one are covered by
    the clip before them."""
    clips = []
    for i, (start, end) in enumerate(slots(segments, duration)):
        if i in picks:
            clips.append({"video_id": picks[i], "start": start, "end": end, "in_point": 0.0,
                          "segment": i, "manual": False})
    return normalize(clips, duration)


def original(duration: float) -> list[dict]:
    """The timeline of a reel that keeps its own video: one clip of it, in step with the narration."""
    return normalize([{"video_id": ORIGINAL, "start": 0.0, "end": duration, "in_point": 0.0, "segment": None,
                       "manual": True}], duration)


def normalize(clips: list[dict] | None, duration: float) -> list[dict]:
    """Sort, close gaps (the clip before stretches), remove overlaps and tiny clips, and make the track
    run exactly from 0 to the end of the audio."""
    good = []
    for c in clips or []:
        try:
            vid = int(c["video_id"])
            start, end = float(c["start"]), float(c["end"])
        except (KeyError, TypeError, ValueError):
            continue
        good.append({"video_id": vid, "start": max(0.0, start), "end": min(end, duration) if duration else end,
                     "in_point": max(0.0, float(c.get("in_point") or 0)),
                     "segment": c.get("segment"), "manual": bool(c.get("manual")), **framing.clean(c)})
    good.sort(key=lambda c: c["start"])
    out: list[dict] = []
    for c in good:
        if out:
            if c["start"] > out[-1]["end"]:
                out[-1]["end"] = c["start"]  # a gap: the clip before plays on over it
            else:
                c["start"] = out[-1]["end"]  # an overlap: this clip starts when the one before ends
        if c["end"] - c["start"] < MIN_CLIP:
            continue
        out.append(c)
    if not out:
        return []
    out[0]["start"] = 0.0
    for a, b in itertools.pairwise(out):
        a["end"] = b["start"]
    out[-1]["end"] = duration if duration else out[-1]["end"]
    for c in out:
        c["start"], c["end"], c["in_point"] = round(c["start"], 3), round(c["end"], 3), round(c["in_point"], 3)
    return [c for c in out if c["end"] - c["start"] >= MIN_CLIP / 2]


def cut_range(clips: list[dict], a: float, b: float, duration: float) -> list[dict]:
    """Cut the footage between a and b out of the track: the footage after b moves back to start at a (the clip that
    plays at b goes on from the same point of its source), so what plays after the range is unchanged in content but
    starts sooner. The clips after that clip keep their times, so the narration's later sentences keep their footage.
    The same as the editor's cutRange()."""
    a, b = max(0.0, a), min(b, duration)
    if b - a < MIN_CLIP or not clips:
        return [dict(c) for c in clips]
    tail = next((c for c in clips if c["start"] <= b < c["end"]), None)
    out = []
    for c in clips:
        if c["end"] <= a or c["start"] >= b:
            if c is not tail:
                out.append(dict(c))
            continue
        if c["start"] < a:
            out.append({**c, "end": a})
        if c is tail:
            out.append({**c, "start": a, "in_point": round(c["in_point"] + (b - c["start"]), 3), "manual": True})
    return normalize(out, duration)


def playback(clip: dict, source_duration: float | None, extra: float = 0.0) -> dict:
    """How a clip fills its time: {"speed": 0.6-1, "loop": bool}. `extra` is crossfade overlap."""
    span = clip["end"] - clip["start"] + extra
    available = (source_duration or 0) - clip["in_point"]
    if not source_duration or available >= span:
        return {"speed": 1.0, "loop": False}
    if available >= span * MIN_SPEED:
        return {"speed": round(available / span, 4), "loop": False}
    return {"speed": 1.0, "loop": True}
