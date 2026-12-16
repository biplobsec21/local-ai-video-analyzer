"""Speech to text with whisper.cpp (`whisper-cli`), the same engine as AI Caption Studio.

Only the first WHISPER_MAX_SECONDS (60 s) are transcribed: enough to know what a video is about.

1. No audio track -> skipped (~0.1 s).
2. A fast turbo pass with Silero voice activity detection (VAD): music-only and silent clips end
   here (~1 s) with no made-up words.
3. If there is speech, the language is detected with large-v3. Turbo's detection is unreliable for
   Bangla (it called Bangla "English" and "Urdu" in tests); large-v3 got every test clip right.
4. Transcribe in that language: Bangla always with large-v3 on the first WHISPER_SLOW_MAX_SECONDS,
   cut into 10 s pieces (turbo's Bangla is weaker and sometimes loops; large-v3 is accurate but
   ~2-3x real time), every other language with turbo.
"""

import json
import math
import re
import subprocess
import tempfile
import time
from pathlib import Path
from shutil import which

from . import config


class TranscribeError(RuntimeError):
    pass


# Lines Whisper is known to make up from music or silence.
HALLUCINATION = re.compile(
    r"^\W*(thank you( so much)?( for watching)?|thanks for watching|please subscribe|subscribe( to (my|the) channel)?"
    r"|you|bye|music|applause|silence|\[[^\]]*\]|\([^)]*\)|[♪♫\s]+"
    r"|.*amara\.org.*|.*subtitles by.*|ترجمة.*|اشتركوا في القناة.*)\W*$",
    re.IGNORECASE,
)
# A 1-4 character unit repeated 8+ times in a row: Whisper stuck in a loop.
LOOP = re.compile(r"(.{1,4}?)\1{7,}", re.DOTALL)
DETECTED = re.compile(r"auto-detected language: ([a-z]{2,3}) \(p = ([0-9.]+)\)")

LANGUAGE_NAMES = {
    "en": "English", "bn": "Bangla", "ar": "Arabic", "hi": "Hindi", "ur": "Urdu", "es": "Spanish",
    "fr": "French", "de": "German", "pt": "Portuguese", "ru": "Russian", "tr": "Turkish", "id": "Indonesian",
    "ms": "Malay", "fa": "Persian", "it": "Italian", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
}


def available() -> tuple[bool, str | None]:
    """Can we transcribe? Returns (ok, reason if not)."""
    if not config.TRANSCRIBE:
        return False, "Transcription is turned off (TRANSCRIBE=0)"
    if not Path(config.WHISPER_CLI).exists() and not which(config.WHISPER_CLI):
        return False, "whisper.cpp is not installed. Run: brew install whisper-cpp"
    if not _model_file(config.WHISPER_MODEL).exists():
        return False, f"Whisper model not found: {_model_file(config.WHISPER_MODEL)}"
    return True, None


def _model_file(name: str) -> Path:
    return config.WHISPER_MODEL_DIR / f"ggml-{name}.bin"


def has_audio(path: Path) -> bool:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=60,
    )
    return bool(res.stdout.strip())


def _wav_seconds(wav: Path) -> float:
    """Length of a 16 kHz mono 16-bit wav (32,000 bytes per second)."""
    return max(0.0, (wav.stat().st_size - 44) / 32000)


def _timeout(wav: Path) -> int:
    """Whisper time limit that grows with the audio: large-v3 on Bangla runs at ~2-3x real time."""
    return int(max(900, _wav_seconds(wav) * 8))


def _extract_wav(path: Path, wav: Path, seconds: int | None) -> None:
    """16 kHz mono audio for Whisper. seconds=None/0: the whole video."""
    limit = ["-t", str(seconds)] if seconds else []
    res = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(path), "-vn", *limit,
         "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
        capture_output=True, text=True, timeout=600,
    )
    if res.returncode != 0 or not wav.exists():
        raise TranscribeError(f"Could not read the audio: {res.stderr.strip()[-200:]}")


