"""YouTube SEO for a reel, from what is said in it.

1. strategy(): the local text model reads the transcript and plans: topic, search intent, audience, vibe, the main
   search phrase, related phrases, named things (entities), the questions the video answers, and a few search seeds.
   With the narration it gets the creator's note ("What is this video about?") and, when the reel keeps its own
   video, the text shown in it (onscreen.py): a narration doesn't always name its subject. Library footage is never
   described: it is stock video and isn't what the reel is about. What the plan adds that none of these support is
   left out.
2. research(): the seeds are looked up in YouTube's and Google's public search suggestions (what people actually
   type right now). Only those short phrases leave this Mac, and only when research is on.
   settle_keyword(): the main phrase becomes a real search when one says the same thing as the model's guess.
3. write(): titles, a description, tags and hashtags, written from the transcript, the plan and the real searches.
   The best title option is used; a narration in Arabic, Urdu, Bangla or Hindi is quoted as transcribed instead
   of retyped by the model. One part (title, description or tags) can be written again, with an instruction.
   repair(): a part that fails its checks is written once more, and kept only if it then passes.
4. checks(): a checklist of the rules below, so a weak result is easy to see.

Each step is checked before the next one builds on it (see "checkpoints" below; shown in the panel):
  1. plan      the main phrase is spelled as said (not as the video's own captions misspell it) and means what is
               said (closeness.py); else planned once more, told what was wrong
  2. searches  the main phrase is a real search; if none means the same, a real one that fits and is close in
               meaning takes its place
  3. rules     a part failing the checklist is written once more (repair())
  4. review    misspellings and misheard surah names (surahs.py) put right, tags far off in meaning dropped, then the
               text model checks each sentence against the narration; one that says what the speaker doesn't is
               written again (twice at most), kept only when it is better and breaks no rule

The rules follow YouTube's limits (title 100 characters, description 5,000, tags 500) and common Shorts practice:
the main search phrase early in the title (about 40 characters show before it is cut), a description that answers
the topic in its first line (shown in search, and what AI answers quote), 3-5 short hashtags, no tag stuffing
(YouTube: tags play a minimal role, mostly for misspellings). docs/seo-audit.md has the review behind this.
"""

import hashlib
import json
import logging
import math
import re
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from functools import cache
from itertools import pairwise

import httpx

from .. import config, gpu
from ..analyzer import AnalysisError
from ..seo import _chat
from . import closeness, onscreen, store, surahs

log = logging.getLogger("reelgen.seo")

TITLE_MAX = 100
TITLE_GOOD = 70
TITLE_FRONT = 40
DESC_MAX = 5000
TAGS_MAX = 500
TAGS_AIM = 450
TAGS_FEW = 5  # fewer than this and the check asks for more; YouTube: tags matter little, mostly for misspellings
HASHTAGS = (3, 5)
HASHTAG_WORDS = 3  # a hashtag is a topic people browse: up to this many words joined
TEXT_LIMIT = 3000  # characters of narration given to the model (a long narration is cut)
ABOUT_MAX = 400  # characters of the creator's note
SCREEN_LIMIT = 1200  # characters of on-screen text given to the model
CHAPTER_MIN = 10  # YouTube: at least 3 chapters, the first at 0:00, each at least 10 seconds
CHAPTERS = (3, 6)
CUT_EDGE = 1.5  # seconds before a chapter ends in which a line on screen already belongs to the next one
CHAPTER_EVERY = 15  # about one chapter per 15 seconds of reel, within CHAPTERS
GENERIC_HASHTAGS = {"viral", "fyp", "foryou", "foryoupage", "trending", "explore", "explorepage", "viralvideo",
                    "like", "follow", "subscribe", "youtube", "video"}
INTENTS = ["learn", "how_to", "inspiration", "reminder", "story", "news", "entertainment"]
SUGGEST_URL = "https://suggestqueries.google.com/complete/search"
LANGUAGES = {"en": "English", "bn": "Bangla", "ar": "Arabic", "ur": "Urdu", "hi": "Hindi", "id": "Indonesian",
             "ms": "Malay", "tr": "Turkish", "fr": "French", "es": "Spanish", "de": "German"}


def context_for(prompt: str, num_predict: int) -> int:
    """The context window a request needs, in steps of 4,096 tokens. Ollama silently drops the start of a prompt
    that doesn't fit (here: the narration), so a long or non-Latin narration gets a bigger window. Measured with
    qwen3-vl: about 0.27 tokens per Latin character and 1.05 per character of Arabic, Urdu or Bangla."""
    need = sum(0.27 if ch.isascii() else 1.05 for ch in prompt) + num_predict + 256
    return min(16384, 4096 * max(1, math.ceil(need / 4096)))


def _ask(prompt: str, schema: dict, temperature: float, num_predict: int) -> dict:
    """One model request. Ollama answers 500 when another app reloads the same model with other options while
    this request runs; then it is asked once more."""
    for attempt in (1, 2):
        try:
            raw, _ = _chat(config.TEXT_MODEL, prompt, schema, temperature=temperature, num_predict=num_predict,
                           num_ctx=context_for(prompt, num_predict))
            return raw
        except AnalysisError as e:
            if attempt == 2 or "Ollama error 500" not in str(e):
                raise
            log.warning("Ollama dropped the SEO request (%s); asking again", str(e)[:120])
            time.sleep(2)
    raise AssertionError("unreachable")


# ---------- what the model is given ----------

def reel_name(name: str) -> str:
    """The reel's name as context for the model: without the download's [numbers] and symbols, or "" when no words
    are left ("[73K_views][1005542272324459]")."""
    n = " ".join(EMOJI.sub("", re.sub(r"\[[^\]]*\]", " ", name or "")).split()).strip(" -_|·")
    return n if sum(ch.isalpha() for ch in n) >= 3 else ""


def clean_about(text: str | None) -> str:
    """The creator's note on what the video is about, on one line."""
    return " ".join(str(text or "").split())[:ABOUT_MAX].strip()


def brief(project: dict, shown: list[dict] | None = None) -> dict:
    """The reel's narration and context, with the creator's note and the text its own video shows (`shown`, as
    onscreen.read() gives it; by default what was read before). Library footage is left out on purpose: it is stock
    video laid under the narration, and its labels ("mosque", "storm", "sunrise") turned into tags and topics the
    video isn't about."""
    tr = project.get("transcript") or {}
    segs = tr.get("segments") or []
    text = " ".join(" ".join((s.get("text") or "").split()) for s in segs).strip()
    # a surah the transcript mishears ("Surah Al-Ma'arish") is named right for everything the SEO does with it
    text = surahs.put_right(text, surahs.wrong_names(text))
    shown = onscreen.cached(project) if shown is None else shown
    return {
        "name": reel_name(project.get("name") or ""),
        "language": tr.get("language") or project.get("language") or "en",
        "language_name": tr.get("language_name") or project.get("language_name") or "",
        "duration": round(project.get("duration") or 0),
        "text": text[:TEXT_LIMIT],
        "cut": len(text) > TEXT_LIMIT,
        "about": clean_about(project.get("about")),
        "shown": shown,
        "segments": [{"start": float(s["start"]), "end": float(s.get("end") or s["start"]), "text": s["text"]}
                     for s in segs if (s.get("text") or "").strip()],
        "chapters": chapter_slots(segs, project.get("duration") or 0, shown_lines(shown, text)),
    }


def shown_lines(shown: list[dict], text: str = "") -> list[dict]:
    """The distinct lines on screen, each when it first shows: [{at, text}]. Without those that only caption what is
    said (`text`), except a short one beside something that isn't said (the "Lord" under "rabb" is its meaning).
    Without vowel marks: the reader gets them wrong, so a verse is read twice in two spellings."""
    said, out, keys = _squash(unmarked(text)), [], []
    for f in shown or []:
        lines = [unmarked(line) for line in f["lines"]]
        beside = any(_squash(line) not in said for line in lines)
        for line in lines:
            key = _squash(line)
            near = not key.isascii() and any(SequenceMatcher(None, key, k).ratio() >= 0.8 for k in keys)
            caption = key in said and not (beside and len(line.split()) <= 3)
            if key and key not in keys and not caption and not near:
                keys.append(key)
                out.append({"at": f["at"], "text": line})
    return out


# "Al-Fatihah 1:2" on screen is a verse of the Quran, though no word of it says so. The surahs whose name has no
# article are listed; a prayer followed by a time ("Fajr 5:30") is not a verse.
VERSE = re.compile(r"\b((?:A[ndrstz]h?-|Al[-\s])[A-Z'][\w']+|Quran|Qur'an|Ya-?\s?[Ss]in|Ta-?\s?[Hh]a|Maryam|Yusuf|Yunus|Hud|Ibrahim"
                   r"|Luqman|Saba|Fatir|Ghafir|Muhammad|Qaf|Nuh|Abasa|Quraysh|Quraish)\s+\(?(\d{1,3}):\d{1,3}\b")


def verses(text: str) -> list[str]:
    """The surahs named by a verse reference in the text: "Al-Fatihah 1:2" -> ["Al-Fatihah"]."""
    return list(dict.fromkeys(m.group(1) for m in VERSE.finditer(text)
                              if 24 <= int(m.group(2)) <= 114  # can't be a time of day
                              or 1 <= int(m.group(2)) < 24 and not _words(m.group(1)) & OCCASION.keys()))


SURAH_NAME = re.compile(r"\bsura[ht]?\s+((?:a[ndlrstz]h?[-\s])?[^\W\d_][\w']+)", re.IGNORECASE)


def surahs_named(b: dict) -> list[str]:
    """The surahs the note or the screen names: "Surah Fatiha", "Al-Fatihah 1:2"."""
    return [*SURAH_NAME.findall(b.get("about") or ""), *verses(supported_text(b))]


SURAH_VERSES = 3  # this many verses of one surah on screen: the video is about the surah, not only quoting it


def surah_taught(b: dict) -> str:
    """The surah whose verses the video goes through ("Al-Fatihah" for 1:2, 1:3, 1:4 and 1:5), or ""."""
    seen = {m.group(0): m.group(1) for f in b.get("shown") or [] for ln in f["lines"] for m in VERSE.finditer(ln)
            if verses(m.group(0))}
    name, count = next(iter(Counter(seen.values()).most_common(1)), ("", 0))
    return name if count >= SURAH_VERSES else ""


def supported_text(b: dict) -> str:
    """All that says what the video is about: the narration, the creator's note and the text on screen."""
    extra = " ".join([b.get("about") or "", *(ln for f in b.get("shown") or [] for ln in f["lines"])])
    return " ".join(x for x in (b.get("text") or "", extra, "Surah Quran ayah verse" if verses(extra) else "") if x)


# ---------- chapters (timestamps in the description) ----------

def stamp(seconds: float) -> str:
    """YouTube's timestamp: 0:00, 1:05, 1:02:03."""
    s = int(seconds)
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def mostly_in(s0: float, s1: float, a: float, b: float) -> bool:
    """Is a sentence (s0-s1) heard in the part a-b? At least half of it, or 3 seconds of a long one: one that only
    begins there belongs to the next part ("It means we worship" at 0:26 named the chapter that ends at 0:27)."""
    s1 = max(s1, s0 + 0.1)
    heard = min(s1, b) - max(s0, a)
    return heard > 0 and (heard >= (s1 - s0) / 2 or heard >= 3)


def chapter_slots(segments: list[dict], duration: float, shown: list[dict] | None = None) -> list[dict]:
    """Where the chapters start: near even spacing, each at least CHAPTER_MIN seconds, the first at 0:00. A chapter
    starts with a sentence when one starts within a few seconds; otherwise at the even spot (a 30 s reel can only
    cut at 0:10 and 0:20). -> [{start, end, text, opens, shown}] (3-6), or [] when the reel is too short for YouTube
    chapters. `shown`: the lines on screen (shown_lines)."""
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
            return [{"start": a, "end": round(b, 1),
                     "text": " ".join(t for s0, s1, t in spans if mostly_in(s0, s1, a, b))[:400],
                     "shown": " | ".join(x["text"] for x in shown or [] if a <= x["at"] < b - CUT_EDGE)[:200],
                     # the sentence that starts in it (within a second of its start counts), for a name in its words
                     "opens": next((t for s0, _, t in spans if a - 1 <= s0 < b), "")}
                    for a, b in zip(cuts, ends, strict=True)]
        k -= 1
    return []


# Words a chapter name can't end on: what is left when a sentence is cut, not a name ("… taught us to", "… أول جمعة من").
DANGLING = frozenset(re.split(r"\s+", """
    a an the and or but so to of in on at for from with by as that this these is are was were be we us you your our i my
    me he his she her it its they them who which when than then if not
    و ف في من على إلى الى أن وأن ان عن مع ثم أو او لكل كل التي الذي هذه هذا ما لا لم قد يا بين عند حتى إلا بعد قبل
    إن إني اني""".strip()))


