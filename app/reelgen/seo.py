"""YouTube SEO for a reel, from what is said in it.

1. strategy(): the local text model reads the transcript and plans: topic, search intent, audience, vibe, the main
   search phrase, related phrases, named things (entities), the questions the video answers, and a few search seeds.
2. research(): the seeds are looked up in YouTube's and Google's public search suggestions (what people actually
   type right now). Only those short phrases leave this Mac, and only when research is on.
3. write(): titles, a description, tags and hashtags, written from the transcript, the plan and the real searches.
   One part (title, description or tags) can be written again, with an instruction ("more emotional").
4. checks(): a checklist of the rules below, so a weak result is easy to see.

The rules follow YouTube's limits (title 100 characters, description 5,000, tags 500) and common Shorts practice:
the main search phrase early in the title (about 40 characters show before it is cut), a description that answers
the topic in its first line (shown in search, and what AI answers quote), 3-5 specific hashtags, no tag stuffing.
"""

import json
import logging
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise

import httpx

from .. import config, gpu
from ..analyzer import AnalysisError
from ..seo import _chat
from . import matcher, store

log = logging.getLogger("reelgen.seo")

TITLE_MAX = 100
TITLE_GOOD = 70
TITLE_FRONT = 40
DESC_MAX = 5000
TAGS_MAX = 500
TAGS_AIM = 450
HASHTAGS = (3, 5)
TEXT_LIMIT = 3000  # characters of narration given to the model (a long narration is cut)
CHAPTER_MIN = 10  # YouTube: at least 3 chapters, the first at 0:00, each at least 10 seconds
CHAPTERS = (3, 6)
CHAPTER_EVERY = 15  # about one chapter per 15 seconds of reel, within CHAPTERS
GENERIC_HASHTAGS = {"viral", "fyp", "foryou", "foryoupage", "trending", "explore", "explorepage", "viralvideo",
                    "like", "follow", "subscribe", "youtube", "video"}
INTENTS = ["learn", "how_to", "inspiration", "reminder", "story", "news", "entertainment"]
SUGGEST_URL = "https://suggestqueries.google.com/complete/search"
LANGUAGES = {"en": "English", "bn": "Bangla", "ar": "Arabic", "ur": "Urdu", "hi": "Hindi", "id": "Indonesian",
             "ms": "Malay", "tr": "Turkish", "fr": "French", "es": "Spanish", "de": "German"}


def _ask(prompt: str, schema: dict, temperature: float, num_predict: int) -> dict:
    """One model request. Ollama answers 500 when another app reloads the same model with other options while
    this request runs; then it is asked once more."""
    for attempt in (1, 2):
        try:
            raw, _ = _chat(config.TEXT_MODEL, prompt, schema, temperature=temperature, num_predict=num_predict)
            return raw
        except AnalysisError as e:
            if attempt == 2 or "Ollama error 500" not in str(e):
                raise
            log.warning("Ollama dropped the SEO request (%s); asking again", str(e)[:120])
            time.sleep(2)
    raise AssertionError("unreachable")


# ---------- what the model is given ----------

def brief(project: dict, footage: list[str]) -> dict:
    """The reel's narration and context. `footage`: categories / scenes of the clips it uses."""
    tr = project.get("transcript") or {}
    text = " ".join(" ".join((s.get("text") or "").split()) for s in tr.get("segments") or []).strip()
    return {
        "name": project.get("name") or "",
        "language": tr.get("language") or project.get("language") or "en",
        "language_name": tr.get("language_name") or project.get("language_name") or "",
        "duration": round(project.get("duration") or 0),
        "text": text[:TEXT_LIMIT],
        "cut": len(text) > TEXT_LIMIT,
        "footage": footage[:8],
        "chapters": chapter_slots(tr.get("segments") or [], project.get("duration") or 0),
    }


# ---------- chapters (timestamps in the description) ----------

