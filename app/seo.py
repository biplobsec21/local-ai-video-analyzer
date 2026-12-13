"""Caption step: turn a video's analysis into ready-to-post text for each platform.

Text only: the model reads the saved analysis (no images), so this is quick.
"""

import json
import re

import httpx

from . import config
from .analyzer import AnalysisError, EngineUnavailable

PLATFORMS = ("youtube", "instagram", "tiktok", "facebook")

_str = {"type": "string"}
_tags = {"type": "array", "items": {"type": "string"}}

SCHEMA = {
    "type": "object",
    "properties": {
        "title": _str,
        "file_name": _str,
        "youtube": {
            "type": "object",
            "properties": {"title": _str, "description": _str, "hashtags": _tags},
            "required": ["title", "description", "hashtags"],
        },
        "instagram": {
            "type": "object",
            "properties": {"caption": _str, "hashtags": _tags},
            "required": ["caption", "hashtags"],
        },
        "tiktok": {
            "type": "object",
            "properties": {"caption": _str, "hashtags": _tags},
            "required": ["caption", "hashtags"],
        },
        "facebook": {
            "type": "object",
            "properties": {"caption": _str, "hashtags": _tags},
            "required": ["caption", "hashtags"],
        },
    },
    "required": ["title", "file_name", "youtube", "instagram", "tiktok", "facebook"],
}

PROMPT = """You write social media text for short vertical videos.
Here is what a vision model saw in one video (JSON):

{analysis}

Write ready-to-post text. Rules for every field:
- Describe only what the analysis says is in the video. Do not invent places, people, brands, events or facts.
- If there is a speech_summary, the captions should reflect what is said as well as what is seen.
- Natural, friendly English. No clickbait, no ALL CAPS, at most 1-2 emojis per caption.
- Hashtags: lowercase, no # symbol, no spaces, real words people search for, most relevant first.

Fields:
- title: a clear title, 4-9 words, under 70 characters, no hashtags, no emojis.
- file_name: 3-6 lowercase words joined with hyphens describing the video (e.g. forest-waterfall-wildflowers).
- youtube.title: Shorts title under 90 characters; may end with one hashtag.
- youtube.description: 1-2 sentences.
- youtube.hashtags: exactly 3.
- instagram.caption: 1-3 short lines that invite people to watch or save; no hashtags inside the caption.
- instagram.hashtags: 12-18, mixing broad and specific.
- tiktok.caption: one short line under 100 characters; no hashtags inside.
- tiktok.hashtags: 3-5.
- facebook.caption: 1-2 sentences; no hashtags inside.
- facebook.hashtags: 2-4."""

LIMITS = {"youtube": 3, "instagram": 20, "tiktok": 5, "facebook": 4}


def _tag(value) -> str:
    s = str(value or "").strip().lower().lstrip("#")
    # People search #bluesky, not #blue_sky: drop spaces, hyphens and underscores.
    s = re.sub(r"[\s\-_]+", "", s)
    return re.sub(r"[^\w]", "", s)


def _tags(items, limit: int) -> list[str]:
    out: list[str] = []
    for item in items if isinstance(items, list) else []:
        tag = _tag(item)
        if tag and tag not in out:
            out.append(tag)
    return out[:limit]


def _text(value, limit: int) -> str:
    s = " ".join(str(value or "").replace("\r", "").split(" ")).strip()
    s = re.sub(r"[ \t]+", " ", s)
    # Remove hashtags the model put inside captions; they are listed separately.
    s = re.sub(r"(?:^|\s)#\w+", "", s).strip()
    return s[:limit].rstrip()


def _slug(value) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return "-".join(s.split("-")[:8])


