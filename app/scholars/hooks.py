"""The hook of a talk: the words that would stop someone scrolling if a reel opened with them.

As with the quotes, the model only answers with sentence numbers; the words are copied from the transcript. A hook is
going to be cut out of the video, so its edges are then timed word by word (a short, second listen): the transcript's own
times belong to whole lines, and a sentence often ends in the middle of one."""

import logging
import math
import re
import subprocess
import tempfile
from array import array
from pathlib import Path

from .. import config, transcribe
from . import insight

log = logging.getLogger("analyzer.scholars")

KINDS = {
    "question": "asks something the listener needs the answer to",
    "warning": "a danger or mistake, often one people don't know they make",
    "surprise": "a claim or fact that is hard to believe",
    "promise": "a reward, a benefit, or how to get something",
    "story": "the moment a story gets tense",
    "feeling": "words that touch the heart",
}
MAX = 4  # asked for; the talk's own opening may be one of them, and that one is no use for a reel
SECONDS = (1.5, 12)  # shorter says nothing, longer is no hook any more
LONG = 185  # seconds; a longer talk is no reel as a whole, so each hook gets the part of the talk around it
PART = (20, 45)  # seconds before and after the hook in that part

SCHEMA = {
    "type": "object",
    "properties": {"hooks": {
        "type": "array", "minItems": 1, "maxItems": MAX,
        "items": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": list(KINDS)}, "first": {"type": "integer"}, "last": {"type": "integer"}},
            "required": ["kind", "first", "last"]}}},
    "required": ["hooks"],
}

PROMPT = """This is the automatic transcript of {what}. Each sentence has a number.

{lines}

A short video of this talk will open with its hook: one moment cut out and played first, before anything else, so that
someone who is scrolling stops and wants to hear the rest. Find the {count} best moments for that, the strongest first.

Answer for each with:
- kind, the one that fits best:
{kinds}
- first and last: the numbers of its first and last sentence. One sentence is best, at most three in a row, about 3 to 10
  seconds of speech (under 25 words).

A good hook is clear to someone who has heard nothing before it, and leaves something open: a question, a warning, a
surprising claim, a promise. Sentence 1 opens the talk already, so look for moments later on.
Never a greeting, a prayer formula, an introduction ("today we talk about"), a reply that only makes sense after a question,
a sentence that begins in the middle of a thought, or words that make no sense."""

INNER_END = re.compile(r"(?<=[.!?؟۔।…])[\"'”’)]*\s+")
PAUSE = 0.4  # seconds of silence that end a sentence when Whisper wrote no full stop


def lines(segments: list[dict]) -> list[dict]:
    """The talk's sentences: {"start", "end", "text", "whole"}. Whisper's lines often end in the middle of one, so they
    are cut at the full stops too, with the time shared out by length (exact_times corrects it for the hooks).
    whole: it starts and ends where a sentence does, instead of where a run of words without full stops got too long."""
    pieces = []
    for s in segments:
        texts = [p for p in INNER_END.split(str(s.get("text") or "").strip()) if p]
        total = sum(len(p) for p in texts)
        at = s["start"]
        for p in texts:
            end = at + (s["end"] - s["start"]) * len(p) / total
            pieces.append({"start": round(at, 2), "end": round(end, 2), "text": p})
            at = end
    out: list[dict] = []
    open_, clean = False, True
    for p, after in zip(pieces, [*pieces[1:], None], strict=True):
        if open_:
            out[-1].update(end=p["end"], text=f"{out[-1]['text']} {p['text']}")
        else:
            out.append({**p, "whole": clean})
        words = len(out[-1]["text"].split())
        ends = bool(insight.SENTENCE_END.search(p["text"])) or after is None or (
            words >= 6 and after["start"] - p["end"] >= PAUSE)
        open_ = not ends and words < insight.SENTENCE_WORDS
        if not open_:
            out[-1]["whole"] = out[-1]["whole"] and ends
            clean = ends
    return out


def _candidates(all_lines: list[dict], quotes: list[dict]) -> list[int]:
    """Which sentences the model reads: all of them, or for a long talk the ones in and next to its quotes."""
    if sum(insight.tokens(s["text"]) for s in all_lines) <= insight.PART_TOKENS * 1.5:
        return list(range(len(all_lines)))
    near = {i for q in quotes for i, s in enumerate(all_lines) if s["end"] > q["start"] + 0.2 and s["start"] < q["end"] - 0.2}
    near |= {i + d for i in near for d in (-1, 1) if 0 <= i + d < len(all_lines)}
    out, used = [], 0
    for i in sorted(near):
        used += insight.tokens(all_lines[i]["text"])
        if used > insight.PART_TOKENS * 1.5:
            break
        out.append(i)
    return out


