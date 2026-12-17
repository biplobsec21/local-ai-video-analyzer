"""A reel's transcript: timed segments, each with its timed words.

{"status": "speech" | "no_speech" | "no_audio", "language", "language_name", "model",
 "segments": [{"start", "end", "text", "edited", "words": [{"start", "end", "text"}]}]}

The subtitles are drawn from the words, so a segment's text is always its words joined. When the user edits
a segment's text, the words follow (normalize): same number of words keeps their times, otherwise the
segment's time is shared out over the new words by their length.
"""

from pathlib import Path

from .. import transcribe as whisper

# A word belongs to the segment around its middle, allowing this much slack at the segment edges.
EDGE = 0.3
MIN_SEGMENT = 0.2


def from_whisper(result: dict) -> dict:
    """Build the transcript from transcribe.transcribe(..., words=True)."""
    segments = [{"start": s["start"], "end": s["end"], "text": s["text"], "edited": False, "words": []}
                for s in result.get("segments") or []]
    for w in result.get("words") or []:
        mid = (w["start"] + w["end"]) / 2
        best, best_gap = None, EDGE
        for seg in segments:
            gap = 0.0 if seg["start"] <= mid <= seg["end"] else min(abs(mid - seg["start"]), abs(mid - seg["end"]))
            if gap <= best_gap:
                best, best_gap = seg, gap
                if gap == 0:
                    break
        if best is not None:  # words of lines dropped as made-up (music, loops) are dropped too
            best["words"].append(dict(w))
    for seg in segments:
        if seg["words"]:
            seg["words"].sort(key=lambda w: w["start"])
            seg["text"] = " ".join(w["text"] for w in seg["words"])
        else:
            seg["words"] = spread(seg["text"], seg["start"], seg["end"])
    return normalize({
        "status": result.get("status") or "no_speech",
        "language": result.get("language"),
        "language_name": result.get("language_name"),
        "model": result.get("model"),
        "segments": segments,
    }, duration=None)


def spread(text: str, start: float, end: float) -> list[dict]:
    """Share a stretch of time over the words of `text`, in proportion to their length."""
    tokens = text.split()
    if not tokens:
        return []
    total = sum(len(t) + 1 for t in tokens)
    span = max(end - start, 0.05 * len(tokens))
    out, t = [], start
    for tok in tokens:
        d = span * (len(tok) + 1) / total
        out.append({"start": round(t, 3), "end": round(t + d, 3), "text": tok})
        t += d
    out[-1]["end"] = round(start + span, 3)
    return out


def _words_follow_text(seg: dict) -> list[dict]:
    tokens = (seg.get("text") or "").split()
    words = [w for w in seg.get("words") or [] if str(w.get("text", "")).strip()]
    if [w["text"] for w in words] == tokens:
        return words
    if len(words) == len(tokens):  # a word was corrected: keep its time
        return [{**w, "text": tok} for w, tok in zip(words, tokens, strict=True)]
    return spread(" ".join(tokens), seg["start"], seg["end"])


def normalize(transcript: dict | None, duration: float | None) -> dict:
    """Make a transcript consistent after edits: segments in time order, inside the audio, not overlapping,
    not empty; words follow the text, stay inside their segment and in order."""
    t = dict(transcript or {})
    t.setdefault("status", "no_speech")
    segments = []
    for seg in sorted(t.get("segments") or [], key=lambda s: float(s.get("start") or 0)):
        text = " ".join(str(seg.get("text") or "").split())
        if not text:
            continue
        start = max(0.0, float(seg.get("start") or 0))
        end = float(seg.get("end") or start)
        if duration:
            start, end = min(start, duration), min(end, duration)
        if segments and start < segments[-1]["end"]:
            start = segments[-1]["end"]
        end = max(end, start + MIN_SEGMENT)
        if duration and end > duration:
            end = duration
            if end - start < 0.05:
                continue
        s = {"start": round(start, 3), "end": round(end, 3), "text": text, "edited": bool(seg.get("edited")),
             "words": seg.get("words") or []}
        words = _words_follow_text(s)
        clamped, last = [], s["start"]
        for w in words:
            ws = min(max(float(w["start"]), last), s["end"])
            we = min(max(float(w["end"]), ws), s["end"])
            clamped.append({"start": round(ws, 3), "end": round(we, 3), "text": w["text"]})
            last = ws
        s["words"] = clamped
        segments.append(s)
    t["segments"] = segments
    if segments and t["status"] != "speech":
        t["status"] = "speech"  # text added by hand to a file without detected speech
    return t


def mark_edits(old: dict | None, new: dict) -> dict:
    """Flag segments whose text or times differ from what was saved before."""
    before = {(round(s["start"], 2), round(s["end"], 2), s["text"]) for s in (old or {}).get("segments") or []}
    for s in new.get("segments") or []:
        if (round(s["start"], 2), round(s["end"], 2), s["text"]) not in before:
            s["edited"] = True
    return new


# ---------- files to download ----------

def _ts(t: float, sep: str = ",") -> str:
    ms = round(max(t, 0) * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"


def to_srt(transcript: dict) -> str:
    cues = [f"{i}\n{_ts(s['start'])} --> {_ts(s['end'])}\n{s['text']}\n"
            for i, s in enumerate(transcript.get("segments") or [], 1)]
    return "\n".join(cues)


def to_word_srt(transcript: dict) -> str:
    words = [w for s in transcript.get("segments") or [] for w in s["words"]]
    return "\n".join(f"{i}\n{_ts(w['start'])} --> {_ts(w['end'])}\n{w['text'].strip()}\n" for i, w in enumerate(words, 1))


def to_txt(transcript: dict) -> str:
    def hms(t: float) -> str:
        s = int(t)
        return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"

    return "".join(f"[{hms(s['start'])} --> {hms(s['end'])}] {s['text']}\n" for s in transcript.get("segments") or [])


def run(audio: Path, language: str | None = None) -> dict:
    """Transcribe a narration in full, with word timings (runs whisper; call it holding the model lock).
    language: what is spoken, when it is known already; None = detect it."""
    return from_whisper(whisper.transcribe(audio, max_seconds=0, words=True, language=language))