HASHTAG_SKIP = DANGLING | {"after", "before", "how", "what", "why", "during", "about"}  # not topics on their own


def chapter_title(t: str) -> str:
    """A short chapter name: at most 6 words and 50 characters, cut between words, no trailing punctuation, not
    ending on a word that leaves it hanging."""
    every = re.sub(r"(^|\s)#\S+", " ", _plain(EMOJI.sub("", t))).split()
    words = every[:6]
    if len(every) > 6:  # cut where a clause ends when one does: "Lord, the Most Merciful — what it means"
        stop = max((i for i, w in enumerate(words) if i >= 2 and re.search(r"^[-–—]$|[.!?؟:;]$", w)), default=0)
        words = words[:stop + 1] if stop else words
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


@cache
def _chapter_stop() -> set[str]:
    """Words that say nothing about a chapter's place in the video: "When to say it", "The words of the dua"."""
    return _words(" ".join(HASHTAG_SKIP) + " say says said saying word words mean means time times day part") | FORMAT_WORDS


def _same_word(w: str, words: set[str]) -> bool:
    """Said in some form: worship / worshipped, mercy / merciful."""
    return w in words or (len(w) >= 4 and w.isascii() and any(x[:4] == w[:4] for x in words if len(x) >= 4))


def chapter_words(b: dict, starts: list[float]) -> list[set[str]]:
    """What is said and shown in each chapter. A line on screen in the last moment before a cut is not counted: it
    already belongs to what comes next."""
    ends = [*starts[1:], max(b.get("duration") or 0, starts[-1] + CHAPTER_MIN)]
    shown = [(f["at"], " ".join(f["lines"])) for f in b.get("shown") or []]
    return [_words(" ".join([*(s["text"] for s in b.get("segments") or [] if mostly_in(s["start"], s["end"], a, e)),
                             *(t for at, t in shown if a <= at < e - CUT_EDGE)])) for a, e in zip(starts, ends, strict=True)]


def said_elsewhere(title: str, i: int, parts: list[set[str]], kw: str = "") -> list[str]:
    """The words of chapter i's title that are said in another chapter and not in this one, when they outweigh those
    said in it: "Worship Means We" over the part about "Lord". [] when the title fits, or when none of its words
    are said anywhere ("When to say it" is a label, not a quote). The main phrase is about the whole video, so its
    words place nothing."""
    words = {w for w in _words(title) if len(w) > 2} - _chapter_stop() - _words(kw)
    score = [0.0] * len(parts)
    missing = []
    for w in words:
        where = [j for j, said in enumerate(parts) if _same_word(w, said)]
        for j in where:
            score[j] += 1 / len(where)
        if where and i not in where:
            missing.append(w)
    return sorted(missing) if missing and max(score) >= 2 * score[i] else []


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


def _latin(text: str) -> bool:
    return all(_script(w) in ("", "LATIN") for w in _words(text))


def _context(b: dict, writer: bool = False) -> str:
    """What the model is told besides the narration. `writer`: without the on-screen lines in Arabic or another
    script: the reader makes spelling mistakes in them, and a verse must not be misquoted in a description."""
    bits = [f"Reel name: {b['name']}" if b["name"] else "", f"Length: {b['duration']} seconds" if b["duration"] else ""]
    if b.get("about"):
        bits.append(f'The creator says this video is about: "{b["about"]}"')
    at: dict[float, list[str]] = {}
    for x in shown_lines(b.get("shown") or [], b["text"]):
        # without the verse numbers: the model put them on the wrong words ("rabb" became 1:3), and nobody types them
        line = VERSE.sub(r"Surah \1", x["text"])
        if line and (not writer or _latin(line)):
            at.setdefault(x["at"], []).append(line)
    if at:
        block = "\n".join(f"{stamp(t)} {' | '.join(texts)}" for t, texts in at.items())[:SCREEN_LIMIT]
        bits.append(f'Text shown on screen in the video (read automatically, it may have errors):\n"""{block}"""')
    if names := verses(supported_text(b)):
        bits.append(f"The screen shows verses of the Quran, from Surah {', Surah '.join(names)}.")
    if surah := surah_taught(b):
        bits.append(f"The video goes through the words of Surah {surah}: the surah is its subject, not one of its words.")
    return "\n".join(x for x in bits if x)


def _subject_known(b: dict) -> bool:
    """Is there more to go by than the narration?"""
    said = _squash(unmarked(b.get("text") or ""))
    return bool(b.get("about") or any(_squash(x["text"]) not in said for x in shown_lines(b.get("shown") or [])))


SUBJECT = """
The narration may not name its subject. The creator's note and the text on screen do, and they count as much as what
is said: plan around the subject they name (the surah, the prayer, the dua, the Arabic words). topic, primary_keyword,
entities and search_seeds name it, in the spelling people type. Keep primary_keyword short: the subject and one
thing about it (its meaning, its words, when to say it).
"""


SPELLING = """SPELLING AND MEANING: spell names and Islamic terms the way the narration spells them (awrah, tawbah,
Laylatul Qadr).{screen} Every search phrase must mean what the video means: a word with another meaning ("aura" as
energy) brings viewers who want something else."""
SPELLING_SCREEN = (" The text shown in the video is read automatically and a video's own captions are often misspelled "
                   '("aura" for "awrah"): never take a spelling from it for a word the narration says.')


def spelling_rule(b: dict) -> str:
    return SPELLING.format(screen=SPELLING_SCREEN if b.get("shown") else "")

FAITHFUL = """THE SPEAKER'S POINT: say what the speaker says, as he says it. Never reverse it, soften it, or add a
conclusion, advice or explanation of your own; if the narration doesn't say why, don't say why."""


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
Read the narration of one video and plan how people would search for it. Base everything on what is given here;
do not add facts it does not contain, and do not bring in a subject it does not mention (an illness, a
prayer time, a place, a person).

{narration}
{context}
{subject}
{spelling}
{feedback}
Answer in {lang_name}, except search phrases, which use the words people type (often English or transliterated).
- topic: what the video is about, one plain sentence.
- intent: why people watch it: learn, how_to, inspiration, reminder, story, news or entertainment.
- audience: who it is for, a short phrase.
- vibe: the mood and tone in 2-4 words (for example "calm and hopeful").
- primary_keyword: the 2-5 word phrase someone would type into YouTube search to find exactly this video.
- secondary_keywords: 4-6 related search phrases: synonyms, longer variants, other spellings or transliterations
  (fajr / fajar, dua / duaa), the question form.
- entities: up to 8 named things in the video: people, places, books, prayers, practices, and the main things it
  asks for or teaches (for example: Fajr prayer, Rasulullah ﷺ, beneficial knowledge). Not ordinary single words
  (steps, tomorrow), and nothing that is only seen in the picture.
- questions: 1-3 questions this video answers, the way a viewer would ask them.
- search_seeds: 3-4 short phrases (2-4 words) to look up in YouTube search suggestions."""


def _clean_list(items, n: int, length: int = 80) -> list[str]:
    out = []
    for x in items or []:
        x = " ".join(str(x).split())[:length].strip(" .,#")
        if x and x.lower() not in {o.lower() for o in out}:
            out.append(x)
    return out[:n]


def grounded(phrase: str, said: set[str]) -> bool:
    """Most of the phrase's Latin-script words are in the material (`said`), in some form ("healing" for "heal").
    Words in other scripts are not compared: Arabic and Urdu change a word's letters too much ("شفاء" for "تشفي")."""
    words = {w for w in _words(phrase) if len(w) > 2 and w.isascii() and w not in FORMAT_WORDS}
    if not words:
        return True
    hit = sum(w in said or any(x[:4] == w[:4] for x in said if len(x) >= 4 and len(w) >= 4) for w in words)
    return hit >= math.ceil(len(words) * 0.6)


def strategy(b: dict, lang_name: str, same_language: bool = True, feedback: str = "") -> dict:
    """The plan. `same_language`: it is written in the narration's language, so a named thing that is never said
    can be told apart and left out (a reminder about hard days got "fajr" and "mosque" as its named things).
    `feedback`: what was wrong with a first plan (checkpoint 1, plan_problems())."""
    prompt = STRATEGY_PROMPT.format(narration=_narration(b), context=_context(b), lang_name=lang_name,
                                    subject=SUBJECT if _subject_known(b) else "", spelling=spelling_rule(b),
                                    feedback=f"A first plan had these problems; avoid them:\n{feedback}\n" if feedback else "")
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
    if not MARKS.search(b["text"]):  # the transcript has no vowel marks: nobody searches with the model's guesses
        s = {k: [unmarked(x) for x in v] if isinstance(v, list) else unmarked(v) for k, v in s.items()}
    for key in ("primary_keyword", "secondary_keywords", "search_seeds", "entities"):  # no word in a third script
        s[key] = ([x for x in (own_letters(t, lang_name).strip() for t in s[key]) if x] if isinstance(s[key], list)
                  else own_letters(s[key], lang_name).strip())
    if same_language:
        said = _words(supported_text(b))
        unsaid = [e for e in s["entities"] if not grounded(e, said)]
        if unsaid:
            log.info("SEO plan: named things the video never mentions were left out: %s", unsaid)
            s["entities"] = [e for e in s["entities"] if e not in unsaid]
    if surah := surah_taught(b):  # what people type about a surah is looked up, whatever the model proposes
        s["search_seeds"] = _clean_list([f"surah {surah} meaning".lower(), *s["search_seeds"]], 4, 50)
    if not s["primary_keyword"]:
        s["primary_keyword"] = (s["secondary_keywords"] or [b["name"]])[0]
    known = topic_words(b, s)
    for key in ("secondary_keywords", "search_seeds"):  # a phrase about something the video isn't about goes
        off = [x for x in s[key] if not on_topic(x, known) or other_language(x, b)]
        if off:
            log.info("SEO plan: %s left out as off-topic: %s", key, off)
            s[key] = [x for x in s[key] if x not in off]
    # The main phrase itself must not name an occasion the narration doesn't say ("dua after fajr" for a dua said
    # at no stated time): everything else is built on it.
    stray = {w for w in _words(s["primary_keyword"]) if w in OCCASION and w not in known}
    if stray:
        kept = " ".join(w for w in s["primary_keyword"].split() if not _words(w) & stray)
        while kept.split() and kept.split()[-1].lower() in HASHTAG_SKIP:  # "dua after fajr" -> "dua after" -> "dua"
            kept = " ".join(kept.split()[:-1])
        new = next(iter(s["secondary_keywords"]), "") or (kept if len(kept.split()) >= 2 else "")
        if new:
            log.info("SEO plan: main phrase %r names an occasion that isn't said; using %r", s["primary_keyword"], new)
            s["secondary_keywords"] = [x for x in s["secondary_keywords"] if x != new]
            s["primary_keyword"] = new
    return s


# ---------- 2. research: what people search ----------

def _suggest(query: str, youtube: bool, hl: str) -> list[str] | None:
    """What the search box suggests for the query: [] when it suggests nothing, None when it couldn't be asked."""
    params = {"client": "firefox", "hl": hl, "q": query}
    if youtube:
        params["ds"] = "yt"
    try:
        with httpx.Client(timeout=6, headers={"User-Agent": "Mozilla/5.0"}) as client:
            res = client.get(SUGGEST_URL, params=params)
        if res.status_code != 200:
            return None
        data = res.json()
        return [str(x) for x in data[1]][:10] if isinstance(data, list) and len(data) > 1 else []
    except (httpx.HTTPError, ValueError, IndexError):
        return None


WORD = re.compile(r"[^\W_]+", re.UNICODE)
MARKS = re.compile("[\u064B-\u0652\u0670\u0640]")  # Arabic vowel marks (tashkeel) and the stretching line


def unmarked(text: str) -> str:
    return MARKS.sub("", text).replace("ٱ", "ا")  # and the Quran's joining alef, which nobody types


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
    return {_norm(w) for w in WORD.findall(unmarked(text.lower()))}  # "يُقال" and "يقال" are one word


YEAR = re.compile(r"(19|20)\d\d")

# Words a search may add without changing what it is about (a language, a format).
FORMAT_WORDS = _words("english arabic bangla bengali urdu hindi indonesian malay turkish french spanish translation "
                      "meaning full short shorts status video benefits benefit with and the for of in "
                      "how what why when which best daily").union(_words(" ".join(LANGUAGES.values())))