def _whisper(wav: Path, model: str, language: str, extra: tuple[str, ...] = ()) -> dict:
    base = wav.with_name(f"{wav.stem}-{model}-{language}{'-words' if extra else ''}")
    # -mc 0: no carried-over context, which stops repeated / looping lines (from AI Caption Studio)
    args = [config.WHISPER_CLI, "-m", str(_model_file(model)), "-f", str(wav), "-l", language,
            "-mc", "0", "-oj", "-of", str(base), "-np", *extra]
    if config.WHISPER_VAD_MODEL.exists():
        args += ["--vad", "-vm", str(config.WHISPER_VAD_MODEL)]
    try:
        # The console output can split Bangla characters mid-byte; the JSON file is what we read.
        res = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=_timeout(wav))
    except subprocess.TimeoutExpired as e:
        raise TranscribeError(f"Whisper took longer than {_timeout(wav) // 60} minutes") from e
    out = base.with_suffix(".json")
    if res.returncode != 0 or not out.exists():
        raise TranscribeError(f"Whisper failed: {(res.stderr or res.stdout).strip()[-300:]}")
    # Whisper may cut a multi-byte character between two segments. Keep the raw bytes
    # (surrogateescape) so the halves can be joined again in _join().
    return json.loads(out.read_text(encoding="utf-8", errors="surrogateescape"))


PIECE_SECONDS = 10


def _whisper_pieces(wav: Path, model: str, language: str, extra: tuple[str, ...] = ()) -> dict:
    """Transcribe in 10-second pieces, all in one whisper run (the model loads once).

    Whisper writes at most ~224 tokens per 30-second window, and Bangla script needs many tokens per
    word: a fast Bangla speaker filled that after ~8 s, so the rest of the window was lost. Short pieces
    each get their own budget. No VAD here: we already know there is speech, and VAD merged the speech
    back into one long chunk.
    """
    folder = wav.parent / f"pieces-{model}"
    folder.mkdir(exist_ok=True)
    res = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(wav), "-f", "segment",
         "-segment_time", str(PIECE_SECONDS), "-c", "copy", str(folder / "part_%03d.wav")],
        capture_output=True, text=True, timeout=120,
    )
    parts = sorted(folder.glob("part_*.wav"))
    if res.returncode != 0 or not parts:
        raise TranscribeError(f"Could not cut the audio: {res.stderr.strip()[-200:]}")
    args = [config.WHISPER_CLI, "-m", str(_model_file(model)), "-l", language, "-mc", "0", "-oj", "-np", *extra]
    for p in parts:
        args += ["-f", str(p)]
    try:
        run = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=_timeout(wav))
    except subprocess.TimeoutExpired as e:
        raise TranscribeError(f"Whisper took longer than {_timeout(wav) // 60} minutes") from e
    transcription = []
    for i, p in enumerate(parts):
        out = Path(f"{p}.json")
        if not out.exists():
            raise TranscribeError(f"Whisper failed: {(run.stderr or run.stdout).strip()[-300:]}")
        data = json.loads(out.read_text(encoding="utf-8", errors="surrogateescape"))
        shift = i * PIECE_SECONDS * 1000
        for seg in data.get("transcription") or []:
            offsets = seg.get("offsets") or {}
            seg["offsets"] = {"from": (offsets.get("from") or 0) + shift, "to": (offsets.get("to") or 0) + shift}
            transcription.append(seg)
    return {"result": {"language": language}, "transcription": transcription}