def stamp(seconds: float) -> str:
    """YouTube's timestamp: 0:00, 1:05, 1:02:03."""
    s = int(seconds)
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def chapter_slots(segments: list[dict], duration: float) -> list[dict]:
    """Where the chapters start: near even spacing, each at least CHAPTER_MIN seconds, the first at 0:00. A chapter
    starts with a sentence when one starts within a few seconds; otherwise at the even spot (a 30 s reel can only
    cut at 0:10 and 0:20). -> [{start, end, text}] (3-6), or [] when the reel is too short for YouTube chapters."""
    segs = [s for s in segments if (s.get("text") or "").strip()]
    duration = float(duration or 0)
    if not segs or duration < CHAPTER_MIN * CHAPTERS[0]:
        return []
    sentence = {int(float(s["start"]) + 0.5) for s in segs}
    times = range(CHAPTER_MIN, int(duration) + 1)
    k = max(CHAPTERS[0], min(CHAPTERS[1], round(duration / CHAPTER_EVERY), int(duration // CHAPTER_MIN)))
    while k >= CHAPTERS[0]:
        cuts, prev = [0], 0
        for i in range(1, k):
            ok = [t for t in times if t >= prev + CHAPTER_MIN and t <= duration - CHAPTER_MIN * (k - i)]
            if not ok:
                break
            ideal = i * duration / k
            prev = min(ok, key=lambda t, ideal=ideal: abs(t - ideal) + (0 if t in sentence else 3))
            cuts.append(prev)
        if len(cuts) == k:
            ends = [*cuts[1:], duration]
            spans = [(float(s["start"]), float(s.get("end") or s["start"]), " ".join(s["text"].split())) for s in segs]
            return [{"start": a, "end": round(b, 1),  # the sentences heard in it, even partly
                     "text": " ".join(t for s0, s1, t in spans if s0 < b and max(s1, s0 + 0.1) > a)[:400]}
                    for a, b in zip(cuts, ends, strict=True)]
        k -= 1
    return []


# Words a chapter name can't end on: what is left when a sentence is cut, not a name ("… taught us to", "… أول جمعة من").
DANGLING = frozenset(re.split(r"\s+", """
    a an the and or but so to of in on at for from with by as that this these is are was were be we us you your our i my
    me he his she her it its they them who which when than then if not
    و ف في من على إلى الى أن وأن ان عن مع ثم أو او لكل كل التي الذي هذه هذا ما لا لم قد يا""".strip()))


def chapter_title(t: str) -> str:
    """A short chapter name: at most 6 words and 50 characters, cut between words, no trailing punctuation, not
    ending on a word that leaves it hanging."""
    words = re.sub(r"(^|\s)#\S+", " ", _plain(EMOJI.sub("", t))).split()[:6]
    out: list[str] = []
    for w in words:
        if len(" ".join([*out, w])) > 50:
            break
        out.append(w)
    while out and out[-1].strip(" .,:;!?-–—،؛").lower() in DANGLING:
        out.pop()
    return " ".join(out).strip(" .,:;!?-–—،؛")


def quoted(title: str, text: str) -> bool:
    """A chapter "name" that is only the narration's words copied in order (4 or more of them), not a name."""
    t = " ".join(WORD.findall(title.lower()))
    return len(t.split()) >= 4 and t in " ".join(WORD.findall(text.lower()))


TIMESTAMP_LINE = re.compile(r"^\s*[\[(]?((?:\d{1,2}:)?\d{1,2}:\d{2})[\])]?\s*[-–—:|]?\s*(.*)$")


def parse_chapters(description: str) -> list[dict]:
    """The timestamp lines of a description, as YouTube reads them: [{start (seconds), title}]."""
    out = []
    for line in (description or "").split("\n"):
        m = TIMESTAMP_LINE.match(line)
        if m:
            parts = [int(x) for x in m.group(1).split(":")]
            secs = parts[-1] + parts[-2] * 60 + (parts[-3] * 3600 if len(parts) == 3 else 0)
            out.append({"start": secs, "title": m.group(2).strip()})
    return out


def with_chapters(description: str, slots: list[dict], titles: list[str]) -> str:
    """The description with its chapter lines (any the model wrote itself are replaced), after the main text."""
    body = "\n".join(ln for ln in (description or "").split("\n") if not TIMESTAMP_LINE.match(ln))
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    titles = [chapter_title(t) for t in titles]
    if not slots or len([t for t in titles if t]) < len(slots):
        return body
    block = "\n".join(f"{stamp(s['start'])} {t}" for s, t in zip(slots, titles, strict=False))
    return f"{body}\n\n{block}"


def out_language(b: dict, choice: str) -> tuple[str, str]:
    """(code, name) of the language to write in: the narration's, or the one chosen."""
    code = b["language"] if choice in ("", "auto") else choice
    return code, LANGUAGES.get(code) or b["language_name"] or code


def _context(b: dict) -> str:
    bits = [f"Reel name: {b['name']}" if b["name"] else "", f"Length: {b['duration']} seconds" if b["duration"] else "",
            f"Footage shown: {', '.join(b['footage'])}" if b["footage"] else ""]
    return "\n".join(x for x in bits if x)


def _narration(b: dict) -> str:
    lang = b["language_name"] or b["language"]
    return (f"Narration ({lang}; an automatic transcript{', cut short' if b['cut'] else ''}, it may have recognition "
            f"errors):\n\"\"\"{b['text']}\"\"\"")


# ---------- 1. strategy ----------

STRATEGY_SCHEMA = {
    "type": "object",
    "properties": {
        "topic": {"type": "string"},
        "intent": {"type": "string", "enum": INTENTS},
        "audience": {"type": "string"},
        "vibe": {"type": "string"},
        "primary_keyword": {"type": "string"},
        "secondary_keywords": {"type": "array", "items": {"type": "string"}},
        "entities": {"type": "array", "items": {"type": "string"}},
        "questions": {"type": "array", "items": {"type": "string"}},
        "search_seeds": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["topic", "intent", "audience", "vibe", "primary_keyword", "secondary_keywords", "entities",
                 "questions", "search_seeds"],
}

STRATEGY_PROMPT = """You are a YouTube search strategist for short vertical videos (Shorts and Reels).
Read the narration of one video and plan how people would search for it. Base everything on what is said;
do not add facts the narration does not contain.

{narration}
{context}

Answer in {lang_name}, except search phrases, which use the words people type (often English or transliterated).
- topic: what the video is about, one plain sentence.
- intent: why people watch it: learn, how_to, inspiration, reminder, story, news or entertainment.
- audience: who it is for, a short phrase.
- vibe: the mood and tone in 2-4 words (for example "calm and hopeful").
- primary_keyword: the 2-5 word phrase someone would type into YouTube search to find exactly this video.
- secondary_keywords: 4-6 related search phrases: synonyms, longer variants, other spellings or transliterations
  (fajr / fajar, dua / duaa), the question form.
- entities: up to 8 names, places, books, practices or ideas the narration names or clearly means.
- questions: 1-3 questions this video answers, the way a viewer would ask them.
- search_seeds: 3-4 short phrases (2-4 words) to look up in YouTube search suggestions."""


def _clean_list(items, n: int, length: int = 80) -> list[str]:
    out = []
    for x in items or []:
        x = " ".join(str(x).split())[:length].strip(" .,#")
        if x and x.lower() not in {o.lower() for o in out}:
            out.append(x)
    return out[:n]


def strategy(b: dict, lang_name: str) -> dict:
    prompt = STRATEGY_PROMPT.format(narration=_narration(b), context=_context(b), lang_name=lang_name)
    raw = _ask(prompt, STRATEGY_SCHEMA, temperature=0.3, num_predict=700)
    s = {
        "topic": " ".join(str(raw.get("topic") or "").split())[:240],
        "intent": raw.get("intent") if raw.get("intent") in INTENTS else "learn",
        "audience": " ".join(str(raw.get("audience") or "").split())[:120],
        "vibe": " ".join(str(raw.get("vibe") or "").split())[:60],
        "primary_keyword": " ".join(str(raw.get("primary_keyword") or "").split())[:80].strip(" .,#"),
        "secondary_keywords": _clean_list(raw.get("secondary_keywords"), 6),
        "entities": _clean_list(raw.get("entities"), 8, 60),
        "questions": _clean_list(raw.get("questions"), 3, 160),
        "search_seeds": _clean_list(raw.get("search_seeds"), 4, 50),
    }
    if not s["primary_keyword"]:
        s["primary_keyword"] = (s["secondary_keywords"] or [b["name"]])[0]
    return s


# ---------- 2. research: what people search ----------

def _suggest(query: str, youtube: bool, hl: str) -> list[str]:
    params = {"client": "firefox", "hl": hl, "q": query}
    if youtube:
        params["ds"] = "yt"
    try:
        with httpx.Client(timeout=6, headers={"User-Agent": "Mozilla/5.0"}) as client:
            res = client.get(SUGGEST_URL, params=params)
        if res.status_code != 200:
            return []
        data = res.json()
        return [str(x) for x in data[1]][:10] if isinstance(data, list) and len(data) > 1 else []
    except (httpx.HTTPError, ValueError, IndexError):
        return []


WORD = re.compile(r"[^\W_]+", re.UNICODE)


DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹০১২৩৪৫৬৭৮৯", "0123456789" * 3)


def _norm(w: str) -> str:
    """One form per word: "flowers" -> "flower", Arabic "والجمعة" / "الجمعة" -> "جمعة", "١٠" -> "10"."""
    w = w.translate(DIGITS)
    if len(w) > 3 and w.endswith("s") and w.isascii():
        return w[:-1]
    for pre in ("وال", "بال", "فال", "لل", "ال"):
        if w.startswith(pre) and len(w) - len(pre) >= 2:
            return w[len(pre):]
    return w


def _words(text: str) -> set[str]:
    return {_norm(w) for w in WORD.findall(text.lower())}


YEAR = re.compile(r"(19|20)\d\d")

# Words a search may add without changing what it is about (a language, a format).
FORMAT_WORDS = _words("english arabic bangla bengali urdu hindi indonesian malay turkish french spanish translation "
                      "meaning lyrics full short shorts status video audio benefits benefit with and the for of in "
                      "how what why when which best daily").union(_words(" ".join(LANGUAGES.values())))


def topic_words(b: dict, s: dict, *texts: str) -> set[str]:
    """Every word the video is about: the narration, the plan (keywords, names, questions) and the given texts."""
    plan = [s.get("topic") or "", s.get("primary_keyword") or "", *(s.get("secondary_keywords") or []),
            *(s.get("entities") or []), *(s.get("questions") or []), *(s.get("search_seeds") or [])]
    said = _words(b.get("text") or "")
    # a year counts only when the narration says it (models like to add an old year: "dua 2025")
    return said | {w for w in _words(" ".join([*plan, *texts])) if not YEAR.fullmatch(w) or w in said}


def on_topic(phrase: str, known: set[str]) -> bool:
    """A tag or search fits when each of its real words is one the video is about: "isha prayer dua" doesn't fit
    a video about the dua after Fajr, "dua after fajr in english" does."""
    words = {w for w in _words(phrase) if (len(w) > 2 or any(ch.isdigit() for ch in w)) and w not in FORMAT_WORDS}
    return not words - known  # a number counts too: "dua 10 muharram" doesn't fit a video about the first Friday


def research(s: dict, b: dict, hl: str) -> dict:
    """Search suggestions for the seeds, from YouTube and Google, ranked by how often they come up and how
    close they are to what is said."""
    seeds = _clean_list([s["primary_keyword"], *s["search_seeds"]], 5, 50)
    jobs = [(q, yt) for q in seeds for yt in (True, False)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda j: (j, _suggest(j[0], j[1], hl)), jobs))
    found: dict[str, dict] = {}
    for (_, yt), items in results:
        for text in items:
            key = " ".join(text.lower().split())
            f = found.setdefault(key, {"text": key, "youtube": False, "google": False, "hits": 0})
            f["youtube"] |= yt
            f["google"] |= not yt
            f["hits"] += 1
    spoken = _words(b["text"]) | _words(" ".join([s["primary_keyword"], *s["secondary_keywords"], *s["entities"]]))
    for f in found.values():
        w = _words(f["text"])
        f["fit"] = round(len(w & spoken) / max(1, len(w)), 2)
        f["score"] = f["hits"] + 2 * f["fit"] + (1 if f["youtube"] and f["google"] else 0)
    ranked = sorted(found.values(), key=lambda f: (-f["score"], len(f["text"])))
    ok = any(items for _, items in results)
    return {"seeds": seeds, "queries": ranked[:24], "ok": ok, "at": time.time(), "hl": hl}


# ---------- 3. writing ----------

RULES = {
    "title": """TITLE rules:
- Up to 70 characters (never over 100). Put the main search phrase, or a close real search from the list, in the
  first 40 characters.
- Specific and true to the narration; it should make the viewer feel the vibe ({vibe}) and want to watch.
- Capitalised like a headline (Dua After Fajr Prayer for Knowledge), not all lowercase.
- No hashtags, no emojis, no clickbait the video does not deliver, no hype words (powerful, amazing, must watch),
  no words in ALL CAPS except short acronyms.
- Give 3 different options: one keyword-first, one emotional or curiosity-led, one phrased as the viewer's question.""",
    "description": """DESCRIPTION rules:
- First line: answer the main question or state the core message directly, using the main search phrase, in at most
  150 characters. This line shows in search results and is what AI answers quote.
- Then 2-4 short lines with the key points or a short quote from the narration, naturally using related phrases and
  named things. No keyword lists.
- Then one short line: a specific question about this topic that a viewer can answer in a comment.
- Put each part on its own line (use line breaks). 300-900 characters in all. Do not put hashtags or timestamps in
  the description (they are added separately).""",
    "tags": """TAGS rules:
- 10-18 tags, all together under 450 characters. The first tag is the main search phrase. Then phrases from the
  title and the description, real searches from the list that fit, named things, and common other spellings or
  transliterations. Every tag must be something the title, the description or the narration is about.
- Lowercase, no # signs, no tags unrelated to the narration.
HASHTAGS rules:
- 3-5 hashtags, the most important first: the main search phrase, then 2-4 of the tags, each with its words joined
  without spaces (no #viral, #fyp or #trending). #shorts may be one of them.""",
}

PART_SCHEMA = {
    "title": {"titles": {"type": "array", "items": {"type": "string"}}},
    "description": {"description": {"type": "string"}},
    "tags": {"tags": {"type": "array", "items": {"type": "string"}},
             "hashtags": {"type": "array", "items": {"type": "string"}}},
}

STYLE = """STYLE (no "SEO slop"):
- Write plainly, like a knowledgeable friend. Every sentence says something specific from the narration: a name, the
  words said, what it asks for, when or why to say it. If a sentence would fit any other video, leave it out.
- No hype or filler words: {slop}. The same in {lang_name}: no empty praise words or flowery phrases.
- No emojis. Do not repeat the title in other words. Use the main search phrase at most twice in the description.
- No generic calls ("like and subscribe", "share if it helped", "comment below", "let us know"). End with one
  specific question about this topic that a viewer can answer in a comment."""

CONNECTED = """ONE MESSAGE: the title, the description, the chapters, the tags and the hashtags are about the same
thing and use the same words. The main search phrase "{kw}" appears in the title, in the first line of the
description and as the first tag. The description explains what the title promises. Words people search for in the
title come back in the description and the tags; the hashtags repeat the main phrase and the strongest tags."""

CHAPTER_RULES = """CHAPTERS: the video is split into {n} parts (timestamps are added for you). Give exactly {n} chapter
titles, in order, 2-5 words each: a short label like a heading that names what that part is about (for example
"When to say it", "The words of the dua", "Asking for healing"). Do not copy the narration's words in order, do not
end in the middle of a sentence. Use words from the title and tags where they fit. Not "Intro" or "Part 1".
{parts}"""

CHAPTER_PROMPT = """Name the chapters of a short video, in {lang_name}. Each part's words are below. For each part give
a label like a heading, 2-5 words, that says what it is about (for example "When to say it", "The words of the dua",
"Asking for healing"), not its first words copied. The video is about: {kw}.

{parts}

Give exactly {n} labels, in order."""


def name_chapters(slots: list[dict], lang_name: str, kw: str) -> list[str]:
    """Ask again for chapter names alone (a few seconds) when the model copied the narration instead."""
    prompt = CHAPTER_PROMPT.format(lang_name=lang_name, kw=kw, n=len(slots), parts="\n".join(
        f'{i}. "{c["text"]}"' for i, c in enumerate(slots, 1)))
    schema = {"type": "object", "properties": {"chapters": {"type": "array", "items": {"type": "string"}}},
              "required": ["chapters"]}
    try:
        return [str(x) for x in _ask(prompt, schema, temperature=0.4, num_predict=200).get("chapters") or []]
    except AnalysisError:
        return []


def chapter_names(slots: list[dict], titles: list[str], lang_name: str, kw: str) -> list[str]:
    """Good chapter names for the slots: the model's, with any that are copied narration or empty asked again."""
    titles = [chapter_title(t) for t in titles][:len(slots)]
    titles += [""] * (len(slots) - len(titles))
    bad = [i for i, (t, c) in enumerate(zip(titles, slots, strict=True)) if not t or quoted(t, c["text"])]
    if bad:
        again = [chapter_title(t) for t in name_chapters(slots, lang_name, kw)]
        for i in bad:
            if i < len(again) and again[i] and not quoted(again[i], slots[i]["text"]):
                titles[i] = again[i]
        log.info("chapter names asked again: %d of %d copied the narration", len(bad), len(slots))
    return titles

WRITE_PROMPT = """You write YouTube SEO for a short vertical video. Everything must come from what is said in it.

{narration}
{context}

The plan:
{plan}

What people search right now (YouTube and Google suggestions, best fits first):
{searches}

Write in {lang_name}. Tags may mix {lang_name} and the English or transliterated words people search with.

{style}

{connected}

{rules}{extra}"""


def _plan_text(s: dict) -> str:
    return json.dumps({k: s[k] for k in ("topic", "intent", "audience", "vibe", "primary_keyword",
                                         "secondary_keywords", "entities", "questions")},
                      ensure_ascii=False, indent=1)


def _searches_text(r: dict | None, known: set[str]) -> str:
    """The real searches the writer may use: only those about this video (not another prayer, month or person)."""
    qs = [q["text"] for q in (r or {}).get("queries") or [] if q.get("fit", 0) >= 0.34 and on_topic(q["text"], known)]
    return "\n".join(f"- {q}" for q in qs[:15]) if qs else "(none that fit)" if r else "(not looked up)"


def write(b: dict, s: dict, r: dict | None, lang_name: str, parts: list[str], current: dict | None = None,
          instruction: str = "") -> dict:
    """Write the given parts ("title", "description", "tags"). `current` is what the reel has now: when a part
    is written again it must differ from it."""
    extra = ""
    if current and parts != ["title", "description", "tags"]:
        prev = {}
        if "title" in parts:
            prev["titles already written (write different ones)"] = (current.get("titles") or [])[:6]
        else:
            prev["title (keep connected to it)"] = current.get("title") or ""
        if "description" in parts:
            if current.get("description"):
                prev["current description (write a new, better one)"] = current["description"]
        else:
            prev["description (keep connected to it)"] = current.get("description") or ""
        if "tags" in parts:
            if current.get("tags"):
                prev["current tags (improve them)"] = current["tags"]
        else:
            prev["tags (keep connected to them)"] = current.get("tags") or []
        extra += "\n\nWhat the video has now:\n" + json.dumps(prev, ensure_ascii=False, indent=1)
    if instruction:
        extra += f"\n\nThe creator asks: {instruction}"
    slots = b.get("chapters") or [] if "description" in parts else []
    props = {k: v for p in parts for k, v in PART_SCHEMA[p].items()}
    if slots:
        props["chapters"] = {"type": "array", "items": {"type": "string"}}
    schema = {"type": "object", "properties": props, "required": list(props)}
    rules = "\n\n".join(RULES[p].format(vibe=s.get("vibe") or "the narration's") for p in parts)
    if slots:
        rules += "\n\n" + CHAPTER_RULES.format(n=len(slots), parts="\n".join(
            f'{i}. {stamp(c["start"])}-{stamp(c["end"])}: "{c["text"]}"' for i, c in enumerate(slots, 1)))
    known = topic_words(b, s)
    prompt = WRITE_PROMPT.format(narration=_narration(b), context=_context(b), plan=_plan_text(s),
                                 searches=_searches_text(r, known), lang_name=lang_name, rules=rules, extra=extra,
                                 connected=CONNECTED.format(kw=s.get("primary_keyword") or ""),
                                 style=STYLE.format(slop=SLOP_EXAMPLES, lang_name=lang_name))
    raw = _ask(prompt, schema, temperature=0.55 if len(parts) == 3 else 0.8, num_predict=1600)
    out = clean_parts(raw)
    if "description" in out:
        names = chapter_names(slots, raw.get("chapters") or [], lang_name, s.get("primary_keyword") or "") if slots else []
        out["description"] = with_chapters(out["description"], slots, names)[:DESC_MAX]
    if "tags" in out:  # drop tags about something else (another prayer, month or person)
        cur = current or {}
        fits = topic_words(b, s, *(out.get("titles") or [cur.get("title") or ""]),
                           out.get("description") or cur.get("description") or "")
        dropped = [t for t in out["tags"] if not on_topic(t, fits)]
        if dropped:
            log.info("SEO tags left out as off-topic: %s", dropped)
        out["tags"] = [t for t in out["tags"] if t not in dropped]
    return connect(out, s)


def connect(out: dict, s: dict) -> dict:
    """Tie the parts together where the model didn't: the main search phrase is the first tag, and its hashtag
    leads the hashtags."""
    kw = " ".join(str(s.get("primary_keyword") or "").lower().split())
    if kw and "tags" in out:
        tags = [t for t in out["tags"] if t != kw]
        out["tags"] = clean_tags([kw, *tags])
    if kw and "hashtags" in out:
        tag = re.sub(r"[\W_]", "", kw)
        if tag and not any(h.lower() == tag.lower() for h in out["hashtags"]):
            out["hashtags"] = clean_hashtags([tag, *out["hashtags"]])
    if "hashtags" in out:  # each hashtag repeats words of the title, description or tags; else take the tags'
        text = _squash(" ".join([*(out.get("titles") or []), out.get("description") or "", *(out.get("tags") or [])]))
        keep = [h for h in out["hashtags"] if h.lower() == "shorts" or _squash(h) in text]
        for t in out.get("tags") or []:
            if len(clean_hashtags(keep)) >= HASHTAGS[0]:
                break
            keep.append(re.sub(r"[\W_]", "", t))
        out["hashtags"] = clean_hashtags(keep)
    return out


# ---------- cleaning ----------

def _plain(text: str) -> str:
    return unicodedata.normalize("NFC", " ".join(str(text or "").split()))


# ---------- SEO slop: hype, filler and generic calls ----------

SLOP = [  # English phrases that say nothing about the video (other languages: the prompt asks for the same)
    r"perfect for", r"dive (?:in|into)", r"delve", r"unlock", r"unleash", r"embark", r"journey", r"elevate",
    r"game[- ]changer", r"must[- ]watch", r"life[- ]changing", r"mind[- ]blowing", r"you won'?t believe",
    r"soul[- ]stirring", r"transformative", r"timeless", r"profound", r"heartfelt", r"testament to",
    r"in today'?s (?:fast[- ]paced )?world", r"resonates?", r"seekers?", r"in this video", r"this is it",
    r"don'?t forget to", r"like,? (?:and|&) subscribe", r"hit the bell", r"smash (?:that|the) like",
    r"stay tuned", r"share if (?:it|this) helped(?: you)?", r"comment below", r"let us know", r"check (?:it|this) out",
    r"powerful", r"amazing", r"incredible", r"stunning", r"breathtaking", r"ultimate", r"with reverence",
]
SLOP_RE = re.compile(r"\b(?:" + "|".join(SLOP) + r")\b", re.IGNORECASE)
SLOP_EXAMPLES = ", ".join(f'"{x}"' for x in ("perfect for", "journey", "unlock", "dive into", "powerful",
                                               "life-changing", "seekers", "heartfelt", "in this video", "this is it"))
# pictographs and symbols, not letters: ﷺ and other Arabic ligatures stay
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF\uFE0F\u200D\u20E3]")


def slop_found(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0).lower() for m in SLOP_RE.finditer(text or "")))