# Words that name one occasion among several: a month, a prayer, a weekday, a feast. Each group is one of them in its
# spellings and scripts. A video is about one only when the narration says it: the model's plan can't add it, however
# often it repeats it ("… in Ramadan" on a reel about Muharram, "isha prayer dua" on a dua after Fajr). The same goes
# for a word that turns a phrase into a search for something else (a song's lyrics, a film's trailer).
OCCASIONS = [_words(x) for x in (
    "muharram moharram muharam محرم", "rajab رجب", "shaban shaaban شعبان", "ramadan ramadhan ramzan ramazan رمضان",
    "shawwal شوال", "hajj haj حج", "umrah umra عمرة", "eid عيد", "ashura عاشوراء", "arafah arafat عرفة",
    "fajr fajar subh الفجر الصبح", "dhuhr zuhr zohar الظهر", "asr العصر", "maghrib المغرب", "isha esha العشاء",
    "tahajjud التهجد", "witr الوتر", "jumuah jummah jumma juma friday الجمعة", "monday الاثنين", "tuesday الثلاثاء",
    "wednesday الأربعاء", "thursday الخميس", "saturday السبت", "sunday الأحد",
    # and words that make it a search for another kind of thing: "good days lyrics" is a song, not this reminder
    "lyrics lyric", "song", "audio", "movie", "trailer", "episode", "karaoke", "remix", "ringtone",
)]
OCCASION = {w: group for group in OCCASIONS for w in group}


def _script(w: str) -> str:
    """The writing system of a word: LATIN, ARABIC, BENGALI, DEVANAGARI…"""
    ch = next((c for c in w if c.isalpha()), "")
    return "" if not ch else "LATIN" if ch.isascii() else unicodedata.name(ch, "?").split()[0]


def _near(w: str, said: set[str]) -> bool:
    """The word is said in the narration, in some spelling or form: fajar / fajr, salah / salat, prayers / prayer."""
    return w in said or any(abs(len(x) - len(w)) <= 3 and SequenceMatcher(None, w, x).ratio() >= 0.8 for x in said)


# The add-ons among them (a language or a format), as opposed to joining words ("for", "the").
ADD_ONS = FORMAT_WORDS - _words("with and the for of in how what why when which best daily benefits benefit")


def _sound(w: str) -> str:
    """One form for the spellings of a transliterated word: fatihah / fatiha / faatiha, surah / sura, deen / dīn."""
    if _script(w) != "LATIN":
        return w
    w = "".join(ch for ch in unicodedata.normalize("NFKD", w) if not unicodedata.combining(ch))
    w = re.sub(r"(.)\1+", r"\1", w.replace("ee", "i").replace("oo", "u"))
    return w[:-1] if len(w) > 3 and w.endswith(("ah", "eh", "ih", "uh")) else w


# The languages a search can name, in their own and the English word: the video must be in it ("meaning in urdu").
LANGUAGE_WORDS = {code: _words(names) for code, names in {
    "en": "english", "bn": "bangla bengali বাংলা", "ar": "arabic arabi عربي العربية", "ur": "urdu اردو",
    "hi": "hindi हिंदी हिन्दी", "id": "indonesian", "ms": "malay melayu", "tr": "turkish türkçe turkce",
    "fr": "french français francais", "es": "spanish español espanol", "de": "german deutsch", "ta": "tamil",
    "te": "telugu", "ml": "malayalam", "kn": "kannada", "mr": "marathi", "gu": "gujarati", "pa": "punjabi",
    "ps": "pashto", "fa": "persian farsi فارسی", "so": "somali", "ha": "hausa", "sw": "swahili", "ne": "nepali",
    "si": "sinhala", "tl": "tagalog filipino", "zh": "chinese", "ru": "russian", "nl": "dutch", "it": "italian", "pt": "portuguese"}.items()}
URDU_LETTERS = set("ٹڈڑںے")
SCREEN_WORDS = 5  # this many Latin words on screen over an Arabic or Urdu narration: an English translation


def languages_in(b: dict) -> set[str]:
    """The languages the video is in: the one spoken, those written on screen, and those the narration, the note or
    the screen name."""
    code = b.get("language") or ""
    given = _words(supported_text(b))
    found = {code} | {c for c, names in LANGUAGE_WORDS.items() if names & given}
    screen = " ".join(ln for f in b.get("shown") or [] for ln in f["lines"])
    scripts = Counter(_script(w) for w in _words(screen))
    if scripts["ARABIC"]:
        found.add("ur" if URDU_LETTERS & set(screen) else "ar")
    found |= {c for c, script in (("bn", "BENGALI"), ("hi", "DEVANAGARI")) if scripts[script]}
    if scripts["LATIN"] >= SCREEN_WORDS and LANGUAGES.get(code) in OTHER_SCRIPT:
        found.add("en")
    return found


def other_language(phrase: str, b: dict, allowed: str = "") -> bool:
    """Does the phrase name a language the video isn't in ("prayer meaning in urdu" for an English one)? Someone
    who searches it leaves at once. `allowed`: text whose languages are fine too (what the creator asked for)."""
    if not b.get("language"):
        return False
    words, wanted = _words(phrase), _words(allowed)
    named = {c for c, names in LANGUAGE_WORDS.items() if names & words and not names & wanted}
    return bool(named - languages_in(b))


def topic_words(b: dict, s: dict, *texts: str) -> set[str]:
    """Every word the video is about: the narration, the creator's note, the text on screen, the given texts (its
    title and description), and the words of the plan that have some support. The plan is the model's own writing and it sometimes adds another occasion
    (a reel about the first Friday of Muharram got "… in Ramadan" as a related search, and Ramadan tags followed).
    So a plan word in the narration's own script counts only when it is said (in some form), is part of the main
    phrase, or comes up in two or more of the plan's phrases. Words in another script are translations or
    transliterations and can't be compared; a year counts only when it is said, and so does a month, a prayer, a
    weekday or a feast (OCCASIONS, in any of its spellings or scripts)."""
    said = _words(supported_text(b))
    scripts = {_script(w) for w in _words(b.get("text") or "")}
    phrases = [s.get("topic") or "", s.get("primary_keyword") or "", *(s.get("secondary_keywords") or []),
               *(s.get("entities") or []), *(s.get("questions") or []), *(s.get("search_seeds") or [])]
    times = Counter(w for ph in phrases for w in _words(ph))
    main = _words(s.get("primary_keyword") or "")

    def supported(w: str) -> bool:
        if YEAR.fullmatch(w):
            return w in said
        if said and w in OCCASION:
            return bool(OCCASION[w] & said) or _near(w, said)
        if not said or _script(w) not in scripts:
            return True
        return w in main or times[w] >= 2 or _near(w, said)

    return said | _words(" ".join(texts)) | {w for w in times if supported(w)}


def on_topic(phrase: str, known: set[str]) -> bool:
    """A tag or search fits when each of its real words is one the video is about: "isha prayer dua" doesn't fit
    a video about the dua after Fajr, "dua after fajr in english" does. Another spelling of a word is that word:
    "surah fatiha" fits a video about Surah Al-Fatihah."""
    words = {w for w in _words(phrase) if (len(w) > 2 or any(ch.isdigit() for ch in w)) and w not in FORMAT_WORDS}
    left = words - known  # a number counts too: "dua 10 muharram" doesn't fit a video about the first Friday
    if not left or left & OCCASION.keys():
        return not left
    return {_sound(w) for w in left} <= {_sound(w) for w in known}


SEARCH_MEANING = 3  # score a search fully about what is said gets for its meaning (closeness.py), on top of its words
TITLE_MEANING = 2   # the same for a title option