def _detect_language(wav: Path) -> tuple[str | None, float]:
    """Language of the speech, using large-v3 when available (turbo misreads Bangla)."""
    model = "large-v3" if _model_file("large-v3").exists() else config.WHISPER_MODEL
    try:
        res = subprocess.run(
            [config.WHISPER_CLI, "-m", str(_model_file(model)), "-f", str(wav), "-l", "auto", "-dl"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
        )
    except subprocess.TimeoutExpired:
        return None, 0.0
    m = DETECTED.search(res.stderr + res.stdout)
    return (m.group(1), float(m.group(2))) if m else (None, 0.0)


def languages_heard(path: Path, duration: float | None) -> dict[str, float]:
    """The languages a talk sounds like, with how sure Whisper is (0-1, averaged over two or three places).
    An English lecture may open in Arabic, and an accent can pass for another language for a while."""
    heard: dict[str, float] = {}
    places = 0
    with tempfile.TemporaryDirectory(prefix="footage-language-") as tmp:
        for n, at in enumerate((0.2, 0.55, 0.75) if duration else (0,)):
            wav = Path(tmp) / f"{n}.wav"
            res = subprocess.run(
                ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{(duration or 0) * at:.1f}", "-t", "30",
                 "-i", str(path), "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
                capture_output=True, text=True, timeout=120)
            if res.returncode or not wav.exists():
                continue
            language, p = _detect_language(wav)
            if language:
                places += 1
                heard[language] = heard.get(language, 0) + p
                if heard[language] >= 1.7:  # two places agree, both clearly
                    break
    return {k: v / places for k, v in heard.items()}


def sample(path: Path, at: float, language: str, seconds: int = 30) -> tuple[str, float, int]:
    """A short stretch transcribed in one language: (text, how sure Whisper is of its words 0-1, number of tokens)."""
    with tempfile.TemporaryDirectory(prefix="footage-sample-") as tmp:
        wav = Path(tmp) / "a.wav"
        res = subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{at:.1f}", "-t", str(seconds),
             "-i", str(path), "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
            capture_output=True, text=True, timeout=120)
        if res.returncode or not wav.exists():
            return "", 0.0, 0
        try:
            data = _whisper(wav, config.WHISPER_MODEL, language, ("-ojf",))
        except TranscribeError:
            return "", 0.0, 0
    pieces = data.get("transcription") or []
    sure = [t["p"] for s in pieces for t in s.get("tokens") or [] if not t["text"].startswith("[_")]
    logs = [math.log(max(p, 1e-4)) for p in sure]
    return _join([s.get("text") or "" for s in pieces]), math.exp(sum(logs) / len(logs)) if logs else 0.0, len(logs)


def _is_raw_byte(ch: str) -> bool:
    return "\udc80" <= ch <= "\udcff"


def _clean(raw: str) -> str:
    return " ".join(raw.encode("utf-8", "surrogateescape").decode("utf-8", "replace").split())


def _join(raws: list[str]) -> str:
    """Join segment texts, gluing a character that Whisper split across two segments back together."""
    out = ""
    for raw in raws:
        raw = raw.strip()
        if not raw:
            continue
        if out and (_is_raw_byte(out[-1]) or _is_raw_byte(raw[0])):
            out += raw
        else:
            out += (" " if out else "") + raw
    return _clean(out)


def _segments(data: dict) -> list[dict]:
    """Timed segments with made-up lines and loops removed (segment text for display)."""
    raws = [(seg, str(seg.get("text", ""))) for seg in data.get("transcription") or []]
    out = []
    seen: dict[str, int] = {}
    for i, (seg, raw) in enumerate(raws):
        # A character split across two segments: its continuation bytes start the next segment.
        # For display, drop leading continuation bytes here and borrow them from the next segment.
        body = raw.strip()
        while body and "\udc80" <= body[0] <= "\udcbf":
            body = body[1:]
        nxt = raws[i + 1][1].strip() if i + 1 < len(raws) else ""
        tail = ""
        while nxt and "\udc80" <= nxt[0] <= "\udcbf":
            tail += nxt[0]
            nxt = nxt[1:]
        text = _clean(body + tail)
        # Drop made-up lines and looping segments one by one, so one glitch doesn't cost a long talk.
        if not text or HALLUCINATION.match(text) or looks_broken(text):
            continue
        seen[text] = seen.get(text, 0) + 1
        if seen[text] > 2 or (out and out[-1]["text"] == text):
            continue
        offsets = seg.get("offsets") or {}
        out.append({"start": round((offsets.get("from") or 0) / 1000, 2),
                    "end": round((offsets.get("to") or 0) / 1000, 2), "text": text, "_raw": raw})
    return out


def _text(segments: list[dict]) -> str:
    return _join([s["_raw"] for s in segments])


# One word per cue, split on words (the word-level SRT of AI Caption Studio).
WORD_ARGS = ("-ml", "1", "-sow")
BRACKETED = re.compile(r"[\[(].*[\])]|[♪♫\s]+")