def deslop(text: str, keep_first: bool = True) -> str:
    """Take filler out of a description: emojis go; a sentence that is only filler (hype words, generic calls,
    "This is it.") goes, except in the first line, which is the answer; a sentence said twice goes."""
    out_lines, seen = [], set()
    for i, line in enumerate((text or "").split("\n")):
        line = re.sub(r"\s+([.,!?؟،;:])", r"\1", " ".join(EMOJI.sub("", line).split()))
        if TIMESTAMP_LINE.match(line) or (i == 0 and keep_first):
            seen.update(_squash(x) for x in SENTENCE_END.split(line))
            out_lines.append(line)
            continue
        kept = []
        for sent in SENTENCE_END.split(line):
            key = _squash(sent)
            if not key or key in seen:
                continue
            if SLOP_RE.search(sent) and len(_words(sent)) <= 14:
                continue
            seen.add(key)
            kept.append(sent)
        out_lines.append(" ".join(kept))
    # one closing question to answer in the comments (the last one asked), not a string of them
    asks = [(i, q) for i, line in enumerate(out_lines) if i and not TIMESTAMP_LINE.match(line)
            for q in SENTENCE_END.split(line) if re.search(r"[?؟]\s*$", q)]
    for i, q in asks[:-1]:
        out_lines[i] = " ".join(x for x in SENTENCE_END.split(out_lines[i]) if x != q)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()