def research(s: dict, b: dict, hl: str) -> dict:
    """Search suggestions for the seeds, from YouTube and Google, ranked by how often they come up and how
    close they are to what is said: by its words, and by meaning when the meaning model can be used."""
    seeds = _clean_list([s["primary_keyword"], *s["search_seeds"]], 5, 50)

    def look_up(queries: list[str]) -> list[tuple[tuple[str, bool], list[str] | None]]:
        jobs = [(q, yt) for q in queries for yt in (True, False)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            return list(pool.map(lambda j: (j, _suggest(j[0], j[1], hl)), jobs))

    results = look_up(seeds)
    # A long phrase nobody types gets no suggestions at all ("دعاء للراحة في كل خطوات الحياة"), but its first words do
    # ("دعاء للراحة"): the search box completes what is typed, so the seed is tried again with fewer words.
    for keep in (3, 2):
        silent = [q for q in seeds if not any(items for (x, _), items in results if x == q)]
        shorter = []
        for q in silent:
            words = q.split()[:keep] if len(q.split()) > keep else []
            while words and words[-1].lower() in DANGLING:  # "دعاء في" -> "دعاء": too little to ask
                words.pop()
            if len(words) >= 2:
                shorter.append(" ".join(words))
        shorter = [q for q in _clean_list(shorter, 5, 50) if q not in seeds]
        if not shorter:
            continue
        results += look_up(shorter)
        seeds += shorter
    found: dict[str, dict] = {}
    for (_, yt), items in results:
        for text in items or []:
            key = " ".join(text.lower().split())
            f = found.setdefault(key, {"text": key, "youtube": False, "google": False, "hits": 0})
            f["youtube"] |= yt
            f["google"] |= not yt
            f["hits"] += 1
    spoken = topic_words(b, s)
    sounds = {_sound(w) for w in spoken}
    near = closeness.to_said(b, [f["text"] for f in found.values()]) or [None] * len(found)
    for f, n in zip(found.values(), near, strict=True):
        w = _words(f["text"])
        f["fit"] = round(sum(x in spoken or _sound(x) in sounds for x in w) / max(1, len(w)), 2)
        f["score"] = round(f["hits"] + 2 * f["fit"] + (1 if f["youtube"] and f["google"] else 0)
                           + closeness.said_bonus(n, SEARCH_MEANING), 2)
        if n is not None:
            f["near"] = round(n, 3)  # how close in meaning to what is said
    ranked = sorted(found.values(), key=lambda f: (-f["score"], len(f["text"])))
    ok = any(items is not None for _, items in results)  # YouTube or Google answered (even with nothing)
    return {"seeds": seeds, "queries": ranked[:24], "ok": ok, "at": time.time(), "hl": hl}


def _content(phrase: str) -> set[str]:
    return {w for w in _words(phrase) if (len(w) > 2 or w.isdigit()) and w not in FORMAT_WORDS}


MEANING_GAP = 0.1  # a search this much further in meaning from what is said than the closest one is about something else
SAME_SEARCH = 0.75  # share of words two phrases have in common to count as the same search (4 of 5, 3 of 4)


def meaning_floor(r: dict | None) -> float:
    """By meaning, a search well below the closest one found is about something else, even when its words sound
    alike: "cover your aura" (spiritual energy, 0.43) in a video about the awrah, whose best search is 0.58.
    0 when nothing was measured."""
    nears = [q["near"] for q in (r or {}).get("queries") or [] if "near" in q]
    return max(nears) - MEANING_GAP if nears else 0.0


def heard_words(b: dict) -> set[str]:
    """The words said, and the creator's note: the spellings to trust."""
    return _words(" ".join([b.get("text") or "", b.get("about") or ""]))


def screen_only_words(b: dict) -> set[str]:
    """Words only the screen shows (not said in any form, not in the note). It is read automatically, and a video's own
    captions can be wrong ("COVER YOUR AURA" over a talk about the awrah)."""
    heard = heard_words(b)
    return {w for w in _words(supported_text(b)) - heard if not _near(w, heard)}


def settle_keyword(s: dict, r: dict | None, b: dict) -> dict:
    """Make the main search phrase one people really type. The model guesses it before the searches are looked up
    ("trust allah everything"); when a real search says the same thing ("trust allah for everything") that one
    becomes the main phrase, since the title, the first line, the first tag and the first hashtag are built on it.
    -> the plan with keyword_source: "search" (it is a real search), "model" (no real search matches it;
    keyword_alt is the best real search that fits the video, if any) or "unchecked" (nothing was looked up)."""
    s = {**s, "keyword_source": "unchecked", "keyword_alt": ""}
    if not r or not r.get("ok"):
        return s
    kw, known = s["primary_keyword"], topic_words(b, s)

    def content(text: str) -> set[str]:  # one form per word, whatever its spelling: fatihah / fatiha
        return {_sound(w) for w in _content(text)}

    want, given = content(kw), _words(kw) | _words(supported_text(b))
    real = [q for q in r.get("queries") or [] if 2 <= len(q["text"].split()) <= 7 and on_topic(q["text"], known)
            and not other_language(q["text"], b)]
    floor = meaning_floor(r)
    real = [q for q in real if q.get("near", 1.0) >= floor]
    screen_only = screen_only_words(b)

    def respelled(q: dict) -> int:  # a search built on a word only the screen shows ranks after one built on words said
        return len(_content(q["text"]) & screen_only)

    def close(q: dict) -> float:
        got = content(q["text"])
        return len(want & got) / len(want | got) if want and got else 0.0

    def extra(q: dict) -> int:  # add-ons that make it another search: "status", "in english", "lyrics"
        return len([w for w in _words(q["text"]) if w in ADD_ONS and w not in given])

    same = sorted((q for q in real if close(q) >= SAME_SEARCH),
                  key=lambda q: (-close(q), respelled(q), not q.get("youtube"), extra(q), -q.get("score", 0),
                                 len(q["text"])))
    # The note or a verse on screen names the subject: a real search that names it too is about the same thing in fewer
    # words ("al-fatihah meaning daily recitation" -> "al-fatihah meaning"), and better than a guess nobody types. A
    # surah's name is enough; of another subject every word counts ("first Friday of Muharram" is not any Friday).
    named = content(" ".join(surahs_named(b))) & want or content(b.get("about") or "") & want
    if not same and named:
        same = sorted((q for q in real if named <= content(q["text"]) and not extra(q) and not re.search(r"\d", q["text"])),
                      key=lambda q: (respelled(q), -q.get("near", 0.0), -close(q), -len(_words(q["text"]) & _words(kw)),
                                     not q.get("youtube"), -q.get("score", 0)))
    if same:
        best = same[0]["text"]
        if _squash(best) != _squash(kw):
            log.info("SEO main phrase: %r -> the real search %r", kw, best)
            s["secondary_keywords"] = _clean_list([kw, *s["secondary_keywords"]], 6)
            s["primary_keyword"] = best
        s["keyword_source"] = "search"
        return s
    fits = sorted((q for q in real if q.get("fit", 0) >= 0.67 and not extra(q)),  # the most specific one first:
                  key=lambda q: (respelled(q), not q.get("youtube"), -len(_content(q["text"])), -q.get("score", 0), len(q["text"])))
    s["keyword_source"] = "model"
    s["keyword_alt"] = fits[0]["text"] if fits else ""
    return s


# ---------- 3. writing ----------

RULES = {
    "title": """TITLE rules:
- Up to 70 characters (never over 100). Put the main search phrase, or a close real search from the list, in the
  first 40 characters. Use its words so the title reads as natural English: add small words or change the word
  order where a search phrase doesn't read well ("cover your awrah islam" -> "Covering Your Awrah in Islam").
- Specific and true to the narration; it should make the viewer feel the vibe ({vibe}) and want to watch.
- Capitalised like a headline (Dua After Fajr Prayer for Knowledge), not all lowercase.
- No hashtags, no emojis, no clickbait the video does not deliver, no hype words (powerful, amazing, must watch),
  no words in ALL CAPS except short acronyms.
- Give 3 different options: one keyword-first, one emotional or curiosity-led, one phrased as the viewer's question.""",
    "description": """DESCRIPTION rules:
- First line: one full sentence that answers the main question or states the core message directly, using the
  main search phrase (its words may be reworded to read naturally), in at most 150 characters. Never the search
  phrase alone. This line shows in search results and is what AI answers quote.
- Then 2-4 short lines with the key points or a short quote from the narration, naturally using related phrases and
  named things. No keyword lists.
- Then one short line: a simple question about the viewer's own experience with this topic, that they can answer
  in a few words in a comment (for example "Which dua do you say after Fajr?").
- Put each part on its own line (use line breaks). 300-900 characters in all. Do not put hashtags or timestamps in
  the description (they are added separately).""",
    "tags": """TAGS rules:
- 8-15 tags, all together under 450 characters. The first tag is the main search phrase. Then phrases from the
  title and the description, real searches from the list that fit, named things, and above all the other spellings,
  transliterations and common misspellings people type (YouTube uses tags mostly for those). Every tag must be
  something the title, the description or the narration is about; never a tag for what is only seen in the picture.
- Lowercase, no # signs, no tags unrelated to the narration.
HASHTAGS rules:
- 3-5 hashtags, the most important first. Each is a topic people browse: one to three words taken from the title or
  the tags, joined without spaces (#dua, #fajrprayer, #duaafterfajr). Not a whole sentence joined together: nobody
  opens #duaafterfajrprayerforknowledge. No #viral, #fyp or #trending. #shorts may be one of them.""",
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
end in the middle of a sentence. Use words from the title and tags where they fit, but name only what that part itself says: people
jump to it. Not "Intro" or "Part 1".
{parts}"""

CHAPTER_PROMPT = """Name the chapters of a short video, in {lang_name}. Each part's words are below. For each part give
a label like a heading, 2-5 words, that says what it is about (for example "When to say it", "The words of the dua",
"Asking for healing"), not its first words copied. The video is about: {kw}.

{parts}

Give exactly {n} labels, in order."""


def _on_screen(slot: dict) -> str:
    return f' (on screen: {slot["shown"]})' if slot.get("shown") and _latin(slot["shown"]) else ""


def name_chapters(slots: list[dict], lang_name: str, kw: str) -> list[str]:
    """Ask again for chapter names alone (a few seconds) when the model copied the narration instead."""
    prompt = CHAPTER_PROMPT.format(lang_name=lang_name, kw=kw, n=len(slots), parts="\n".join(
        f'{i}. "{c["text"]}"{_on_screen(c)}' for i, c in enumerate(slots, 1)))
    schema = {"type": "object", "properties": {"chapters": {"type": "array", "items": {"type": "string"}}},
              "required": ["chapters"]}
    try:
        return [str(x) for x in _ask(prompt, schema, temperature=0.4, num_predict=200).get("chapters") or []]
    except AnalysisError:
        return []


OTHER_SCRIPT = {"Arabic", "Urdu", "Bangla", "Hindi"}  # LANGUAGES not written in Latin letters
SCRIPT_OF = {"Arabic": "ARABIC", "Urdu": "ARABIC", "Bangla": "BENGALI", "Hindi": "DEVANAGARI"}


def own_letters(text: str, lang_name: str) -> str:
    """The text without words in a third script: the model sometimes drops a Hindi word into Urdu ("دلوں کو سکون
    دुआ"). In Arabic, Urdu, Bangla and Hindi a word must be in that language's letters or in Latin ones (a name, a
    transliteration); other languages are left as they are."""
    script = SCRIPT_OF.get(lang_name)
    if not script:
        return text
    keep = [w for w in text.split(" ") if all(_script(ch) in ("", "LATIN", script) for ch in w)]
    return " ".join(keep)


def wrong_script(title: str, lang_name: str) -> bool:
    """A chapter name in English where the description is Arabic, Urdu, Bangla or Hindi."""
    letters = [ch for ch in title if ch.isalpha()]
    return lang_name in OTHER_SCRIPT and bool(letters) and all(ch.isascii() for ch in letters)


def chapter_names(slots: list[dict], titles: list[str], lang_name: str, kw: str, b: dict | None = None) -> list[str]:
    """Good chapter names for the slots: the model's, with any that are empty, copied narration, in the wrong
    language or (`b` given) misspelled or about what another part says asked again. One that is still wrong
    becomes the opening words of that part, taken from the transcript; if that isn't possible it is left empty, so
    no chapters are written (with_chapters needs them all): none is better than English lines or a misspelled dua
    in an Arabic description."""
    heard = chapter_words(b, [c["start"] for c in slots]) if b and slots else []

    def wrong(t: str, i: int) -> bool:
        return wrong_script(t, lang_name) or (b is not None and not typed_right(t, b, lang_name, kw)) or \
            bool(heard and said_elsewhere(t, i, heard, kw))

    titles = [chapter_title(t) for t in titles][:len(slots)]
    titles += [""] * (len(slots) - len(titles))
    bad = [i for i, (t, c) in enumerate(zip(titles, slots, strict=True)) 
           if not t or quoted(t, c["text"]) or wrong(t, i)]
    if bad:
        again = [chapter_title(unmarked(t)) for t in name_chapters(slots, lang_name, kw)]
        for i in bad:
            if i < len(again) and again[i] and not quoted(again[i], slots[i]["text"]) and not wrong(again[i], i):
                titles[i] = again[i]
        log.info("chapter names asked again: %d of %d were empty, copied, misspelled, misplaced or in the wrong language",
                 len(bad), len(slots))
    for i, t in enumerate(titles):
        if wrong(t, i):
            opening = chapter_title(slots[i].get("opens") or "")
            titles[i] = opening if opening and opening not in titles else ""
    return titles

WRITE_PROMPT = """You write YouTube SEO for a short vertical video. Everything must come from what is given here: what
is said in it, and what the creator's note and the text on screen say when there are any.

{narration}
{context}

The plan:
{plan}

What people search right now (YouTube and Google suggestions, best fits first):
{searches}{alt}

Write in {lang_name}. Tags may mix {lang_name} and the English or transliterated words people search with.

{style}

{spelling}

{faithful}

{connected}

{rules}{extra}"""


def _plan_text(s: dict) -> str:
    return json.dumps({k: s[k] for k in ("topic", "intent", "audience", "vibe", "primary_keyword",
                                         "secondary_keywords", "entities", "questions")},
                      ensure_ascii=False, indent=1)


def _searches_text(r: dict | None, known: set[str], b: dict) -> str:
    """The real searches the writer may use: only those about this video (not another prayer, month or person) and
    in its language."""
    floor = meaning_floor(r)
    qs = [q["text"] for q in (r or {}).get("queries") or []
          if q.get("fit", 0) >= 0.34 and on_topic(q["text"], known) and not other_language(q["text"], b)
          and q.get("near", 1.0) >= floor]
    return "\n".join(f"- {q}" for q in qs[:15]) if qs else "(none that fit)" if r else "(not looked up)"


QUOTE_MAX = 900  # a narration up to this long is quoted whole in the description


def own_script(b: dict, lang_name: str) -> bool:
    """Written in the narration's language, and that language isn't in Latin letters: the model is typing Arabic,
    Urdu, Bangla or Hindi that the transcript already has, and it makes spelling mistakes when it does."""
    return LANGUAGES.get(b.get("language") or "") == lang_name and lang_name in OTHER_SCRIPT


def typed_right(text: str, b: dict, lang_name: str, *allowed: str) -> bool:
    """For a short text the model typed (a chapter name, a thumbnail text): is every word of it one the narration
    (or the allowed texts) has? "وستجابة لكل دعاء" for "واستجابة لكل دعاء" is not. Always yes for Latin-script
    languages and for translations, where there is nothing to compare with."""
    if not own_script(b, lang_name):
        return True
    return {w for w in _words(text) if not w.isascii()} <= _words(" ".join([b.get("text") or "", b.get("about") or "", *allowed]))


def quotes_narration(b: dict, lang_name: str, instruction: str) -> bool:
    """Should the description carry the narration's own words instead of the model's retelling? Yes when it is
    written in the narration's language, that language isn't in Latin letters, and the narration is short. The
    model (a small one) makes mistakes when it types Arabic again: in tests it turned "تشرح صدورنا" into "تشرف
    صدورنا", "تشير صدورنا" and "صدرانا", and added vowel marks that were wrong. A dua must not be misquoted, and
    people search for its words, so the transcript is used as it is. Not when the creator asked for something else."""
    return own_script(b, lang_name) and not instruction and 0 < len(b.get("text") or "") <= QUOTE_MAX


def retells(line: str, narration: str) -> bool:
    """A long line made of the narration's own words: the model typing the narration out again."""
    words = _words(line)
    return len(line.split()) >= 8 and len(words & _words(narration)) / max(1, len(words)) >= 0.8


def quoted_description(desc: str, b: dict, kw: str = "") -> str:
    """The model's first line (the answer, with the main phrase), the narration as it was said, and the model's
    closing question. When the model's first line was only the narration typed again, the main phrase stands
    in for it, so the description still opens with what people search."""
    lines = [ln.strip() for ln in desc.split("\n") if ln.strip() and not TIMESTAMP_LINE.match(ln)]
    first = SENTENCE_END.split(lines[0])[0] if lines else ""
    if ":" in first and _squash(first.split(":", 1)[1]) in _squash(b["text"]):  # "…: <the opening words again>"
        first = first.split(":", 1)[0].strip() + "."
    if retells(first, b["text"]):  # the narration typed out again as the "first line": it follows anyway
        first = ""
    first = first or kw
    ask = next((ln for ln in reversed(lines[1:]) if re.search(r"[?؟]\s*$", ln)), "")
    ask = SENTENCE_END.split(ask)[-1] if ask else ""
    return "\n\n".join(x for x in (first, b["text"], ask) if x)


def same_title(a: str, b: str) -> bool:
    """Two titles that would compete for the same search: the same words, or nearly."""
    wa, wb = _content(a), _content(b)
    return _squash(a) == _squash(b) or (bool(wa) and bool(wb) and len(wa & wb) / len(wa | wb) >= 0.8)


def shorten_title(t: str) -> str:
    """A title that reads in full (TITLE_GOOD characters): its part before a colon or dash when that is a title on
    its own, else its whole words up to the limit, not ending on a word that leaves it hanging."""
    for sep in (": ", " — ", " – ", " - ", " | "):
        head = t.split(sep)[0].strip()
        if 20 <= len(head) <= TITLE_GOOD:
            return head
    words = t[:TITLE_GOOD + 1].split(" ")[:-1]
    while words and words[-1].strip(" .,:;!?-–—،؛").lower() in HASHTAG_SKIP | {"when", "while", "because"}:
        words.pop()
    return " ".join(words).strip(" .,:;!?-–—،؛")


def rank_titles(titles: list[str], s: dict, r: dict | None, taken: list[str], b: dict | None = None) -> list[str]:
    """The title options, best first: the one used is the one that meets the rules, not the one written first.
    Main phrase early, a length that shows in full, no hype words, a real search in it, not another reel's title.
    With the brief `b` and the meaning model, also: closest in meaning to what is said, and not another reel's
    title in other words."""
    kw = s.get("primary_keyword") or ""
    searches = [q["text"] for q in (r or {}).get("queries") or [] if q.get("fit", 0) >= 0.5]
    near = dict(zip(titles, closeness.to_said(b, titles) or [], strict=False)) if b and len(titles) > 1 else {}
    twin = dict(zip(titles, closeness.twins(titles, taken) or [], strict=False)) if near and taken else {}

    def score(t: str) -> float:
        n = closeness.said_bonus(near.get(t), TITLE_MEANING) - (4 if twin.get(t) else 0)
        n += 3 if kw and _has_phrase(t[:TITLE_FRONT + 10], kw) else 1 if kw and _has_phrase(t, kw) else 0
        n += 2 if 20 <= len(t) <= TITLE_GOOD else 0
        n += 1 if any(_has_phrase(t, q) for q in searches) else 0
        n -= 3 if slop_found(t) else 0
        n -= 4 if any(same_title(t, x) for x in taken) else 0
        return n

    return sorted(titles, key=lambda t: -score(t))  # equal scores keep the order they were written in


def write(b: dict, s: dict, r: dict | None, lang_name: str, parts: list[str], current: dict | None = None,
          instruction: str = "", taken: list[str] | None = None, *, by_creator: bool = True) -> dict:
    """Write the given parts ("title", "description", "tags"). `current` is what the reel has now: when a part
    is written again it must differ from it. `taken`: titles of the channel's other reels, not to be repeated.
    `by_creator`: the instruction is the creator's own wish (not the repair pass asking for a rule to be met)."""
    extra = ""
    taken = taken or []
    if taken and "title" in parts:
        extra += ("\n\nTitles your other videos already have (do not reuse one; take another angle or other words):\n"
                  + "\n".join(f"- {t}" for t in taken[:10]))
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
            f'{i}. {stamp(c["start"])}-{stamp(c["end"])}: "{c["text"]}"{_on_screen(c)}' for i, c in enumerate(slots, 1)))
    known = topic_words(b, s)
    alt = s.get("keyword_alt") or ""
    prompt = WRITE_PROMPT.format(narration=_narration(b), context=_context(b, writer=True), plan=_plan_text(s),
                                 searches=_searches_text(r, known, b), lang_name=lang_name, rules=rules, extra=extra,
                                 alt=f'\nA real search that fits this video: "{alt}". Use its words in the title '
                                     "or in the first line of the description." if alt else "",
                                 connected=CONNECTED.format(kw=s.get("primary_keyword") or ""),
                                 spelling=spelling_rule(b), faithful=FAITHFUL,
                                 style=STYLE.format(slop=SLOP_EXAMPLES, lang_name=lang_name))
    raw = _ask(prompt, schema, temperature=0.55 if len(parts) == 3 else 0.8, num_predict=1600)
    out = clean_parts(raw, english=lang_name == "English")
    plain = not MARKS.search(b["text"])  # the transcript has no vowel marks: any the model adds are guesses
    if plain:  # and nobody types them into a search box
        out = {k: [unmarked(x) for x in v] if isinstance(v, list) else unmarked(v) for k, v in out.items()}
        raw = {**raw, "chapters": [unmarked(str(x)) for x in raw.get("chapters") or []]}
    for key in ("titles", "tags", "hashtags"):  # no word in a third script (Hindi letters in an Urdu title)
        if key in out:
            out[key] = [x for x in dict.fromkeys(own_letters(t, lang_name).strip(" -–—:|") for t in out[key]) if x]
    if out.get("titles") and all(len(t) > TITLE_GOOD for t in out["titles"]):  # every option is cut off on screen
        short = shorten_title(out["titles"][0])
        out["titles"] = [short, *out["titles"]] if len(short) >= 20 else out["titles"]
    if out.get("titles"):
        out["titles"] = rank_titles(list(dict.fromkeys(out["titles"])), s, r, taken, b)
    if out.get("description") and quotes_narration(b, lang_name, instruction if by_creator else ""):
        out["description"] = quoted_description(out["description"], b, s.get("primary_keyword") or "")
    if "description" in out:
        names = (chapter_names(slots, raw.get("chapters") or [], lang_name, s.get("primary_keyword") or "", b)
                 if slots else [])
        out["description"] = with_chapters(out["description"], slots, names)[:DESC_MAX]
    if "tags" in out:  # drop tags about something else (another prayer, month or person)
        cur = current or {}
        fits = topic_words(b, s, (out.get("titles") or [cur.get("title") or ""])[0],  # the title used, as checks() does
                           out.get("description") or cur.get("description") or "")
        dropped = [t for t in out["tags"] if not on_topic(t, fits) or other_language(t, b, instruction)]
        if dropped:
            log.info("SEO tags left out as off-topic: %s", dropped)
        # a one-word tag only when it is a word people search with (in the main phrase or a real search):
        # "dua", "fajr" stay, "steps" or "tomorrow" don't
        searched = _words(" ".join([s.get("primary_keyword") or "", *[q["text"] for q in (r or {}).get("queries") or []]]))
        out["tags"] = [t for t in out["tags"] if t not in dropped and (len(t.split()) > 1 or _words(t) <= searched)]
    return connect(out, s)


