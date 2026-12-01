"""Vision step: send frames to a local Ollama model and get structured JSON back."""

import base64
import json
import os
import re
import time
from pathlib import Path

import httpx

from . import config

# Category -> what belongs in it. The definitions go into the prompt so the model picks consistently.
CATEGORY_GUIDE = {
    "nature": "landscapes, mountains, water, forests, sky, weather, plants",
    "animals": "wildlife, birds, sea creatures, pets",
    "people": "portraits, family, babies, daily life, emotions",
    "sports": "matches, athletes, stadiums, extreme sports",
    "fitness": "workouts, gym, yoga",
    "travel": "trips, landmarks, tourist places, hotels",
    "city": "streets, buildings, architecture, urban life",
    "vehicles": "cars, motorbikes, trains, planes, boats",
    "technology": "gadgets, drones, machines, robots, engineering, science",
    "food": "cooking, dishes, drinks, restaurants",
    "art": "paintings, drawings, crafts, design, fantasy or surreal artwork",
    "music": "singing, instruments, concerts, dance",
    "entertainment": "movies, comedy, celebrities, games, pranks",
    "education": "how-to, explainers, facts, lessons",
    "quotes_and_text": "text cards, quotes, poems, sayings, slides that are mostly text",
    "religion": "prayer, religious places, scripture, religious events",
    "fashion": "clothing, beauty, makeup, style",
    "home": "interiors, decor, gardening, cleaning",
    "business": "work, offices, money, products, marketing",
    "other": "only if nothing above fits",
}
CATEGORIES = list(CATEGORY_GUIDE)
FOOTAGE_TYPES = ["real_footage", "cgi_or_ai_generated", "animation", "slideshow_or_photos", "screen_recording", "mixed"]
ENVIRONMENTS = ["outdoor", "indoor", "mixed", "underwater", "not_applicable"]
TIMES_OF_DAY = [
    "early_morning", "morning", "daytime", "afternoon", "golden_hour", "sunset", "dusk", "night",
    "not_applicable",
]
CAMERA_MOVES = [
    "static", "pan", "tilt", "zoom_in", "zoom_out", "moving_forward", "tracking", "orbit",
    "handheld", "aerial", "multiple_shots", "unknown",
]

_str = {"type": "string"}
_list = {"type": "array", "items": {"type": "string"}}

# Ollama turns this schema into a grammar, so the model can only answer in this shape.
# Field order matters: the model writes the description first, then classifies from it.
SCHEMA = {
    "type": "object",
    "properties": {
        "description": _str,
        "footage_type": {"type": "string", "enum": FOOTAGE_TYPES},
        "category": {"type": "string", "enum": CATEGORIES},
        "subcategory": _str,
        "scene": _str,
        "objects": _list,
        "environment": {"type": "string", "enum": ENVIRONMENTS},
        "time_of_day": {"type": "string", "enum": TIMES_OF_DAY},
        "atmosphere": _list,
        "visual_style": _str,
        "camera_movement": {"type": "string", "enum": CAMERA_MOVES},
        "suggested_tags": _list,
    },
    "required": [
        "description", "footage_type", "category", "subcategory", "scene", "objects", "environment",
        "time_of_day", "atmosphere", "visual_style", "camera_movement", "suggested_tags",
    ],
}

# With speech, the model first summarizes what is said, then describes the video using it.
SCHEMA_SPEECH = {
    "type": "object",
    "properties": {"speech_summary": _str, **SCHEMA["properties"]},
    "required": ["speech_summary", *SCHEMA["required"]],
}

SPEECH_BLOCK = """
The video also has speech. Automatic transcript of {span} ({language}; it may contain recognition errors):
\"\"\"{text}\"\"\"
Use what is said to understand the topic (for example a talk, a prayer, a tutorial, commentary, an interview).
"""

# The 4B model reads Bangla poorly: in tests it turned a talk about Shab-e-Barat into one about a
# wedding ("baraat"), even when told not to translate. So for other languages the model is only told
# that someone speaks, and in which language; the transcript itself is still saved and searchable.
SPEECH_TEXT_LANGS = set(os.environ.get("SPEECH_TEXT_LANGS", "en").split(","))
SPEECH_ONLY_BLOCK = """
Someone speaks in {language} in this video (the words are saved separately; you do not need them).
You may say that someone talks, recites or sings in {language}, but do not guess what is said.
"""
MIN_SPEECH_WORDS = 6  # shorter transcripts ("got you, got you") are too thin to be useful

SPEECH_FIELD = "- speech_summary: one plain English sentence saying what is said (the topic, not word for word).\n"

INTRO_FRAMES = "The {n} images are frames taken in time order from ONE video ({duration}, {orientation})."
INTRO_SHEET = (
    "The image is a grid of {n} frames taken in time order (left to right, top to bottom) "
    "from ONE video ({duration}, {orientation})."
)