SMALL_WORDS = {"a", "an", "the", "and", "or", "but", "for", "to", "of", "in", "on", "at", "by", "with", "from", "as", "is"}


def headline(t: str) -> str:
    """An all-lowercase Latin title in headline case ("dua after fajr" -> "Dua After Fajr"); others as they are."""
    if re.search(r"[A-Z]", t) or not re.search(r"[a-z]", t):
        return t
    words = t.split(" ")
    return " ".join(w if (i and w in SMALL_WORDS) or not w[:1].isascii() else w[:1].upper() + w[1:]
                    for i, w in enumerate(words))


def clean_title(t: str) -> str:
    t = re.sub(r"(^|\s)#[^\s#]+", " ", _plain(t)).strip(" \"'“”")
    t = re.sub(r"[<>]", "", t)  # YouTube refuses these
    return headline(" ".join(t.split())[:TITLE_MAX])


def clean_tags(tags) -> list[str]:
    out: list[str] = []
    for t in tags or []:
        t = re.sub(r"[<>,#]", " ", _plain(t)).strip().lower()
        t = " ".join(t.split())[:60]
        if len(t) >= 2 and t not in out:
            out.append(t)
    while out and tags_length(out) > TAGS_MAX:
        out.pop()
    return out


def clean_hashtags(items) -> list[str]:
    out: list[str] = []
    for h in items or []:
        h = re.sub(r"[\W_]", "", _plain(h), flags=re.UNICODE)  # one word: no spaces or underscores
        if h and h.lower() not in GENERIC_HASHTAGS and h.lower() not in {o.lower() for o in out}:
            out.append(h[:40])
    return out[:HASHTAGS[1]]