def connect(out: dict, s: dict) -> dict:
    """Tie the parts together where the model didn't: the main search phrase is the first tag, and (when it is
    short enough to be a topic) its hashtag leads the hashtags."""
    kw = " ".join(str(s.get("primary_keyword") or "").lower().split())
    if kw and "tags" in out:
        tags = [t for t in out["tags"] if t != kw]
        out["tags"] = clean_tags([kw, *tags])
    if "hashtags" in out:
        # a hashtag is a topic page: a phrase of 4 or more words joined together leads to an empty one
        phrases = [kw, *(out.get("tags") or []), *(out.get("titles") or [])]
        too_long = {_squash(x) for x in phrases if len(x.split()) > HASHTAG_WORDS}
        # nor one made of a search with an add-on ("good days video", "dua in english"): that is not a topic
        add_on = {_squash(x) for x in phrases if _words(x) & ADD_ONS}
        out["hashtags"] = [h for h in out["hashtags"] if _squash(h) not in too_long | add_on]
        tag = re.sub(r"[\W_]", "", kw)
        if tag and len(kw.split()) <= HASHTAG_WORDS and not any(h.lower() == tag.lower() for h in out["hashtags"]):
            out["hashtags"] = clean_hashtags([tag, *out["hashtags"]])
        # each hashtag repeats words of the title, description or tags; else take the short tags'
        text = _squash(" ".join([*(out.get("titles") or []), out.get("description") or "", *(out.get("tags") or [])]))
        keep = [h for h in out["hashtags"] if h.lower() == "shorts" or _squash(h) in text]
        # too few: short tags, then the plan's named things and phrases that the text uses, then the main
        # phrase's own words (#dua, #fajr)
        more = [*(out.get("tags") or []), *(s.get("entities") or []), s.get("keyword_alt") or "",
                *(s.get("secondary_keywords") or [])]
        more = [x for x in more if x and len(x.split()) <= HASHTAG_WORDS and _squash(x) in text and not _words(x) & ADD_ONS]
        for x in [*more, *[w for w in kw.split() if len(w) > 3 and w.lower() not in HASHTAG_SKIP]]:
            if len(clean_hashtags(keep)) >= HASHTAGS[0]:
                break
            keep.append(re.sub(r"[\W_]", "", x))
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
    r"(?:the|this|in the|as stated in the) narration", r"the transcript",  # the prompt's words: viewers just watch
]
SLOP_RE = re.compile(r"\b(?:" + "|".join(SLOP) + r")\b", re.IGNORECASE)
SLOP_EXAMPLES = ", ".join(f'"{x}"' for x in ("perfect for", "journey", "unlock", "dive into", "powerful",
                                               "life-changing", "seekers", "heartfelt", "in this video", "this is it"))
# pictographs and symbols, not letters: ﷺ and other Arabic ligatures stay
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF\uFE0F\u200D\u20E3]")


def slop_found(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0).lower() for m in SLOP_RE.finditer(text or "")))


LIST_SPLIT = re.compile(r"[.,،;|•·/]+\s*")


def keyword_list(line: str) -> bool:
    """A line that is a list of keywords, not a sentence: 4 or more pieces, nearly all of one or two words
    (Latin script only)."""
    letters = [ch for ch in line if ch.isalpha()]
    if not letters or sum(ch.isascii() for ch in letters) / len(letters) < 0.8:
        return False  # in Arabic, Urdu or Bangla a one-word clause can be a whole sentence of a dua
    items = [x for x in LIST_SPLIT.split(line) if x.strip()]
    return len(items) >= 4 and sum(len(x.split()) <= 2 for x in items) / len(items) >= 0.8


def deslop(text: str, keep_first: bool = True) -> str:
    """Take filler out of a description: emojis go; a sentence that is only filler (hype words, generic calls,
    "This is it.") goes, except in the first line, which is the answer; a sentence said twice goes; a line that
    is a list of keywords goes."""
    out_lines, seen = [], set()
    for i, line in enumerate((text or "").split("\n")):
        line = re.sub(r"\s+([.,!?؟،;:])", r"\1", " ".join(EMOJI.sub("", line).split()))
        if TIMESTAMP_LINE.match(line) or (i == 0 and keep_first):
            seen.update(_squash(x) for x in SENTENCE_END.split(line))
            out_lines.append(line)
            continue
        if keyword_list(line):  # "Allah Almighty. Mosque. Sunrise. Storm. Fajr. Dua."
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
    # a sentence that says again what was said above it goes: a long one that is mostly those words (the narration
    # pasted a second time), or a short one with nothing new ("Allah opens doors after hard days. Allah opens doors
    # after suffering."). The first line and the closing question stay.
    above: set[str] = set()
    for i, line in enumerate(out_lines):
        if TIMESTAMP_LINE.match(line):
            continue
        if i == 0:
            above |= _words(line)
            continue
        kept = []
        for sent in SENTENCE_END.split(line):
            words = _words(sent)
            n = len(sent.split())
            again = len(words & above) / len(words) if words else 0
            asks = bool(re.search(r"[?؟]\s*$", sent))
            if not asks and ((n >= 15 and again >= 0.65) or (n >= 4 and again >= 0.8)):
                continue
            kept.append(sent)
            above |= words
        out_lines[i] = " ".join(kept)
    # one closing question to answer in the comments (the last one asked), not a string of them
    asks = [(i, q) for i, line in enumerate(out_lines) if i and not TIMESTAMP_LINE.match(line)
            for q in SENTENCE_END.split(line) if re.search(r"[?؟]\s*$", q)]
    for i, q in asks[:-1]:
        out_lines[i] = " ".join(x for x in SENTENCE_END.split(out_lines[i]) if x != q)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()


SMALL_WORDS = {"a", "an", "the", "and", "or", "but", "for", "to", "of", "in", "on", "at", "by", "with", "from", "as", "is"}