PROMPT = """You are tagging short videos for a searchable video library.
{intro}
Look at all frames together and describe the whole video, not a single frame.
{speech}
Fill in the JSON fields:
{speech_field}- description: 1-2 plain sentences saying what the video shows (and what it is about, if speech makes that clear).
- footage_type: real_footage for camera footage; cgi_or_ai_generated for rendered, AI-made or digitally painted scenes; animation for cartoons; slideshow_or_photos for still photos; mixed if it combines types.
- category: the main SUBJECT of the video (a CGI forest is still nature; footage_type records that it is CGI). Pick from:
{categories}
- subcategory: a narrower topic, lowercase snake_case (e.g. waterfall, sunrise, street_food, city_traffic).
- scene: short snake_case label for the setting (e.g. forest_waterfall, mountain_sunrise, night_market).
- objects: 3-10 clearly visible things, lowercase.
- environment: underwater if the camera is below the water surface; outdoor if you see sky, landscape, streets, water or nature; indoor if inside a building; not_applicable only for text cards, abstract graphics or plain backgrounds.
- time_of_day: judge from the light. Use daytime for ordinary daylight when the exact time is unclear; not_applicable only for indoor, abstract or artificial-light scenes.
- atmosphere: 2-4 mood words (e.g. peaceful, calm, energetic, dramatic, cozy).
- visual_style: short lowercase phrase (e.g. cinematic, drone footage, handheld vlog, close-up macro, timelapse, 3d render).
- camera_movement: compare the framing across frames. multiple_shots if the frames come from different cuts; static if the framing stays the same; unknown if you cannot tell.
- suggested_tags: 8-15 search tags, lowercase, single words or snake_case, no # symbol, most relevant first.

Rules: describe the video itself; never mention frames, grids, images, transcripts or the layout. Only describe and tag what is visible or clearly said. On-screen text in Bangla, Arabic or another non-Latin script: say which language it is in, do not guess what it says. No guessed countries, cities, brands, genres or people's identities unless they are clearly shown (for example written on screen)."""


class AnalysisError(RuntimeError):
    pass


class EngineUnavailable(AnalysisError):
    """Ollama is down or the model is missing: not the video's fault, so the queue pauses instead."""


def _slug(value) -> str:
    s = str(value or "").strip().lower().lstrip("#")
    s = re.sub(r"[\s\-/]+", "_", s)
    s = re.sub(r"[^a-z0-9_]", "", s)
    return re.sub(r"_+", "_", s).strip("_")


def _unique(items, limit: int, slug: bool = False) -> list[str]:
    out: list[str] = []
    for item in items if isinstance(items, list) else []:
        value = _slug(item) if slug else " ".join(str(item).lower().split())
        if value and value not in out:
            out.append(value)
    return out[:limit]


def _pick(value, allowed: list[str], default: str) -> str:
    value = _slug(value)
    return value if value in allowed else default


def normalize(raw: dict) -> dict:
    """Clean the model output so every row in the database has the same shape."""
    out = _normalize(raw)
    summary = " ".join(str(raw.get("speech_summary") or "").split())
    if summary:
        out["speech_summary"] = summary
    return out


def _normalize(raw: dict) -> dict:
    return {
        "category": _pick(raw.get("category"), CATEGORIES, "other"),
        "subcategory": _slug(raw.get("subcategory")) or "general",
        "scene": _slug(raw.get("scene")) or "unknown",
        "footage_type": _pick(raw.get("footage_type"), FOOTAGE_TYPES, "real_footage"),
        "description": " ".join(str(raw.get("description") or "").split()),
        "objects": _unique(raw.get("objects"), 12),
        "environment": _pick(raw.get("environment"), ENVIRONMENTS, "not_applicable"),
        "time_of_day": _pick(raw.get("time_of_day"), TIMES_OF_DAY, "not_applicable"),
        "atmosphere": _unique(raw.get("atmosphere"), 6),
        "visual_style": " ".join(str(raw.get("visual_style") or "").lower().replace("_", " ").split()),
        "camera_movement": _pick(raw.get("camera_movement"), CAMERA_MOVES, "unknown"),
        "suggested_tags": _unique(raw.get("suggested_tags"), 20, slug=True),
    }


def _describe_duration(seconds: float | None) -> str:
    if not seconds:
        return "unknown length"
    return f"{seconds:.0f} seconds long"


def _orientation(width: int | None, height: int | None) -> str:
    if not width or not height:
        return "unknown orientation"
    if height > width:
        return "vertical"
    return "horizontal" if width > height else "square"


def build_prompt(n_frames: int, duration: float | None, width: int | None, height: int | None, sheet: bool,
                 speech: dict | None = None) -> str:
    intro = (INTRO_SHEET if sheet else INTRO_FRAMES).format(
        n=n_frames, duration=_describe_duration(duration), orientation=_orientation(width, height)
    )
    categories = "\n".join(f"  {name}: {what}" for name, what in CATEGORY_GUIDE.items())
    speech_block, speech_field = "", ""
    if speech and speech.get("text"):
        language = speech.get("language_name") or "another language"
        if speech.get("language") in SPEECH_TEXT_LANGS:
            text = speech["text"]
            if len(text) > 1500:  # long talks: the opening is enough to know the topic
                text = text[:1500].rsplit(" ", 1)[0] + " …"
            span = f"the first {speech['max_seconds']} seconds" if speech.get("max_seconds") else "the whole video"
            speech_block = SPEECH_BLOCK.format(span=span, language=language, text=text.replace('"""', "'"))
            speech_field = SPEECH_FIELD
        else:
            speech_block = SPEECH_ONLY_BLOCK.format(language=language)
    return PROMPT.format(intro=intro, categories=categories, speech=speech_block, speech_field=speech_field)