SENTENCE_END = re.compile(r"(?<=[.!?؟।])\s+")


HASHTAG_LINE = re.compile(r"^(#[^\s#]+\s*)+$")


def clean_description(d: str) -> str:
    lines = [" ".join(ln.split()) for ln in str(d or "").replace("\r", "").split("\n")]
    lines = [ln for ln in lines if not HASHTAG_LINE.match(ln)]  # hashtags are added at the end when uploading
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if "\n" not in text:  # one block: the answer on its own line, then the points, then the closing line
        parts = SENTENCE_END.split(text)
        if len(parts) >= 3:
            text = "\n\n".join([parts[0], " ".join(parts[1:-1]), parts[-1]])
    return re.sub(r"[<>]", "", text)[:DESC_MAX]


def clean_parts(raw: dict) -> dict:
    out = {}
    if "titles" in raw:
        titles = [t for t in dict.fromkeys(clean_title(EMOJI.sub("", x)) for x in raw.get("titles") or []) if t][:3]
        out["titles"] = sorted(titles, key=lambda t: bool(slop_found(t)))  # a title without hype words first
    if "description" in raw:
        out["description"] = clean_description(deslop(clean_description(raw.get("description"))))
    if "tags" in raw:
        out["tags"] = clean_tags(raw.get("tags"))
    if "hashtags" in raw:
        out["hashtags"] = clean_hashtags(raw.get("hashtags"))
    return out