def normalize(raw: dict, fallback_name: str) -> dict:
    def part(name: str) -> dict:
        p = raw.get(name) if isinstance(raw.get(name), dict) else {}
        return p

    yt, ig, tt, fb = part("youtube"), part("instagram"), part("tiktok"), part("facebook")
    return {
        "title": _text(raw.get("title"), 90),
        "file_name": _slug(raw.get("file_name")) or _slug(fallback_name) or "video",
        "youtube": {
            "title": _text(yt.get("title"), 100),
            "description": _text(yt.get("description"), 500),
            "hashtags": _tags(yt.get("hashtags"), LIMITS["youtube"]),
        },
        "instagram": {"caption": _text(ig.get("caption"), 600), "hashtags": _tags(ig.get("hashtags"), LIMITS["instagram"])},
        "tiktok": {"caption": _text(tt.get("caption"), 150), "hashtags": _tags(tt.get("hashtags"), LIMITS["tiktok"])},
        "facebook": {"caption": _text(fb.get("caption"), 400), "hashtags": _tags(fb.get("hashtags"), LIMITS["facebook"])},
    }


def write(analysis: dict, model: str | None = None, speech: dict | None = None) -> tuple[dict, dict]:
    """Ask the model for captions. Returns (clean captions, timing metrics).

    speech: the video's transcribe() result. When it has real speech, the title is written from
    what is said, in the language that is spoken (Bangla speech -> Bangla title).
    """
    model = model or config.TEXT_MODEL
    brief = {k: analysis.get(k) for k in (
        "category", "subcategory", "scene", "footage_type", "description", "speech_summary", "objects",
        "environment", "time_of_day", "atmosphere", "visual_style", "suggested_tags",
    ) if analysis.get(k)}
    raw, metrics = _chat(model, PROMPT.format(analysis=json.dumps(brief, ensure_ascii=False, indent=1)),
                         SCHEMA, temperature=0.6, num_predict=1200)
    captions = normalize(raw, analysis.get("scene") or analysis.get("subcategory") or "")
    captions["title_source"] = "video"

    spoken_title = title_from_speech(speech, model) if speech else None
    if spoken_title:
        captions["title"] = spoken_title
        captions["youtube"]["title"] = spoken_title  # the title people see on YouTube is this one too
        captions["title_source"] = "speech"
        captions["title_language"] = speech.get("language")
    return captions, metrics


def _chat(model: str, prompt: str, schema: dict, temperature: float, num_predict: int,
          num_ctx: int = 4096) -> tuple[dict, dict]:
    """One JSON-constrained request to Ollama, with one retry if the JSON comes back broken. `num_ctx` must hold the
    prompt and the answer: Ollama cuts the start of a prompt that doesn't fit, without saying so."""
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "format": schema,
        "stream": False,
        "keep_alive": "15m",
        "options": {"temperature": temperature, "num_ctx": num_ctx, "num_predict": num_predict},
    }
    error = ""
    for attempt in (1, 2):
        if attempt == 2:
            payload["options"] = {**payload["options"], "seed": 7}
        try:
            with httpx.Client(timeout=config.OLLAMA_TIMEOUT) as client:
                res = client.post(f"{config.OLLAMA_URL}/api/chat", json=payload)
        except httpx.ConnectError as e:
            raise EngineUnavailable("Ollama is not running. Start it with: brew services start ollama") from e
        except httpx.TimeoutException as e:
            raise AnalysisError(f"Writing captions took longer than {config.OLLAMA_TIMEOUT:.0f}s") from e
        if res.status_code == 404:
            raise EngineUnavailable(f"Model '{model}' is not installed. Run: ollama pull {model}")
        if res.status_code != 200:
            raise AnalysisError(f"Ollama error {res.status_code}: {res.text[:300]}")
        data = res.json()
        content = (data.get("message") or {}).get("content", "")
        try:
            raw = json.loads(content)
        except json.JSONDecodeError:
            error = f"The model did not return valid JSON: {content[:150]}"
            continue
        if isinstance(raw, dict):
            metrics = {
                "model": model,
                "write_tokens": data.get("eval_count", 0),
                "model_s": round((data.get("total_duration", 0) - data.get("load_duration", 0)) / 1e9, 2),
            }
            return raw, metrics
        error = "The model returned JSON in an unexpected shape"
    raise AnalysisError(error)


# ---------- title from what is said, in the spoken language ----------