def pick(segments: list[dict], quotes: list[dict], duration: float | None) -> list[dict]:
    """[{"start", "end", "text", "kind", "whole"}], the strongest first."""
    every = lines(segments)
    shown = _candidates(every, quotes)
    if not shown:
        return []
    numbered, before = [], None
    for n, i in enumerate(shown, 1):
        if before is not None and i != before + 1:
            numbered.append("...")
        numbered.append(f"{n}. {every[i]['text']}")
        before = i
    long = (duration or 0) > LONG
    raw, _ = insight._chat(config.TEXT_MODEL, PROMPT.format(
        what="parts of a long talk" if len(shown) < len(every) else "a talk" if long else "a short talk",
        lines="\n".join(numbered), count=MAX, kinds="\n".join(f"    {k}: {v}" for k, v in KINDS.items())),
        SCHEMA, temperature=0.2, num_predict=500, num_ctx=insight.NUM_CTX)
    out, taken = [], set()
    for h in raw.get("hooks") or []:
        try:
            a, b = int(h["first"]) - 1, int(h["last"]) - 1
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= a <= b < len(shown):
            continue
        first, last = shown[a], min(shown[b], shown[a] + 2)
        while last > first and every[last]["end"] - every[first]["start"] > SECONDS[1]:
            last -= 1
        length = every[last]["end"] - every[first]["start"]
        if not SECONDS[0] <= length <= SECONDS[1] * 1.5 or taken & set(range(first, last + 1)):
            continue
        taken |= set(range(first, last + 1))
        out.append({"start": every[first]["start"], "end": every[last]["end"],
                    "text": " ".join(s["text"] for s in every[first:last + 1]),
                    "kind": h.get("kind") if h.get("kind") in KINDS else "surprise",
                    "whole": every[first]["whole"] and every[last]["whole"] and length <= SECONDS[1]})
    if any(h["whole"] for h in out):  # half sentences only when there is nothing better
        out = [h for h in out if h["whole"]]
    return out


# ---------- exact times ----------

RATE = 16000  # samples a second, as Whisper takes it


def _plain(text: str) -> list[str]:
    return [w for w in ("".join(c for c in word if c.isalnum()) for word in text.lower().split()) if w]


def _find(words: list[str], heard: list[tuple[str, float, float]], about: float, last: bool) -> float | None:
    """When the passage's first word starts (or its last word ends): the place near `about` where the words around
    that edge are heard. None when they aren't."""
    edge = words[-4:] if last else words[:4]
    best = None
    for i in range(len(heard) - len(edge) + 1):
        same = sum(a == b[0] for a, b in zip(edge, heard[i:i + len(edge)], strict=True))
        at = heard[i + len(edge) - 1][2] if last else heard[i][1]
        if same >= max(1, len(edge) - 1) and abs(at - about) < 4:
            score = (same, -abs(at - about))
            if best is None or score > best[0]:
                best = (score, at)
    return best[1] if best else None


def _quietest(sound: array, at: float, before: float, after: float) -> float:
    """The quietest 40 ms around a moment, so a cut falls between words. Times in seconds of `sound`."""
    size, step = int(RATE * 0.04), int(RATE * 0.01)
    best, where = None, at
    for start in range(max(0, int((at - before) * RATE)), min(len(sound) - size, int((at + after) * RATE)), step):
        loud = math.sqrt(sum(x * x for x in sound[start:start + size:4]) / (size / 4))
        middle = (start + size / 2) / RATE
        if best is None or loud < best * 0.9 or (loud < best * 1.1 and abs(middle - at) < abs(where - at)):
            best, where = min(loud, best if best is not None else loud), middle
    return where


def _loudness(sound: array, start: float, end: float) -> list[float]:
    """How loud each 20 ms is."""
    size = int(RATE * 0.02)
    return [math.sqrt(sum(x * x for x in sound[i:i + size:4]) / (size / 4))
            for i in range(max(0, int(start * RATE)), min(len(sound) - size, int(end * RATE)), size)]