def tags_length(tags: list[str]) -> int:
    """How YouTube counts the tag box: a tag with a space counts its quotes too, plus a comma between tags."""
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1)


# ---------- 4. checks ----------

def _has_phrase(text: str, phrase: str) -> bool:
    want = _words(phrase)
    return bool(want) and len(want & _words(text)) >= max(1, round(len(want) * 0.67))


def _squash(text: str) -> str:
    return re.sub(r"[\W_]", "", (text or "").lower())


def chapter_check(desc: str, duration: float | None) -> dict:
    """YouTube's chapter rules: at least 3 timestamps, the first 0:00, in order, each chapter at least 10 seconds."""
    ch = parse_chapters(desc)
    if not ch:
        short = duration is not None and duration < CHAPTER_MIN * CHAPTERS[0]
        return {"id": "chapters", "ok": short,
                "label": "No chapters: the reel is under 30 seconds" if short else "No chapters",
                "tip": "YouTube needs 3 chapters of at least 10 seconds." if short
                else "Write the description again to add timestamps (0:00 first, at least 3, 10 s or more each)."}
    starts = [c["start"] for c in ch]
    ends = [*starts[1:], duration if duration else starts[-1] + CHAPTER_MIN]
    problems = []
    if starts[0] != 0:
        problems.append("the first must be 0:00")
    if len(ch) < CHAPTERS[0]:
        problems.append("at least 3 are needed")
    if any(b <= a for a, b in pairwise(starts)):
        problems.append("they must be in order")
    elif any(b - a < CHAPTER_MIN for a, b in zip(starts, ends, strict=True)):
        problems.append("each must be 10 s or longer")
    if duration and starts[-1] >= duration:
        problems.append("one starts after the end")
    return {"id": "chapters", "ok": not problems, "label": f"{len(ch)} chapters with timestamps",
            "tip": "; ".join(problems).capitalize() + "." if problems
            else "YouTube shows them on the timeline (0:00 first, each 10 s or more)."}