def headline(t: str, english: bool = False) -> str:
    """A title in headline case, as the rules ask. English: "Good days after hard days: Allah opens doors" ->
    "Good Days After Hard Days: Allah Opens Doors" (a title already mostly capitalised stays as it is). Other
    languages write titles like sentences, so only a title with no capital at all is changed. Words with their own
    capitals (iPhone, DUA) and other scripts are not touched."""
    if not english and (re.search(r"[A-Z]", t) or not re.search(r"[a-z]", t)):
        return t
    words = t.split(" ")
    first = [i for i, w in enumerate(words) if w[:1].isascii() and w[:1].isalpha()
             and (i == 0 or words[i - 1].endswith((":", "?", "!", "—", "-")) or w.lower() not in SMALL_WORDS)]
    if not first or sum(words[i][:1].isupper() for i in first) / len(first) >= 0.6:
        return t
    return " ".join(w[:1].upper() + w[1:] if i in first else w for i, w in enumerate(words))


def clean_title(t: str, english: bool = False) -> str:
    t = re.sub(r"(^|\s)#[^\s#]+", " ", _plain(t)).strip(" \"'“”")
    t = re.sub(r"[<>]", "", t)  # YouTube refuses these
    return headline(" ".join(t.split())[:TITLE_MAX], english)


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


SENTENCE_END = re.compile(r"(?<=[.!?؟।۔])\s+")  # also the Hindi / Bangla danda and the Urdu full stop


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


def clean_parts(raw: dict, english: bool = False) -> dict:
    out = {}
    if "titles" in raw:
        titles = [t for t in dict.fromkeys(clean_title(EMOJI.sub("", x), english) for x in raw.get("titles") or []) if t][:3]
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


# How much a check counts in the score (1 when not listed). The main phrase being a real search outweighs all the
# others together: a tidy title, description and tags built on a phrase nobody types still reach nobody.
WEIGHTS = {"spelling": 2, "faithful": 2, "kw_real": 25, "title_kw": 3, "title_unique": 2, "desc_first": 2, "searches": 2, "connected": 2,
           "tags_fit": 2, "tags_language": 2, "chapters_match": 2}
KEY_WEIGHT = 10  # a failed check this heavy makes the whole result weak


def score(items: list[dict]) -> int:
    """The checklist as 0-100, each check by its weight."""
    total = sum(c["weight"] for c in items)
    return round(100 * sum(c["weight"] for c in items if c["ok"]) / total) if total else 0


def chapters_match_check(desc: str, b: dict, kw: str) -> dict | None:
    """Is each chapter named after what is said from its time on? None when there is nothing to compare."""
    ch = parse_chapters(desc)
    if len(ch) < 2 or not b.get("segments") or any(y["start"] <= x["start"] for x, y in pairwise(ch)):
        return None
    heard = chapter_words(b, [c["start"] for c in ch])
    problems = []
    for i, c in enumerate(ch):
        if missing := said_elsewhere(c["title"], i, heard, kw):
            at = next((x["start"] for x in b["segments"] if any(_same_word(w, _words(x["text"])) for w in missing)), None)
            here = next((x["text"] for x in b["segments"] if x["start"] >= c["start"] - 1), "")
            problems.append(f"{stamp(c['start'])} “{c['title']}”"
                            + (f" is about what is said at {stamp(at)}" if at is not None else " is shown at another time")
                            + (f"; there the video says “{' '.join(here.split()[:8])}”" if here else ""))
    return {"id": "chapters_match", "ok": not problems, "label": "Chapter titles match what is said then",
            "tip": ". ".join(problems) + "." if problems else "No chapter is named after another part of the video."}


def checks(seo: dict, duration: float | None = None, others: list[str] | None = None,
           narration: str = "", b: dict | None = None) -> list[dict]:
    """The checklist, each with its `weight` in the score. `others`: the titles of the channel's other reels (a
    repeated title competes with itself). `narration`: what is said, so a tag is judged against it the same way as
    when it was written; `b`, the reel's brief, also gives the note, the text on screen and when things are said."""
    b = b or {"text": narration}
    narration = b.get("text") or ""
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
        {"id": "desc_first", "ok": bool(kw) and _has_phrase(first[:200], kw) and len(first) <= 200
         and (len(_content(first) - _content(kw)) >= 2  # a sentence, not the search phrase on its own, unless the
              or bool(narration and narration in desc)),  # narration follows quoted whole (quoted_description())
         "label": "Description opens with the answer",
         "tip": "The first line uses the main phrase and says what the video gives, as a sentence, not the phrase alone."},
        # a short narration quoted whole is complete as it is: there is nothing more to say without inventing it
        {"id": "desc_len", "ok": 150 <= len(desc) <= 1500 or bool(narration and narration in desc and len(desc) <= 1500),
         "label": f"Description is {len(desc)} characters", "tip": "150-1,500 is enough for a short video."},
        {"id": "tags", "ok": TAGS_FEW <= len(tags) and tags_length(tags) <= TAGS_MAX,
         "label": f"{len(tags)} tags, {tags_length(tags)} of {TAGS_MAX} characters",
         "tip": "5-15 tags that fit, under 500 characters. YouTube uses tags mostly for other spellings: the title "
                "and the description matter more."},
        {"id": "hashtags", "ok": HASHTAGS[0] <= len(hashtags) <= HASHTAGS[1],
         "label": f"{len(hashtags)} hashtags", "tip": "3-5 specific hashtags; YouTube shows up to 3 of them by the title."},
    ]
    if outdated(seo):
        out.insert(0, {"id": "rules", "ok": False, "label": "Written before the latest SEO fixes",
                       "tip": "Press Write everything again: it is now checked step by step (the plan, the real "
                              "searches by meaning, the rules) and then reviewed against what is said, with "
                              "misspellings put right and anything the speaker doesn't say written again."})
    source = s.get("keyword_source")
    if kw and source in ("search", "model"):  # the searches were looked up
        alt = s.get("keyword_alt") or ""
        out.insert(2, {"id": "kw_real", "ok": source == "search", "label": "Main search phrase is one people type",
                       "tip": f"“{kw}” is among YouTube's or Google's suggestions." if source == "search"
                       else f"YouTube and Google suggest nothing for “{kw}”."
                       + (f" A real search that fits: “{alt}”." if alt else " Try other words in the title.")})
    twin = next((x for x in others or [] if title and same_title(title, x)), None)
    meant = None if twin or not title or not others else ((closeness.twins([title], others) or [None])[0])
    if others is not None and title:
        out.insert(2, {"id": "title_unique", "ok": not twin and not meant, "label": "Title differs from your other reels",
                       "tip": f"Nearly the same as “{twin}”: two videos with one title compete for the same search."
                       if twin else f"Says the same as “{meant[0]}” in other words ({meant[1]:.0%} alike in meaning): "
                       "two videos that compete for the same search." if meant else "No other reel has this title."})
    if searches:
        used = [q for q in searches if _has_phrase(title + " " + " ".join(tags), q)]
        out.append({"id": "searches", "ok": bool(used), "label": "Uses a real search people type",
                    "tip": "At least one phrase from the YouTube or Google suggestions in the title or tags."})
    out.append(chapter_check(desc, duration))
    if match := chapters_match_check(desc, b, kw):
        out.append(match)
    everything = " ".join([title, desc, *tags])
    said_as = dict(respelled_words(everything, b))  # and what the review put right, if it is back (typed by hand)
    for w, r in (s.get("review") or {}).get("spelling") or []:
        if w in _words(everything):
            said_as.setdefault(w, r)
    said_as.update({w: r for w, r in surahs.wrong_names(everything)})  # "Surah Al-Ma'arish": Al-Ma'arij
    wrong = sorted(said_as.items())
    out.append({"id": "spelling", "ok": not wrong, "label": "Words spelled as the narration says them",
                "tip": "Not spelled as said, or not a surah's name: "
                + ", ".join(f"“{w}” (said: “{r}”)" for w, r in wrong) + "." if wrong
                else "Names and terms are spelled the way they are said."})
    rv = s.get("review") or {}
    if rv.get("ok") is not None and rv.get("signature") == text_signature(seo):  # reviewed, and not edited since
        left = rv.get("unsupported") or []
        out.append({"id": "faithful", "ok": not left, "label": "Says only what the speaker says",
                    "tip": "The review found: " + "; ".join(f"“{x['text']}” ({x['said']})" for x in left) + "."
                    if left else "Reviewed against the narration: nothing added, nothing changed."})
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
    known = topic_words(b, s, title, desc)
    loose = [t for t in tags if not on_topic(t, known)]
    out.append({"id": "tags_fit", "ok": bool(tags) and not loose, "label": "Every tag is about this video",
                "tip": f"About something the video doesn't mention: {', '.join(loose[:4])}." if loose
                else "Each tag's words come from the title, the description or the plan."})
    if tags and b.get("language"):
        foreign = [t for t in tags if other_language(t, b)]
        out.append({"id": "tags_language", "ok": not foreign, "label": "No tag names a language the video isn't in",
                    "tip": f"Take out: {', '.join(foreign[:4])}. People who search that want another language."
                    if foreign else "Nobody is sent here for a language they won't hear or read."})
    joined = _squash(" ".join([title, desc, *tags]))
    off = [h for h in hashtags if h.lower() != "shorts" and _squash(h) not in joined]
    out.append({"id": "hashtags_fit", "ok": bool(hashtags) and not off, "label": "Hashtags repeat the main words",
                "tip": f"Not in the title, description or tags: {', '.join('#' + h for h in off)}." if off
                else "Each hashtag is a phrase from the title, description or tags."})
    return [{**c, "weight": WEIGHTS.get(c["id"], 1)} for c in out]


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
    b = brief(p)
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
    return thumbnail_clean(raw.get("texts") or [], b, lang_name, seo)


def thumbnail_clean(texts: list, b: dict, lang_name: str, seo: dict) -> list[str]:
    """The model's thumbnail texts, cleaned. In the narration's own non-Latin script a text is kept only when every
    word of it is in the narration, the title or the plan's phrases (the model misspells Arabic it types); the main
    search phrase and the narration's opening words are offered too, since those are spelled right. In any language
    the main search phrase fills in when the model gave fewer than two usable texts."""
    plan = seo.get("strategy") or {}
    kw = plan.get("primary_keyword") or ""
    allowed = [seo.get("title") or "", kw, *(plan.get("secondary_keywords") or [])]
    plain = not MARKS.search(b["text"])
    out: list[str] = []
    for t in texts:
        t = " ".join(EMOJI.sub("", re.sub(r"#\S+", "", _plain(t))).split()).strip(" .\"'“”")
        t = unmarked(t) if plain else t
        if t and 1 <= len(t.split()) <= 7 and t not in out and not slop_found(t) and typed_right(t, b, lang_name, *allowed):
            out.append(t[:60])
    own = own_script(b, lang_name)
    for t in (kw if 2 <= len(kw.split()) <= 5 else "", chapter_title(b["text"]) if own else ""):
        if t and t not in out and (own or len(out) < 2):  # also when the model gave nothing usable
            out.append(t[:60])
    return out[:4]


# ---------- one reel, start to finish (the SEO panel and the background "seo" job) ----------

# ---------- the creator's note ("What is this video about?") ----------

ABOUT_PROMPT = """Write the note that says what a short Islamic video is about. A YouTube SEO writer reads it to know the
video's subject, so it names the subject the way people search for it.

{context}

{narration}

Rules:
- One or two plain sentences in English, 80-300 characters.
- Start with the subject in the words people search for (for example "Covering the faults of others in Islam",
  "Tawbah after repeating a sin", "Laylatul Qadr"), then say the main point the speaker makes.
- Name the speaker only when the file name, the reel name or the text on screen names them ({speaker}).
- Name a hadith, a verse or a surah only when it is said or shown, with its reference only when that is given.
- Only what is said or shown: no advice of your own, no hype words (powerful, amazing, life-changing, journey),
  no emojis, no hashtags.
{examples}
Give 3 different notes."""