def _words(data: dict) -> list[dict]:
    """Timed words from a word-level whisper run: pieces whisper cut inside a word are joined again,
    and [Music]-style cues and broken characters are dropped (to_words in srt_to_animated_ass.py)."""
    merged: list[list] = []
    for seg in data.get("transcription") or []:
        raw = str(seg.get("text", ""))
        body = raw.strip()
        if not body:
            continue
        offsets = seg.get("offsets") or {}
        start, end = (offsets.get("from") or 0) / 1000, (offsets.get("to") or 0) / 1000
        # A piece without a leading space right after a word is the rest of that word; continuation
        # bytes of a character that whisper split always belong to the word before.
        if merged and ((not raw.startswith(" ") and start - merged[-1][1] < 0.05) or _is_raw_byte(body[0])):
            merged[-1][1] = max(merged[-1][1], end)
            merged[-1][2] += body
        else:
            merged.append([start, end, body])
    words = []
    for start, end, raw in merged:
        text = _clean(raw).replace("�", "").strip()
        if not text or end - start <= 0 or BRACKETED.fullmatch(text):
            continue
        words.append({"start": round(start, 2), "end": round(end, 2), "text": text})
    return words


def looks_broken(text: str) -> bool:
    return bool(LOOP.search(text)) or text.count("�") > max(3, len(text) // 40)


def transcribe(path: Path, max_seconds: int | None = None, words: bool = False, language: str | None = None) -> dict:
    """Transcribe a video's speech: the whole video unless WHISPER_MAX_SECONDS limits it.

    max_seconds: None = the configured limits (WHISPER_MAX_SECONDS, WHISPER_SLOW_MAX_SECONDS);
    a number = that limit for every language, 0 = the whole file (Reel Generator).
    words: also time every word (a second, word-level whisper run), returned as "words".
    language: the language spoken, when it is known (e.g. "en"); None = detect it.

    Returns {"status": "speech" | "no_speech" | "no_audio", "language", "language_name",
             "text", "segments", "model", "seconds", "max_seconds"}; max_seconds None = whole video.
    """
    started = time.perf_counter()
    limit = config.WHISPER_MAX_SECONDS if max_seconds is None else max_seconds
    slow_limit = config.WHISPER_SLOW_MAX_SECONDS if max_seconds is None else max_seconds
    max_seconds = limit or None
    result = {"status": "no_audio", "language": None, "language_name": None, "text": "",
              "segments": [], "model": None, "seconds": 0.0, "max_seconds": max_seconds}
    if not has_audio(path):
        result["seconds"] = round(time.perf_counter() - started, 2)
        return result

    with tempfile.TemporaryDirectory(prefix="footage-audio-") as tmp:
        wav = Path(tmp) / "audio.wav"
        _extract_wav(path, wav, limit)
        model = config.WHISPER_MODEL
        # Fast first pass: with VAD, music and silence give no segments and we stop here.
        data = _whisper(wav, model, language or "auto")
        guessed = language or ((data.get("result") or {}).get("language") or "").lower() or None
        segments = _segments(data)
        if segments:
            if not language:
                detected, p = _detect_language(wav)
                # Trust large-v3 when it is confident; on a couple of words it can be wrong too
                # (it called "got you, got you" Portuguese), so then keep turbo's guess.
                language = detected if detected and (p >= 0.5 or not guessed) else guessed
            better = config.WHISPER_MODEL_BY_LANG.get(language or "")
            if better and _model_file(better).exists():
                # Bangla: always the full large-v3 model (more accurate).
                source = wav
                if slow_limit:
                    source = Path(tmp) / "short.wav"
                    _extract_wav(wav, source, slow_limit)
                    max_seconds = slow_limit
                model = better
                segments = _segments(_whisper_pieces(source, model, language))
                if words and segments:
                    result["words"] = _words(_whisper_pieces(source, model, language, WORD_ARGS))
            else:
                if language != guessed:
                    segments = _segments(_whisper(wav, model, language or "auto"))
                if words and segments:
                    result["words"] = _words(_whisper(wav, model, language or "auto", WORD_ARGS))

    # Characters Whisper cut and lost cannot be recovered; drop the leftover marks.
    text = " ".join(_text(segments).replace("�", "").split())
    for s in segments:
        s["text"] = " ".join(s["text"].replace("�", "").split())
    # Fewer than 2 words is not usable speech. (Looping segments were already dropped one by one.)
    if len(text.split()) < 2:
        segments, text = [], ""
    for s in segments:
        s.pop("_raw", None)
    result.update(
        status="speech" if text else "no_speech",
        language=language if text else None,
        language_name=LANGUAGE_NAMES.get(language or "", (language or "").upper() or None) if text else None,
        text=text[:100000], segments=segments, model=f"whisper {model}", max_seconds=max_seconds,
        seconds=round(time.perf_counter() - started, 2),
    )
    return result