def checks(seo: dict, duration: float | None = None) -> list[dict]:
    s = seo.get("strategy") or {}
    kw = s.get("primary_keyword") or ""
    title = seo.get("title") or ""
    desc = seo.get("description") or ""
    tags = seo.get("tags") or []
    hashtags = seo.get("hashtags") or []
    searches = [q["text"] for q in (seo.get("research") or {}).get("queries") or [] if q.get("fit", 0) >= 0.5]
    first = SENTENCE_END.split(desc.split("\n")[0])[0]
    out = [
        {"id": "title_len", "ok": 0 < len(title) <= TITLE_GOOD,
         "label": f"Title is {len(title)} characters", "tip": f"Up to {TITLE_GOOD} reads in full; YouTube allows {TITLE_MAX}."},
        {"id": "title_kw", "ok": bool(kw) and _has_phrase(title[:TITLE_FRONT + 10], kw),
         "label": "Main search phrase early in the title", "tip": f"“{kw}” in the first {TITLE_FRONT} characters, before it is cut."},
        {"id": "desc_first", "ok": bool(kw) and _has_phrase(first[:200], kw) and len(first) <= 200,
         "label": "Description opens with the answer", "tip": "The first line uses the main phrase and says what the video gives."},
        {"id": "desc_len", "ok": 150 <= len(desc) <= 1500,
         "label": f"Description is {len(desc)} characters", "tip": "150-1,500 is enough for a short video."},
        {"id": "tags", "ok": 8 <= len(tags) and tags_length(tags) <= TAGS_MAX,
         "label": f"{len(tags)} tags, {tags_length(tags)} of {TAGS_MAX} characters", "tip": "8-18 tags that fit, under 500 characters."},
        {"id": "hashtags", "ok": HASHTAGS[0] <= len(hashtags) <= HASHTAGS[1],
         "label": f"{len(hashtags)} hashtags", "tip": "3-5 specific hashtags; the first 3 show above the title."},
    ]
    if searches:
        used = [q for q in searches if _has_phrase(title + " " + " ".join(tags), q)]
        out.append({"id": "searches", "ok": bool(used), "label": "Uses a real search people type",
                    "tip": "At least one phrase from the YouTube or Google suggestions in the title or tags."})
    out.append(chapter_check(desc, duration))
    slop = slop_found(title + "\n" + desc)
    stuffed = kw and len(re.findall(re.escape(kw.lower()), desc.lower())) > 3
    out.append({"id": "no_slop", "ok": not slop and not stuffed, "label": "No filler or hype words",
                "tip": (f"Take out: {', '.join(chr(8220) + x + chr(8221) for x in slop[:5])}. " if slop else "")
                + (f"“{kw}” is repeated more than 3 times in the description." if stuffed else "")
                if slop or stuffed else "Plain and specific: nothing that would fit any other video."})
    # do the parts tell one story?
    if kw:
        where = [n for n, ok in (("title", _has_phrase(title, kw)), ("description", _has_phrase(desc, kw)),
                                 ("tags", any(_has_phrase(t, kw) for t in tags))) if not ok]
        out.append({"id": "connected", "ok": not where, "label": "Title, description and tags share the main phrase",
                    "tip": f"“{kw}” is missing from the {' and the '.join(where)}." if where
                    else f"“{kw}” is in all three, so they point at the same search."})
    known = topic_words({}, s, title, desc)
    loose = [t for t in tags if not on_topic(t, known)]
    out.append({"id": "tags_fit", "ok": bool(tags) and not loose, "label": "Every tag is about this video",
                "tip": f"About something the video doesn't mention: {', '.join(loose[:4])}." if loose
                else "Each tag's words come from the title, the description or the plan."})
    joined = _squash(" ".join([title, desc, *tags]))
    off = [h for h in hashtags if h.lower() != "shorts" and _squash(h) not in joined]
    out.append({"id": "hashtags_fit", "ok": bool(hashtags) and not off, "label": "Hashtags repeat the main words",
                "tip": f"Not in the title, description or tags: {', '.join('#' + h for h in off)}." if off
                else "Each hashtag is a phrase from the title, description or tags."})
    return out