ABOUT_SCHEMA = {"type": "object", "properties": {"notes": {"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 3}},
                "required": ["notes"]}
ABOUT_EXAMPLE_MIN = 60  # characters: a shorter note of yours ("The speaker name is ...") isn't shown as an example


def file_name(p: dict) -> str:
    """The reel's source file name, as context: without its extension, [numbers] and symbols."""
    return reel_name(re.sub(r"\.(mp4|mov|m4v|mkv|webm|mp3|m4a|wav)$", "", p.get("source_name") or "", flags=re.IGNORECASE))


def about_examples(b: dict, notes: list[str]) -> list[str]:
    """Up to 2 of the creator's own notes on other reels, the closest in meaning to this one first, as examples of
    how they write it."""
    notes = [n for n in dict.fromkeys(notes) if len(n) >= ABOUT_EXAMPLE_MIN]
    return (closeness.closest(b["text"][:800], notes, 2) or notes[:2]) if notes else []


def draft_about(p: dict) -> dict:
    """Notes for "What is this video about?", written by the text model from the narration, the names and the text on
    screen (not from the note there now). The one closest in meaning to what is said comes first.
    -> {"about": the best, "options": all, best first}. Nothing is saved."""
    b = {**brief(p, onscreen.read(p)), "about": ""}
    if not b["text"]:
        raise NoTranscript("This reel has no transcript yet: the note is written from what is said.")
    fname = file_name(p)
    names = [x for x in (fname, b["name"]) if x]
    context = "\n".join([f"File name: {fname}" if fname else "", f"Reel name: {b['name']}" if b["name"] else "",
                          _context({**b, "name": ""})])
    examples = about_examples(b, store.about_notes(p["id"]))
    prompt = ABOUT_PROMPT.format(
        context=context.strip(), narration=_narration(b),
        speaker=" / ".join(names) if names else "no name is given, so name no one",
        examples=("Notes the creator wrote for other videos (match their style, not their subject):\n"
                  + "\n".join(f'- "{x}"' for x in examples) + "\n") if examples else "")
    with gpu.model_lock:
        raw = _ask(prompt, ABOUT_SCHEMA, temperature=0.7, num_predict=400)
    notes = []
    for n in raw.get("notes") or []:
        n = clean_about(EMOJI.sub("", re.sub(r"#\S+", "", _plain(str(n)))).strip(" \"'“”"))
        if len(n) >= 20 and n not in notes:
            notes.append(n)
    if not notes:
        raise AnalysisError("The model gave no usable note. Try again.")
    clean = [n for n in notes if not slop_found(n)] or notes
    near = closeness.to_said(b, clean)
    if near:
        clean = [n for _, n in sorted(zip(near, clean, strict=True), key=lambda x: -x[0])]
    return {"about": clean[0], "options": clean, "ranked": bool(near)}


class NoTranscript(ValueError):
    pass


def outdated(seo: dict | None) -> bool:
    """Was this SEO written with older rules than today's (store.SEO_RULES)? Then it may still have what later
    fixes removed, and is worth writing again."""
    return bool(seo and seo.get("title")) and ((seo.get("strategy") or {}).get("rules") or 1) < store.SEO_RULES


ASK_FIRST_LINE = ('The first line must contain "{kw}" and state the core message in under 150 characters, as one '
                  "complete sentence.")
ASK_LENGTH = ("Write 300-900 characters: the first line, then 2-4 short lines with what is said, then one question "
              "for the comments.")
REPAIRS = {  # a check that fails after writing -> the part to write once more, and what to ask for
    "title_kw": ("title", 'Every title must have "{kw}" (these words, in this order) within its first 40 characters.'),
    "title_len": ("title", "Every title must be between 20 and 70 characters."),
    "title_unique": ("title", "The titles must not repeat a title another video already has: take another angle."),
    "desc_first": ("description", ASK_FIRST_LINE),
    "desc_len": ("description", ASK_LENGTH),
}


def repair(b: dict, plan: dict, found: dict | None, lang_name: str, seo: dict, others: list[str],
           taken: list[str]) -> dict:
    """Look at the result the way the checklist does and write a failing part once more, asking for exactly what
    failed. The new part is kept only when it passes what the old one failed. One extra request per part at most,
    and only when something failed, so a good first result costs nothing."""
    duration = b.get("duration")
    kw = plan.get("primary_keyword") or ""

    def failing(x: dict) -> set[str]:
        done = checks({**x, "strategy": plan, "research": found}, duration, others, b=b)
        return {c["id"] for c in done if not c["ok"]}

    failed = failing(seo) & set(REPAIRS)
    if not kw:
        failed -= {"title_kw", "desc_first"}
    for part in ("title", "description"):
        asks = [REPAIRS[i][1].format(kw=kw) for i in sorted(failed) if REPAIRS[i][0] == part]
        if not asks:
            continue
        mine = {i for i in failed if REPAIRS[i][0] == part}
        try:
            new = write(b, plan, found, lang_name, [part], seo, " ".join(asks), taken, by_creator=False)
        except AnalysisError as e:
            log.warning("SEO repair of the %s failed: %s", part, e)
            continue
        trial = {**seo}
        if part == "title" and new.get("titles"):
            rest = [t for t in seo.get("titles") or [] if t not in new["titles"]]
            trial.update(title=new["titles"][0], titles=[*new["titles"], *rest][:12])
        elif part == "description" and new.get("description"):
            trial.update(description=new["description"])
        still = failing(trial) & mine
        log.info("SEO repair of the %s (%s): %s", part, ", ".join(sorted(mine)),
                 "kept" if not still else f"still failing {sorted(still)}, first result kept")
        if not still:
            seo = trial
    return seo


# ---------- checkpoints ----------
# The SEO is written in steps, and each step is checked before the next one builds on it:
#   1. plan      plan_problems(): the main search phrase is spelled as said and means what is said; else planned once more
#   2. searches  settle_keyword(): the main phrase becomes a real search that means the same (meaning_floor())
#   3. rules     repair(): a part that fails the checklist is written once more
#   4. review    review(): the text model reads the result against the narration: what it says that the speaker doesn't
#                (written again), words spelled unlike the narration (put right), tags about something else (dropped)
# What each step found is kept in the plan (strategy["checkpoints"], strategy["review"]) and shown with the checklist.

RESPELL_MIN = 0.6  # how alike two spellings are to be one word ("aura" / "awrah": 0.67); _near() says the same at 0.8


def respelled_words(text: str, b: dict) -> list[tuple[str, str]]:
    """(word, the narration's word) for each word of `text` that only the screen shows and that looks like a word said
    in another spelling: ("aura", "awrah"). Only Latin words of 4 letters or more: short ones look alike by chance."""
    heard = [w for w in heard_words(b) if len(w) >= 4 and w.isascii()]
    out = []
    for w in sorted(_words(text) & screen_only_words(b)):
        if len(w) < 4 or not w.isascii():
            continue
        best = max(heard, key=lambda x: SequenceMatcher(None, w, x).ratio(), default="")
        if best and best[0] == w[0] and SequenceMatcher(None, w, best).ratio() >= RESPELL_MIN:
            out.append((w, best))
    return out


def plan_problems(s: dict, b: dict) -> list[str]:
    """Checkpoint 1: what is wrong with the plan's main search phrase, everything else is built on it."""
    kw = s.get("primary_keyword") or ""
    if not kw:
        return ["There is no main search phrase."]
    out = [f'The main search phrase "{kw}" spells "{w}" as the text on screen does; the narration says "{x}".'
           for w, x in respelled_words(kw, b)]
    near = closeness.to_said(b, [kw])
    if near and near[0] < closeness.SAID_FROM:
        out.append(f'The main search phrase "{kw}" means something other than what is said: use the words the '
                   "speaker uses for his subject.")
    return out


REVIEW_PROMPT = """Check each numbered sentence, written about a short video, against what is said in the video.

{narration}
{names}
Sentences:
{lines}

Tags: {tags}

For each sentence give its number and a verdict:
- "said": the narration says this (in other words is fine).
- "not_said": the narration does not say this: a claim, reason, advice or detail it never gives.
- "changed": the narration says something different, or the opposite.
For "not_said" and "changed", give in "said" what the narration says instead, in at most 15 words.
Then list the tags that would bring viewers who want something else (another meaning of a word, another subject,
another person) in "off_topic_tags", copied exactly; an empty list when every tag fits."""

REVIEW_SCHEMA = {"type": "object", "properties": {
    "verdicts": {"type": "array", "items": {"type": "object", "properties": {
        "n": {"type": "integer"}, "verdict": {"type": "string", "enum": ["said", "not_said", "changed"]},
        "said": {"type": "string"}}, "required": ["n", "verdict", "said"]}},
    "off_topic_tags": {"type": "array", "items": {"type": "string"}}},
    "required": ["verdicts", "off_topic_tags"]}
UNSUPPORTED_MAX = 4  # mistakes handed to the rewrite at once


def text_signature(seo: dict) -> str:
    """What the review was of: when the title, the description or the tags change, it no longer says anything."""
    joined = "\n".join([seo.get("title") or "", seo.get("description") or "", "|".join(seo.get("tags") or [])])
    return hashlib.sha1(joined.encode()).hexdigest()[:16]


def _in_text(phrase: str, text: str) -> bool:
    p, t = _squash(phrase), _squash(text)
    return len(p) >= 8 and p in t


def claims(seo: dict, kw: str = "") -> list[str]:
    """What the title and the description say, one sentence each: not the chapters (labels, checked on their own),
    not the closing question, and not a line that only repeats the main search phrase `kw` (a label, not a claim)."""
    desc = (seo.get("description") or "").split("\n")
    body = [ln for ln in desc if not TIMESTAMP_LINE.match(ln) and not HASHTAG_LINE.match(ln.strip())]
    out = [seo.get("title") or ""] + [x.strip() for ln in body for x in SENTENCE_END.split(ln)]
    label = _content(kw) if kw else set()
    return [x for x in dict.fromkeys(out) if len(x) >= 12 and not x.rstrip().endswith(("?", "؟"))
            and not (label and _content(x) <= label)]


def ask_review(b: dict, seo: dict, names: str = "", kw: str = "") -> dict:
    """The text model checks the title and each sentence of the description against the narration, one verdict per
    sentence (a small model asked "find the mistakes" in a whole text finds none), and names tags about something
    else. -> {"unsupported": [{"text", "said"}], "off_tags": [...]}, only what is really in the text."""
    lines = claims(seo, kw)
    if not lines:
        return {"unsupported": [], "off_tags": []}
    right = [n for n in dict.fromkeys(surahs.known((m.group(2) or "") + m.group(3)) for m in surahs.SURAH.finditer(
        f"{seo.get('title')} {seo.get('description')}")) if n]
    names_line = (f"Names given with the video (they count as said): {names}\n" if names else "") + (
        f"Surah names here are spelled right even where the narration mishears them: "
        f"{', '.join('Surah ' + x for x in dict.fromkeys(right))}\n" if right else "") + (
        f'The creator says the video is about: "{b["about"]}" (this counts as said)\n' if b.get("about") else "")
    prompt = REVIEW_PROMPT.format(narration=_narration(b), names=names_line, tags=", ".join(seo.get("tags") or []),
                                  lines="\n".join(f"{i}. {x}" for i, x in enumerate(lines, 1)))
    raw = _ask(prompt, REVIEW_SCHEMA, temperature=0.1, num_predict=200 + 60 * len(lines))
    unsupported = []
    for v in raw.get("verdicts") or []:
        n = v.get("n")
        if v.get("verdict") in ("not_said", "changed") and isinstance(n, int) and 1 <= n <= len(lines):
            said = " ".join(str(v.get("said") or "").split())
            unsupported.append({"text": lines[n - 1], "said": " ".join(said.split()[:20]), "how": v["verdict"]})
    tags = {t.lower(): t for t in seo.get("tags") or []}
    off = [tags[t.lower()] for t in raw.get("off_topic_tags") or [] if isinstance(t, str) and t.lower() in tags]
    return {"unsupported": list({x["text"]: x for x in unsupported}.values())[:UNSUPPORTED_MAX], "off_tags": off}


def _respell(text: str, wrong: str, right: str) -> str:
    def same_case(m: re.Match) -> str:
        w = m.group(0)
        return right.upper() if w.isupper() and len(w) > 1 else right.capitalize() if w[0].isupper() else right
    return re.sub(rf"(?<![^\W_]){re.escape(wrong)}(?![^\W_])", same_case, text, flags=re.IGNORECASE)


def fix_spelling(seo: dict, pairs: list[tuple[str, str]]) -> dict:
    """Each wrong spelling replaced by the narration's in the title, its options, the description, the tags and the
    hashtags; tags that become the same are kept once."""
    if not pairs:
        return seo
    out = {**seo}
    for wrong, right in pairs:
        out["title"] = _respell(out.get("title") or "", wrong, right)
        out["titles"] = list(dict.fromkeys(_respell(t, wrong, right) for t in out.get("titles") or []))
        out["description"] = _respell(out.get("description") or "", wrong, right)
        out["tags"] = list(dict.fromkeys(_respell(t, wrong, right) for t in out.get("tags") or []))
        out["hashtags"] = list(dict.fromkeys(h.replace(wrong, right).replace(wrong.capitalize(), right.capitalize())
                                             for h in out.get("hashtags") or []))
    return out


def fix_surahs(seo: dict) -> tuple[dict, list[tuple[str, str]]]:
    """A surah named wrongly after "Surah" ("Al-Ma'arish", misheard in the transcript) is given its right name
    (surahs.py), in the title, its options, the description, the tags (in small letters) and the hashtags."""
    every = " ".join([seo.get("title") or "", *(seo.get("titles") or []), seo.get("description") or "",
                      *(seo.get("tags") or [])])
    pairs = surahs.wrong_names(every)
    if not pairs:
        return seo, []
    low = [(w, r.lower()) for w, r in pairs]
    return {**seo, "title": surahs.put_right(seo.get("title") or "", pairs),
            "titles": list(dict.fromkeys(surahs.put_right(t, pairs) for t in seo.get("titles") or [])),
            "description": surahs.put_right(seo.get("description") or "", pairs),
            "tags": list(dict.fromkeys(surahs.put_right(t, low) for t in seo.get("tags") or [])),
            "hashtags": list(dict.fromkeys(surahs.put_right(h, low) for h in seo.get("hashtags") or []))}, pairs


def tags_off_meaning(seo: dict, b: dict, r: dict | None, flagged: list[str]) -> list[str]:
    """Tags about something else, by meaning: one built on a word only the screen shows ("protect your aura") when it
    is below the meaning floor of the searches (meaning_floor()); one the review calls off-topic only when it is about
    something else outright (under closeness.SAID_FROM): short tags score lower than searches, and the small model
    calls good ones off-topic too ("abu bakr zoud", "cover awrah hadith")."""
    tags = seo.get("tags") or []
    near = closeness.to_said(b, tags)
    if not near:
        return []
    floor = meaning_floor(r) or closeness.SAID_FROM
    screen = screen_only_words(b)
    heard = heard_words(b)  # a tag of words all said ("depression") is about the video, whatever its short score
    return [t for t, n in zip(tags, near, strict=True)
            if (_words(t) & screen and n < floor)
            or (t in flagged and n < closeness.SAID_FROM and not _words(t) <= heard)]


def review(b: dict, plan: dict, found: dict | None, lang_name: str, seo: dict, others: list[str],
           taken: list[str], names: str = "") -> tuple[dict, dict]:
    """Checkpoint 4. -> (the SEO with what the review found put right, what it found and did).
    First without the model: words spelled the way only the screen shows them are put right ("aura" -> "awrah") and
    tags far off in meaning that rest on such a word are dropped. Then the text model checks each sentence against the
    narration (ask_review()); tags it calls off-topic are dropped when they are far off in meaning too, and the title or
    description that says what the speaker doesn't is written once more with the mistakes named, kept only when a
    second check finds fewer and the checklist passes as much as before. `names`: the file and reel name."""
    duration = b.get("duration")

    def failing(x: dict) -> set[str]:
        return {c["id"] for c in checks({**x, "strategy": plan, "research": found}, duration, others, b=b) if not c["ok"]}

    spelling = respelled_words(" ".join([seo.get("title") or "", seo.get("description") or "", *(seo.get("tags") or [])]), b)
    dropped = tags_off_meaning(seo, b, found, [])
    seo = fix_spelling({**seo, "tags": [t for t in seo.get("tags") or [] if t not in dropped]}, spelling)
    seo, named = fix_surahs(seo)
    spelling = [*spelling, *dict.fromkeys((w.lower(), r) for w, r in named)]
    kw = plan.get("primary_keyword") or ""
    try:
        found_ = ask_review(b, seo, names, kw)
    except AnalysisError as e:
        log.warning("SEO review failed: %s", e)
        return seo, {"ok": None, "note": "The review could not run.", "spelling": [list(x) for x in spelling],
                     "dropped_tags": dropped, "at": time.time()}
    if more := tags_off_meaning(seo, b, found, found_["off_tags"]):
        dropped += more
        seo = {**seo, "tags": [t for t in seo.get("tags") or [] if t not in more]}
    unsupported, rewritten = found_["unsupported"], []
    for part in ("title", "description", "description"):  # the description gets a second try: a rewrite can fix one
        mine = [x for x in unsupported if _in_text(x["text"], seo.get(part) or "")]  # mistake and make another
        if not mine:
            continue
        ask = ("Write it again without these, which the video does not say: "
               + "; ".join(f'"{x["text"]}" (the speaker says: {x["said"]})' for x in mine)
               + (f'. Keep "{kw}" in the first line' if kw and part == "description" else "")
               + ". Keep the main search phrase and everything else that is right.")
        try:
            new = write(b, plan, found, lang_name, [part], seo, ask, taken, by_creator=False)
        except AnalysisError as e:
            log.warning("SEO review rewrite of the %s failed: %s", part, e)
            continue
        trial = {**seo}
        if part == "title" and new.get("titles"):
            trial.update(title=new["titles"][0],
                         titles=list(dict.fromkeys([*new["titles"], *(seo.get("titles") or [])]))[:12])
        elif part == "description" and new.get("description"):
            trial.update(description=new["description"])
        else:
            continue
        trial = fix_surahs(fix_spelling(trial, respelled_words(trial.get(part) or "", b)))[0]
        try:
            again = [x for x in ask_review(b, trial, names, kw)["unsupported"] if _in_text(x["text"], trial.get(part) or "")]
        except AnalysisError:
            continue
        worse = failing(trial) - failing(seo)
        kept = len(again) < len(mine) and not worse
        log.info("SEO review of the %s: %d things the video doesn't say, %d after writing it again (%s)", part,
                 len(mine), len(again), "kept" if kept else f"first kept; it would fail {sorted(worse)}" if worse
                 else "first kept")
        if kept:
            seo = trial
            if part not in rewritten:
                rewritten.append(part)
            unsupported = [x for x in unsupported if x not in mine] + again
    result = {"ok": not unsupported, "unsupported": unsupported, "spelling": [list(x) for x in spelling],
              "dropped_tags": dropped, "rewritten": rewritten, "signature": text_signature(seo), "at": time.time()}
    return seo, result


def _checkpoint(step: str, ok: bool | None, note: str) -> dict:
    return {"step": step, "ok": ok, "note": note}


def alt_means_the_video(alt: str, found: dict | None) -> bool:
    """The real search offered in place of the model's phrase is close enough in meaning to what is said to take
    its place (by meaning_floor(); without the meaning model it isn't taken: the words alone don't say it)."""
    q = next((q for q in (found or {}).get("queries") or [] if q["text"] == alt), None)
    return bool(q and "near" in q and q["near"] >= meaning_floor(found))


def plan_and_research(b: dict, code: str, lang_name: str, research_on: bool = True) -> tuple[dict, dict | None]:
    """Steps 1 and 2: the plan, the real searches, and the main phrase settled against them. The plan carries the
    version of the rules it was made with. (bench/seo_check.py uses this too, so it checks what the app does.)"""
    same = code == b["language"]
    with gpu.model_lock:
        plan = strategy(b, lang_name, same_language=same)
        problems = plan_problems(plan, b)
        first = problems
        if problems:  # checkpoint 1: planned once more, told what was wrong; the better plan is kept
            second = strategy(b, lang_name, same_language=same, feedback="\n".join(f"- {x}" for x in problems))
            left = plan_problems(second, b)
            if len(left) < len(problems):
                plan, problems = second, left
            log.info("SEO plan checked: %s -> %s", first, problems or "fixed")
    cp = [_checkpoint("Plan", not problems, "The main search phrase is spelled as said and means what is said."
                      if not first else "Planned again: " + " ".join(first) if not problems
                      else "Still: " + " ".join(problems))]
    found = research(plan, b, code if code in LANGUAGES else "en") if research_on else None
    settled = settle_keyword(plan, found, b)
    source, kw, alt = settled.get("keyword_source"), settled["primary_keyword"], settled.get("keyword_alt") or ""
    switched = ""
    if source == "model" and alt and alt_means_the_video(alt, found):  # checkpoint 2: a real search takes over
        log.info("SEO main phrase: %r is no real search; the real search %r fits the video and takes over", kw, alt)
        settled = {**settled, "primary_keyword": alt, "keyword_source": "search", "keyword_alt": "",
                   "secondary_keywords": _clean_list([kw, *settled["secondary_keywords"]], 6)}
        switched, source, kw = kw, "search", alt
    cp.append(_checkpoint("Real searches", None if source == "unchecked" else source == "search",
                          (f"“{switched}” is not a search people type; the real search “{kw}” fits the video and took "
                           "its place." if switched else
                           f"“{kw}” is a search people type and means the same as the video.") if source == "search"
                          else f"No real search means the same as “{kw}”, and none that fits is close enough in "
                          "meaning to take its place." if source == "model"
                          else "Searches were not looked up."))
    return {**settled, "rules": store.SEO_RULES, "checkpoints": cp}, found


def run(p: dict, part: str = "all", instruction: str = "", language: str = "auto", research_on: bool = True) -> dict:
    """Write the reel's SEO ("all": plan, research, then title, description and tags), or one part again, and save
    it. Raises NoTranscript, analyzer.EngineUnavailable (Ollama isn't running) or AnalysisError."""
    b = brief(p, onscreen.read(p))
    if not b["text"]:
        raise NoTranscript("This reel has no transcript yet: SEO is written from what is said.")
    current = store.seo_get(p["id"]) or {}
    code, lang_name = out_language(b, language)
    whole = part == "all" or not current.get("strategy") or current.get("language") != code
    started = time.time()
    if whole:
        plan, found = plan_and_research(b, code, lang_name, research_on)
    else:
        plan, found = current["strategy"], current.get("research")
    # the other reels' titles closest to this one's subject: the writer is told not to repeat them
    about = _content(" ".join([plan.get("primary_keyword") or "", *(plan.get("secondary_keywords") or [])]))
    others = store.seo_titles(p["id"])
    taken = sorted((t for t in others if _content(t) & about), key=lambda t: -len(_content(t) & about))[:8]
    near = closeness.closest(" ".join(x for x in (plan.get("topic"), plan.get("primary_keyword")) if x), others, 8)
    taken = list(dict.fromkeys([*taken[:5], *near, *taken[5:]]))[:10]  # alike in words, then in meaning
    parts = ["title", "description", "tags"] if whole else [part]
    with gpu.model_lock:
        new = write(b, plan, found, lang_name, parts, current, " ".join(instruction.split()), taken)
        if whole and new.get("titles"):
            new = {**new, "title": new["titles"][0]}

            def failing(x: dict) -> list[str]:
                return [c["label"] for c in checks({**x, "strategy": plan, "research": found}, b.get("duration"),
                                                   others, b=b) if not c["ok"]]

            before = failing(new)
            fixed = repair(b, plan, found, lang_name, new, others, taken)  # checkpoint 3
            new = {**fixed, "titles": fixed.get("titles") or new["titles"]}
            after = failing(new)
            cps = [*(plan.get("checkpoints") or []), _checkpoint(
                "Rules", not after, "Every rule of the checklist is met." if not before and not after
                else f"Written again for: {', '.join(before)}." + (f" Still: {', '.join(after)}." if after else "")
                if before else f"Still: {', '.join(after)}.")]
            names = " / ".join(x for x in (file_name(p), b["name"]) if x)
            new, rv = review(b, plan, found, lang_name, new, others, taken, names)  # checkpoint 4
            fixes = [f"spelled {w} → {r}" for w, r in rv.get("spelling") or []]
            fixes += [f"dropped tag{'s' if len(rv.get('dropped_tags') or []) > 1 else ''} "
                      + ", ".join(f"“{t}”" for t in rv["dropped_tags"])] if rv.get("dropped_tags") else []
            fixes += [f"wrote the {p} again" for p in rv.get("rewritten") or []]
            left = rv.get("unsupported") or []
            cps.append(_checkpoint("Review", rv.get("ok"), rv.get("note") or (
                ("Put right: " + "; ".join(fixes) + ". " if fixes else "")
                + (f"Says what the speaker doesn't: {'; '.join('“' + x['text'] + '”' for x in left)}." if left
                   else "Says only what the speaker says."))))
            plan = {**plan, "checkpoints": cps, "review": rv}
    seo = {k: current.get(k) for k in ("title", "description", "tags", "hashtags", "titles", "descriptions")}
    old = current.get("description")
    if new.get("description") and old and old != new["description"]:  # the replaced one stays as an option
        seo["descriptions"] = [old, *[d for d in current.get("descriptions") or [] if d not in (old, new["description"])]][:5]
    if new.get("titles"):
        seo["titles"] = (new["titles"] + [t for t in current.get("titles") or [] if t not in new["titles"]])[:12]
        seo["title"] = new.get("title") or new["titles"][0]
    for k in ("description", "tags", "hashtags"):
        if new.get(k):
            seo[k] = new[k]
    seo.update(strategy=plan, research=found, language=code, model=config.TEXT_MODEL,
               edited=False if whole else current.get("edited", False))
    saved = store.seo_save(p["id"], seo)
    log.info("SEO for reel %s (%s) written in %.1fs", p["id"], ",".join(parts), time.time() - started)
    return saved