def _tighten(sound: array, start: float, end: float, short_start: bool = False) -> tuple[float, float]:
    """Leave out silence at both ends (Whisper counts a pause to the word after it): a hook has to start at once.
    A bit of sound with a pause right after it is the end of what was said before, unless the passage does start
    with a short word and a pause (short_start)."""
    loud = _loudness(sound, start, end)
    if not loud:
        return start, end
    speech = sorted(loud)[int(len(loud) * 0.8)] * 0.12
    spoken = [i for i in range(len(loud) - 2) if min(loud[i:i + 3]) > speech]  # 60 ms of it: not a click or a breath
    if not spoken:
        return start, end
    for k in range(1, len(spoken)):
        if short_start or spoken[k - 1] - spoken[0] > 20:  # 0.4 s
            break
        if spoken[k] - spoken[k - 1] > 20:
            spoken = spoken[k:]
            break
    return max(start, start + spoken[0] * 0.02 - 0.1), min(end, start + (spoken[-1] + 3) * 0.02 + 0.2)


def exact_times(path: Path, spans: list[dict], language: str | None, duration: float | None) -> None:
    """Correct start and end of passages close together ({"start", "end", "text"}), listening word by word to the
    stretch they are in. An edge that isn't found back keeps its time, moved to the nearest silence."""
    begin = max(0.0, min(s["start"] for s in spans) - 3)
    end = max(s["end"] for s in spans) + 3
    if duration:
        end = min(end, duration)
    with tempfile.TemporaryDirectory(prefix="hook-") as tmp:
        wav = Path(tmp) / "a.wav"
        res = subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{begin:.3f}", "-t", f"{end - begin:.3f}", "-i", str(path),
             "-vn", "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", "-bitexact", "-map_metadata", "-1", str(wav)],
            capture_output=True, text=True, timeout=300)
        if res.returncode or not wav.exists():
            raise transcribe.TranscribeError(f"Could not read the audio: {res.stderr.strip()[-200:]}")
        said = transcribe._words(transcribe._whisper(wav, config.WHISPER_MODEL, language or "auto", transcribe.WORD_ARGS))
        sound = array("h", wav.read_bytes()[44:])
    heard = [(p[0], w["start"], w["end"]) for w in said if (p := _plain(w["text"]))]
    for s in spans:
        words = _plain(s["text"])
        a = _find(words, heard, s["start"] - begin, False) if words else None
        b = _find(words, heard, s["end"] - begin, True) if words else None
        start = _quietest(sound, s["start"] - begin if a is None else a, 0.2, 0.08)
        stop = _quietest(sound, s["end"] - begin if b is None else b, 0.05, 0.35)
        start, stop = _tighten(sound, start, stop, bool(insight.SENTENCE_END.search(s["text"].split()[0])) if s["text"] else False)
        if stop - start > 0.5:
            s["start"], s["end"] = round(begin + start, 2), round(begin + stop, 2)


def part_around(every: list[dict], hook: dict) -> dict:
    """The stretch of a long talk to play after its hook: whole sentences, from a little before it."""
    inside = [s for s in every if s["end"] > hook["start"] - PART[0] and s["start"] < hook["end"] + PART[1]]
    starts = [i for i, s in enumerate(inside) if s["whole"] and s["start"] <= hook["start"]] or [0]
    ends = [i for i, s in enumerate(inside) if s["whole"] and s["end"] >= hook["end"]] or [len(inside) - 1]
    part = inside[starts[0]:ends[-1] + 1]
    return {"start": part[0]["start"], "end": part[-1]["end"], "text": " ".join(s["text"] for s in part)}


def find(path: Path, segments: list[dict], quotes: list[dict], duration: float | None, language: str | None) -> list[dict]:
    """The talk's hooks, the strongest first: {"start", "end", "text", "kind", "part_start", "part_end"}. The part is only
    there for a long talk. Runs the text model and Whisper (call it holding the model lock)."""
    found = pick(segments, quotes, duration)
    if not found:
        return []
    long = (duration or 0) > LONG
    every = lines(segments) if long else []
    groups = []
    for h in found:
        part = part_around(every, h) if long else None
        groups.append((h, part))
    try:
        if long:
            for h, part in groups:
                exact_times(path, [h, part], language, duration)
        else:
            exact_times(path, found, language, duration)
    except (transcribe.TranscribeError, subprocess.TimeoutExpired, OSError) as e:
        log.warning("hooks of %s keep the transcript's times: %s", path.name, e)
    return [{"start": h["start"], "end": h["end"], "text": h["text"], "kind": h["kind"],
             "part_start": p and min(p["start"], h["start"]), "part_end": p and max(p["end"], h["end"])} for h, p in groups]