def run_model(
    frames: list[Path],
    duration: float | None,
    width: int | None,
    height: int | None,
    model: str | None = None,
    sheet_of: int | None = None,
    speech: dict | None = None,
) -> tuple[dict, dict]:
    """Ask the vision model about the frames. Returns (clean result, timing metrics).

    sheet_of: when `frames` is a single contact-sheet image, the number of frames tiled in it.
    speech: the transcribe() result, when the video has speech.
    """
    model = model or config.VISION_MODEL
    has_speech = bool(speech and len((speech.get("text") or "").split()) >= MIN_SPEECH_WORDS)
    prompt = build_prompt(sheet_of or len(frames), duration, width, height, sheet=bool(sheet_of),
                          speech=speech if has_speech else None)
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": prompt,
            "images": [base64.b64encode(p.read_bytes()).decode() for p in frames],
        }],
        # Only ask for a summary of what is said when the model was given the words.
        "format": SCHEMA_SPEECH if has_speech and speech.get("language") in SPEECH_TEXT_LANGS else SCHEMA,
        "stream": False,
        "keep_alive": "15m",
        # Each image is ~1,000 tokens whatever its size; size the context so images are never cut off.
        # num_predict caps the answer so a model stuck in a loop can't run for minutes.
        "options": {"temperature": 0.2, "num_ctx": max(8192, len(frames) * 1400 + 2048), "num_predict": 1024},
    }

    # Occasionally the model stops partway through the JSON. A second try with another seed fixes it.
    totals = {"load": 0, "read_tokens": 0, "read": 0, "write_tokens": 0, "write": 0, "total": 0}
    error = ""
    for attempt in (1, 2):
        if attempt == 2:
            payload["options"] = {**payload["options"], "seed": 42, "temperature": 0.4}
        data = _post(payload, model)
        for key, field in (("load", "load_duration"), ("read_tokens", "prompt_eval_count"),
                           ("read", "prompt_eval_duration"), ("write_tokens", "eval_count"),
                           ("write", "eval_duration"), ("total", "total_duration")):
            totals[key] += data.get(field, 0)
        content = (data.get("message") or {}).get("content", "")
        try:
            raw = json.loads(content)
        except json.JSONDecodeError:
            error = f"The model did not return valid JSON (stopped: {data.get('done_reason')}): {content[:150]}"
            continue
        if isinstance(raw, dict):
            break
        error = "The model returned JSON in an unexpected shape"
    else:
        raise AnalysisError(error)

    ns = 1e9
    metrics = {
        "model": model,
        "attempts": attempt,
        "load_s": round(totals["load"] / ns, 2),
        "read_tokens": totals["read_tokens"],
        "read_s": round(totals["read"] / ns, 2),
        "write_tokens": totals["write_tokens"],
        "write_s": round(totals["write"] / ns, 2),
        "model_s": round((totals["total"] - totals["load"]) / ns, 2),
    }
    return normalize(raw), metrics


def _post(payload: dict, model: str) -> dict:
    try:
        with httpx.Client(timeout=config.OLLAMA_TIMEOUT) as client:
            res = client.post(f"{config.OLLAMA_URL}/api/chat", json=payload)
    except httpx.ConnectError as e:
        raise EngineUnavailable("Ollama is not running. Start it with: brew services start ollama") from e
    except httpx.TimeoutException as e:
        raise AnalysisError(f"The model took longer than {config.OLLAMA_TIMEOUT:.0f}s") from e
    if res.status_code == 404:
        raise EngineUnavailable(f"Model '{model}' is not installed. Run: ollama pull {model}")
    if res.status_code != 200:
        raise AnalysisError(f"Ollama error {res.status_code}: {res.text[:300]}")
    return res.json()


def analyze(frames: list[Path], duration: float | None, width: int | None, height: int | None) -> dict:
    return run_model(frames, duration, width, height)[0]


_engine_cache: dict = {"at": 0.0, "value": None}


def engine_status() -> dict:
    """Is Ollama reachable and is the vision model pulled? Cached for 5 seconds."""
    if _engine_cache["value"] and time.time() - _engine_cache["at"] < 5:
        return _engine_cache["value"]
    status = {"model": config.VISION_MODEL, "ollama": False, "model_ready": False, "error": None}
    try:
        res = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=3)
        res.raise_for_status()
        names = {m.get("name") for m in res.json().get("models", [])}
        status["ollama"] = True
        status["model_ready"] = config.VISION_MODEL in names or f"{config.VISION_MODEL}:latest" in names
        if not status["model_ready"]:
            status["error"] = f"Model not installed. Run: ollama pull {config.VISION_MODEL}"
    except httpx.HTTPError:
        status["error"] = "Ollama is not running. Start it with: brew services start ollama"
    _engine_cache.update(at=time.time(), value=status)
    return status