MIN_SPEECH_WORDS = 6  # fewer words ("got you, got you") are not enough to base a title on

# Characters of each script, to check a title really is in the transcript's language.
SCRIPTS = {
    "bn": r"[ঀ-৿]", "ar": r"[؀-ۿ]", "ur": r"[؀-ۿ]", "fa": r"[؀-ۿ]",
    "hi": r"[ऀ-ॿ]", "ru": r"[Ѐ-ӿ]", "zh": r"[一-鿿]",
    "ja": r"[぀-ヿ一-鿿]", "ko": r"[가-힯]",
}
SCRIPT_NAMES = {"bn": "Bangla", "ar": "Arabic", "ur": "Urdu", "fa": "Persian", "hi": "Devanagari"}

TITLE_PROMPT = """Here is what is said in a short video ({language}; an automatic transcript of {span}, it may contain recognition errors):
\"\"\"{text}\"\"\"

Write one title for this video based on what is said: its main point or most important line.
- Write the title in {language}{script}, the same language as the transcript. Do not translate it.
- 3-10 words, under 80 characters, no hashtags, no quotation marks, at most one emoji.
- Use only what is said. Do not invent facts, names or places.{extract}"""

# Languages the model understands well enough to write its own title; for others the title must be
# a key phrase taken from the transcript (in tests the 4B model invented a Bangla sentence otherwise).
UNDERSTOOD_LANGS = {"en"}
EXTRACT_RULE = (
    "\n- Build the title from a key phrase in the transcript: use words that appear in it, "
    "and do not add words that are not there."
)


def _words(s: str) -> list[str]:
    return [w for w in re.findall(r"\w+", s.lower()) if len(w) > 1]


def _taken_from(title: str, text: str) -> bool:
    """Most of the title's words appear in the transcript (guards against invented titles)."""
    words = _words(title)
    if not words:
        return False
    source = set(_words(text))
    return sum(1 for w in words if w in source) / len(words) >= 0.7

TITLE_SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}


def _in_language(title: str, language: str) -> bool:
    letters = [c for c in title if c.isalpha()]
    if not letters:
        return False
    pattern = SCRIPTS.get(language)
    if pattern:
        return sum(1 for c in letters if re.match(pattern, c)) / len(letters) >= 0.6
    # Latin-script languages (English, Spanish…): mostly Latin letters
    return sum(1 for c in letters if c.isascii() or "À" <= c <= "ɏ") / len(letters) >= 0.8


def title_from_speech(speech: dict, model: str | None = None) -> str | None:
    """A title written from the transcript, in the spoken language. None if there is too little
    speech or the model answered in the wrong language/script (then the normal title is kept)."""
    text = (speech or {}).get("text") or ""
    language = (speech or {}).get("language") or ""
    if len(text.split()) < MIN_SPEECH_WORDS or not language:
        return None
    if len(text) > 1500:  # long talks: the opening carries the topic
        text = text[:1500].rsplit(" ", 1)[0] + " …"
    name = speech.get("language_name") or language
    script = f" (in {SCRIPT_NAMES[language]} script)" if language in SCRIPT_NAMES else ""
    extractive = language not in UNDERSTOOD_LANGS
    span = f"the first {speech['max_seconds']} seconds" if speech.get("max_seconds") else "the whole video"
    prompt = TITLE_PROMPT.format(language=name, span=span,
                                 text=text.replace('"""', "'"), script=script,
                                 extract=EXTRACT_RULE if extractive else "")
    raw, _metrics = _chat(model or config.TEXT_MODEL, prompt, TITLE_SCHEMA, temperature=0.2, num_predict=150)
    title = str(raw.get("title") or "")
    title = re.sub(r"(?:^|\s)#\S+", "", title)          # no hashtags
    title = title.strip().strip("\"'“”‘’«»").strip()    # no wrapping quotes
    title = " ".join(title.split())[:100]
    if len(title) < 3 or not _in_language(title, language):
        return None
    if extractive and not _taken_from(title, speech.get("text") or ""):
        return None  # words not in the transcript: likely invented, keep the normal title
    return title