# ---------- thumbnail text ----------

THUMB_PROMPT = """Write text for the thumbnail of a short vertical video: big words over a picture, read in one
second. Everything must come from what is said in it.

{narration}

Its title: {title}
Its main search phrase: {kw}

Give 4 different options in {lang_name}, each 2-5 words: the core of the message, a phrase the viewer would want to
hear, or the question the video answers. Plain words, no emojis, no hashtags, no hype words (powerful, amazing, must
watch), no full stop at the end."""


def thumbnail_texts(p: dict, language: str = "auto") -> list[str]:
    """Short texts for the reel's thumbnail, in the narration's (or the SEO's) language."""
    b = brief(p, [])
    if not b["text"]:
        raise NoTranscript("This reel has no transcript yet: the thumbnail text is written from what is said.")
    seo = store.seo_get(p["id"]) or {}
    _, lang_name = out_language(b, seo.get("language") or language)
    prompt = THUMB_PROMPT.format(narration=_narration(b), title=seo.get("title") or b["name"],
                                 kw=(seo.get("strategy") or {}).get("primary_keyword") or "", lang_name=lang_name)
    schema = {"type": "object", "properties": {"texts": {"type": "array", "items": {"type": "string"}}},
              "required": ["texts"]}
    with gpu.model_lock:
        raw = _ask(prompt, schema, temperature=0.8, num_predict=200)
    out = []
    for t in raw.get("texts") or []:
        t = " ".join(EMOJI.sub("", re.sub(r"#\S+", "", _plain(t))).split()).strip(" .\"'“”")
        if t and 1 <= len(t.split()) <= 7 and t not in out and not slop_found(t):
            out.append(t[:60])
    return out[:4]


# ---------- one reel, start to finish (the SEO panel and the background "seo" job) ----------

class NoTranscript(ValueError):
    pass


def footage_labels(p: dict) -> list[str]:
    """What the reel shows: the category and subcategory of its clips' videos, in order, once each."""
    ids = [c["video_id"] for c in p.get("timeline") or [] if c.get("video_id")]
    seen: list[str] = []
    for v in matcher.cards(list(dict.fromkeys(ids))).values():
        label = " ".join(str(v.get(k) or "").replace("_", " ") for k in ("category", "subcategory")).strip()
        if label and label not in seen:
            seen.append(label)
    return seen


def run(p: dict, part: str = "all", instruction: str = "", language: str = "auto", research_on: bool = True) -> dict:
    """Write the reel's SEO ("all": plan, research, then title, description and tags), or one part again, and save
    it. Raises NoTranscript, analyzer.EngineUnavailable (Ollama isn't running) or AnalysisError."""
    b = brief(p, footage_labels(p))
    if not b["text"]:
        raise NoTranscript("This reel has no transcript yet: SEO is written from what is said.")
    current = store.seo_get(p["id"]) or {}
    code, lang_name = out_language(b, language)
    whole = part == "all" or not current.get("strategy") or current.get("language") != code
    started = time.time()
    if whole:
        with gpu.model_lock:
            plan = strategy(b, lang_name)
        found = research(plan, b, code if code in LANGUAGES else "en") if research_on else None
    else:
        plan, found = current["strategy"], current.get("research")
    parts = ["title", "description", "tags"] if whole else [part]
    with gpu.model_lock:
        new = write(b, plan, found, lang_name, parts, current, " ".join(instruction.split()))
    seo = {k: current.get(k) for k in ("title", "description", "tags", "hashtags", "titles", "descriptions")}
    old = current.get("description")
    if new.get("description") and old and old != new["description"]:  # the replaced one stays as an option
        seo["descriptions"] = [old, *[d for d in current.get("descriptions") or [] if d not in (old, new["description"])]][:5]
    if new.get("titles"):
        seo["titles"] = (new["titles"] + [t for t in current.get("titles") or [] if t not in new["titles"]])[:12]
        seo["title"] = new["titles"][0]
    for k in ("description", "tags", "hashtags"):
        if new.get(k):
            seo[k] = new[k]
    seo.update(strategy=plan, research=found, language=code, model=config.TEXT_MODEL,
               edited=False if whole else current.get("edited", False))
    saved = store.seo_save(p["id"], seo)
    log.info("SEO for reel %s (%s) written in %.1fs", p["id"], ",".join(parts), time.time() - started)
    return saved
