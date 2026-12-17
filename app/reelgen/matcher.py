"""Footage for each part of the narration.

1. keywords(): the local text model (Ollama) reads the transcript in batches and gives each segment its mood
   (one of MOODS), a few English keywords for footage that shows it or carries that mood, and a library category;
   and the narration its overall tone. English, because the library's tags are written in English by the vision
   model, whatever language is spoken. The model is told what the library has most, so it asks for footage that
   exists.
2. rank(): those keywords are scored against every analyzed library video (status 'done'), using an
   in-memory index of tags, objects, atmosphere, category, subcategory, scene and description. A clip whose
   atmosphere (the mood words the vision model gave it) fits the line's mood scores higher, one that clashes
   lower; when few clips match the keywords, clips of the right mood fill in.
3. pick(): the best clip per segment, not repeating a clip used in the last few segments.

A reel's footage focus (settings "footage": categories and topic words chosen by hand) adds every video in those
categories or matching those words to each segment's choices with FOCUS_BONUS, or with "only" leaves nothing else.

The library is only read.
"""

import json
import os
import re
import threading
from collections import Counter

from .. import analyzer, config, db, screentext, seo

BATCH = 10
TOP = 12
NO_REPEAT = 3
# Field weights: how strongly a keyword found there says "this clip shows it".
WEIGHTS = {"suggested": 3.0, "object": 2.5, "category": 2.0, "subcategory": 1.5, "scene": 1.5,
           "atmosphere": 1.0, "description": 1.0}
CATEGORY_BONUS = 2.0
FOCUS_BONUS = 3.0
FAVOURITE_BONUS = 4.0  # on top, for favourites when Favourites is in the focus: they go before its other footage
ORIENTATION_BONUS = 0.5
LENGTH_BONUS = 0.3

MOOD_BONUS = 1.5     # the clip's atmosphere fits the line's mood…
MOOD_MORE = 0.5      # …and for each further mood word that fits (two more at most)
MOOD_CLASH = 1.5     # taken off when its atmosphere is the opposite and nothing fits
TONE_BONUS = 1.0     # it fits the narration's overall tone (when that differs from the line's mood)…
TONE_CLASH = 1.0     # …or works against it, and doesn't fit the line's mood either
SHORT_LINE = 4       # a line of fewer words than this takes the narration's tone: too short to turn the mood
TIME_BONUS = 0.5     # its time of day suits the mood (night for a heavy line)
SCENERY = 0.5        # x the field weight, for each scenery of the mood the clip shows (rain for a heavy line)…
SCENERY_MOST = 2     # …for this many at most
JITTER = 0.75        # up to this much is added per clip, differently for every line and reel, so that lines of
#                      one mood don't all get the same best clip
# Words in the library's tags that say how a video was made or are too general to ask footage by.
NOT_SCENERY = frozenset(["video", "footage", "cinematic", "generated", "digital", "art", "photography", "drone", "aerial", "scene", "scenery", "beauty", "life", "motion", "still", "slow", "covered", "view", "outdoor", "indoor", "daytime", "nature", "landscape", "adventure", "weather", "wilderness", "natural", "render", "cgi", "animation", "timelapse", "shot", "background", "travel"])

WORD = re.compile(r"[^\W_]+", re.UNICODE)
# A keyword that only partly matches a tag scores this share of the field weight (per word found).
PARTIAL = 0.5

STOP = {"a", "an", "the", "of", "and", "or", "in", "on", "at", "to", "with", "for", "by", "from", "is", "are"}


def stem(word: str) -> str:
    w = word.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("es") and w[-3] in "sxz":
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def words(text: str | None) -> list[str]:
    return [stem(w) for w in WORD.findall((text or "").lower()) if w not in STOP]


# ---------- moods ----------
# The feeling of a line, in words the model can choose from, tied to the atmosphere words the vision model gives
# library videos ("atmosphere": 2-4 mood words per video). guide: when the model should choose it. words: the
# atmospheres that fit. clash: the ones that work against it. scenery: footage that carries the mood when the
# line itself shows nothing (scored by rank(), not given to the model: it copied the list as its keywords, and every
# line of one mood got the same clip). times: times of day that suit it.
def _mood(guide: str, fit: str, clash: str, scenery: str, times: str = "") -> dict:
    return {"guide": guide, "words": frozenset(stem(w) for w in fit.split()), "clash": frozenset(stem(w) for w in clash.split()),
            "scenery": [x.strip() for x in scenery.split(",")], "times": frozenset(times.split())}


MOODS = {
    "calm": _mood("peace, reassurance, gentle advice",
                  "peaceful serene calm tranquil quiet relaxed soft idyllic meditative natural",
                  "chaotic stormy turbulent intense tense crowded",
                  "calm water, lake, gentle waves, soft clouds, green field, forest, river"),
    "hopeful": _mood("relief, good news, a way out, gratitude, a promise",
                     "bright warm golden refreshing clear vibrant inviting wonderful beautiful lush colorful",
                     "stormy moody cold chaotic tense",
                     "sunrise, sun rays, light through clouds, clear sky, rainbow, flowers, spring, open road"),
    "heavy": _mood("hardship, sadness, loss, feeling broken, tired or alone",
                   "moody misty rainy cold isolated solitary solemn stormy remote",
                   "energetic celebratory playful vibrant colorful exciting cozy",
                   "rain, dark clouds, storm, fog, mist, night, winter, bare tree, rough sea, desert", "night dusk"),
    "awe": _mood("greatness, power, wonder at creation",
                 "majestic grand dramatic powerful spectacular breathtaking magical",
                 "cozy playful",
                 "mountains, galaxy, stars, ocean, waterfall, canyon, clouds, sky, aerial"),
    "devotional": _mood("worship, prayer, remembering God, the Quran",
                        "devotional sacred spiritual reverent solemn holy mystical meditative",
                        "playful chaotic energetic",
                        "mosque, kaaba, prayer, quran, minaret, dome, pilgrims"),
    "urgent": _mood("a warning, a wake-up call, time running out",
                    "dramatic intense stormy turbulent chaotic tense powerful dynamic wild windy",
                    "cozy playful celebratory romantic",
                    "storm, lightning, rough waves, fast clouds, sunset, wind, fire"),
    "joyful": _mood("celebration, happiness, energy",
                    "energetic vibrant celebratory playful exciting colorful dynamic bright",
                    "moody solemn stormy cold",
                    "flowers, birds, sunshine, colorful sky, waterfall, children, festival"),
    "reflective": _mood("thinking deeply, a question, the unseen, mystery",
                        "mysterious mystical misty dreamlike ethereal surreal dreamy reflective magical quiet",
                        "energetic playful chaotic",
                        "night sky, moon, stars, fog, still lake, candle, horizon", "night dusk sunset"),
    "tender": _mood("love, mercy, comfort, family, kindness",
                    "cozy warm romantic inviting soft golden",
                    "cold stormy chaotic",
                    "warm light, sunset, flowers, home, hands, candle, garden", "sunset"),
}
ATMOSPHERES = frozenset().union(*(m["words"] | m["clash"] for m in MOODS.values()))


def mood_fit(v: dict, info: dict) -> tuple[float, bool]:
    """How well a video suits a line's feeling: (points to add, does it fit the line's mood). It fits when its
    atmosphere is one of the mood's, or it shows scenery that carries the mood."""
    have = v.get("moods") or frozenset()
    mood, tone = MOODS.get(info.get("mood") or ""), MOODS.get(info.get("tone") or "")
    points, fits = 0.0, False
    if mood:
        hit = have & mood["words"]
        if hit:
            points += MOOD_BONUS + MOOD_MORE * (min(len(hit), 3) - 1)
            fits = True
        elif have & mood["clash"]:
            points -= MOOD_CLASH
        shown = sorted((_score_keyword(v, words(x)) for x in mood["scenery"]), reverse=True)[:SCENERY_MOST]
        if shown and shown[0] >= WEIGHTS["scene"]:  # in its tags, objects, category or scene, not only its description
            points += SCENERY * sum(shown)
            fits = fits or not have & mood["clash"]
        if v.get("time") in mood["times"]:
            points += TIME_BONUS
    if tone and tone is not mood:
        if have & tone["words"]:
            points += TONE_BONUS
        elif not fits and have & tone["clash"]:
            points -= TONE_CLASH
    return points, fits


# ---------- 1. keywords from the local AI ----------

KEYWORD_SCHEMA = {
    "type": "object",
    "properties": {
        "tone": {"type": "string", "enum": list(MOODS)},
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {  # the mood first: the keywords then follow from it
                    "index": {"type": "integer"},
                    "mood": {"type": "string", "enum": list(MOODS)},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "category": {"type": "string", "enum": analyzer.CATEGORIES},
                },
                "required": ["index", "mood", "keywords", "category"],
            },
        },
    },
    "required": ["tone", "segments"],
}

PROMPT = """You choose stock footage for a narrated short video (a reel). The footage is laid under the voice:
it shows what a line talks about when that can be seen, and otherwise scenery that carries the line's FEELING.

First give "tone": the overall feeling of the whole narration. Then for EACH numbered line:
- mood: the feeling of THAT line. In a talk the lines often differ: a line about hardship is heavy even when the
  talk ends in hope. A prayer (dua) or one single thought keeps the tone: change the mood only where the feeling
  clearly changes. One of:
{moods}
- keywords: 2 to 6 short English keywords (1-2 words each) for what THIS line could show: the things, places,
  weather, light or time of day it names or brings to mind (a line about a prayer at dawn: mosque, sunrise, prayer).
  Different lines get different keywords. Scenery for the mood is added for you, so a line with nothing to show
  needs only 2 keywords.
- category: the one library category that fits the line best.

The library is stock scenery. Ask for what it has: a keyword for something it doesn't have (a sad face, a broken
car, an empty room, a smiling child) finds nothing. What it has most, by category:
{library}

Write the keywords in English even when the narration is in another language.

Categories: {categories}

Lines marked "context" are only there to help you understand; do not answer for them.

Narration:
{lines}

Answer with one entry per numbered line, using its number as "index"."""


def library_words(most: int = 32, each: int = 10) -> str:
    """What the library shows, for the model: the commonest words of each category's subcategories, tags and
    objects (not mood words or words about how a video was made), the biggest category first. The model asks for
    footage that exists when it knows what there is."""
    INDEX.refresh()
    by_cat: dict[str, Counter] = {}
    size: Counter = Counter()
    for v in INDEX.videos.values():
        cat = v["category"] or "other"
        size[cat] += 1
        seen = {w for field in ("subcategory", "suggested", "object") for phrase in v["fields"][field] for w in phrase}
        by_cat.setdefault(cat, Counter()).update(
            w for w in seen if len(w) > 2 and w not in ATMOSPHERES and w not in NOT_SCENERY and w != cat)
    lines = []
    for n, (cat, videos) in enumerate(size.most_common()):
        if videos < 5:
            continue
        top = [w for w, k in by_cat[cat].most_common(most if n == 0 else each) if k >= 2]
        if top:
            lines.append(f"  {cat} ({videos} videos): {', '.join(top)}")
    return "\n".join(lines) or "  nature scenery"


def mood_guide() -> str:
    """The prompt's list of what each mood means."""
    return "\n".join(f"  {name}: {m['guide']}" for name, m in MOODS.items())


def keywords(segments: list[dict], only: set[int] | None = None) -> dict[int, dict]:
    """{segment index: {"keywords": [...], "category": str, "mood": one of MOODS or None, "tone": the narration's
    overall mood or None}}. Raises analyzer.EngineUnavailable when Ollama or the model is missing,
    analyzer.AnalysisError when the model answers badly twice."""
    wanted = [i for i in range(len(segments)) if only is None or i in only]
    out: dict[int, dict] = {}
    categories = ", ".join(f"{k} ({v})" for k, v in analyzer.CATEGORY_GUIDE.items())
    moods, library = mood_guide(), library_words()

    def ask(batch: list[int]) -> str | None:
        """One request for these lines (with a line of context each side). -> the tone the model gave."""
        lo, hi = max(0, batch[0] - 1), min(len(segments) - 1, batch[-1] + 1)
        lines = [f"{f'{i}.' if i in batch else 'context:'} {segments[i]['text']}" for i in range(lo, hi + 1)]
        prompt = PROMPT.format(categories=categories, lines="\n".join(lines), moods=moods, library=library)
        raw, _ = seo._chat(config.TEXT_MODEL, prompt, KEYWORD_SCHEMA, temperature=0.2, num_predict=60 + 200 * len(batch),
                           num_ctx=8192)  # the analyzer's window, so the model isn't reloaded between the two
        tone = raw.get("tone") if raw.get("tone") in MOODS else None
        for item in raw.get("segments") or []:
            try:
                i = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            if i not in batch or i in out:
                continue
            kws = []
            for k in item.get("keywords") or []:
                k = " ".join(str(k).lower().split())[:40]
                if k and k not in kws:
                    kws.append(k)
            cat = item.get("category") if item.get("category") in analyzer.CATEGORY_GUIDE else None
            out[i] = {"keywords": kws[:8], "category": cat, "mood": item.get("mood") if item.get("mood") in MOODS else tone}
        return tone

    for b in range(0, len(wanted), BATCH):
        batch = wanted[b:b + BATCH]
        tone = ask(batch)
        missed = [i for i in batch if i not in out]
        if missed and len(missed) < len(batch):  # the model often stops a line short: ask for the rest once
            ask(missed)
        for i in batch:
            if i in out:
                out[i]["tone"] = tone
                short = len(segments[i]["text"].split()) < SHORT_LINE  # two or three words don't turn the mood
                out[i]["mood"] = (tone if short else out[i]["mood"]) or out[i]["mood"] or tone
            else:  # still nothing: the line's own words, in the narration's tone
                out[i] = {"keywords": list(dict.fromkeys(words(segments[i]["text"])))[:6], "category": None,
                          "mood": tone, "tone": tone}
    return out


# ---------- 2. the library index ----------

class LibraryIndex:
    """Every analyzed video's searchable words, rebuilt when the library changes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._signature = None
        self.videos: dict[int, dict] = {}
        self.postings: dict[str, set[int]] = {}
        self.text_footage: set[int] = set()  # left out of reels: text over the picture

    @staticmethod
    def _current_signature():
        with db.connect() as c:
            row = c.execute("SELECT COUNT(*), MAX(analyzed_at), MAX(updated_at) FROM videos WHERE status='done'"
                            ).fetchone()
            text = c.execute("SELECT COUNT(*), MAX(checked_at), COUNT(decision) FROM video_text").fetchone()
            mine = c.execute("SELECT COUNT(*), MAX(added_at) FROM custom_category_videos").fetchone()
            liked = c.execute("SELECT COUNT(favourite_at), MAX(favourite_at) FROM videos").fetchone()
        return (*tuple(row), *tuple(text), *tuple(mine), *tuple(liked))

    @staticmethod
    def _text_footage(c) -> set[int]:
        """Analyzed videos with text over the picture (captions, titles, watermarks), never picked for a reel:
        those the text check found (also when you kept one in the library: kept is about the library, a caption
        still shows in the reel), and those with one clearly readable line in any frame. You can still put one in
        by hand (the footage panel marks it "Text")."""
        out = set()
        for r in c.execute("SELECT t.video_id, t.has_text, t.frames_json FROM video_text t "
                           "JOIN videos v ON v.id = t.video_id WHERE v.status='done'"):
            try:
                frames = json.loads(r["frames_json"] or "[]")
            except ValueError:
                frames = []
            if r["has_text"] or screentext.unfit_for_reels(frames):
                out.add(r["video_id"])
        return out

    def refresh(self) -> None:
        with self._lock:
            sig = self._current_signature()
            if sig == self._signature:
                return
            videos: dict[int, dict] = {}
            with db.connect() as c:
                self.text_footage = self._text_footage(c)
                for r in c.execute("SELECT id, file_path, file_name, duration_sec, width, height, category, "
                                   "subcategory, scene, description, favourite_at, json_extract(analysis_json, '$.time_of_day') AS time "
                                   "FROM videos WHERE status='done'"):
                    if r["id"] in self.text_footage:
                        continue
                    v = dict(r)
                    v["fields"] = {
                        "category": [words(v["category"])] if v["category"] else [],
                        "subcategory": [words(v["subcategory"])] if v["subcategory"] else [],
                        "scene": [words(v["scene"])] if v["scene"] else [],
                        "description": [words(v["description"])] if v["description"] else [],
                        "suggested": [], "object": [], "atmosphere": [],
                    }
                    # chosen by the user: "favourites", and the categories made by hand it is in, as "custom:<id>"
                    v["custom"] = {db.FAVOURITES} if v["favourite_at"] else set()
                    videos[v["id"]] = v
                for r in c.execute("SELECT category_id, video_id FROM custom_category_videos"):
                    if r["video_id"] in videos:
                        videos[r["video_id"]]["custom"].add(f"{db.CUSTOM_PREFIX}{r['category_id']}")
                for r in c.execute("SELECT t.video_id, t.kind, t.tag FROM video_tags t "
                                   "JOIN videos v ON v.id = t.video_id WHERE v.status='done'"):
                    v = videos.get(r["video_id"])
                    if v and r["kind"] in v["fields"]:
                        v["fields"][r["kind"]].append(words(r["tag"]))
            postings: dict[str, set[int]] = {}
            for v in videos.values():  # its atmosphere as one set of mood words
                v["moods"] = frozenset(w for phrase in v["fields"]["atmosphere"] for w in phrase)
            for vid, v in videos.items():
                for phrases in v["fields"].values():
                    for phrase in phrases:
                        for w in phrase:
                            postings.setdefault(w, set()).add(vid)
            self.videos, self.postings, self._signature = videos, postings, sig


INDEX = LibraryIndex()


def _score_keyword(v: dict, kw: list[str]) -> float:
    """The best field weight where the keyword appears. A keyword whose words only partly match a tag
    ("desert dunes" vs "desert") counts for less: PARTIAL x the share of its words found."""
    need = set(kw)
    best = 0.0
    for field, phrases in v["fields"].items():
        weight = WEIGHTS[field]
        if weight <= best:
            continue
        for phrase in phrases:
            have = need & set(phrase)
            if not have:
                continue
            best = max(best, weight if have == need else weight * PARTIAL * len(have) / len(need))
            if best == weight:
                break
    return best


def focus_videos(footage: dict | None) -> dict[int, float] | None:
    """The videos in a reel's footage focus: {video id: how well it matches the topic words (0 for a category
    only), plus FAVOURITE_BONUS for a favourite when Favourites is chosen}. A video is in when its category is
    chosen OR it matches a topic. None when nothing is chosen."""
    footage = footage or {}
    cats, topics = set(footage.get("categories") or []), footage.get("topics") or []
    if not cats and not topics:
        return None
    INDEX.refresh()
    out = {vid: 0.0 for vid, v in INDEX.videos.items() if v["category"] in cats or cats & v.get("custom", set())}
    for t in topics:
        w = words(t)
        if not w:
            continue
        for vid in set().union(*(INDEX.postings.get(x, set()) for x in w)):
            s = _score_keyword(INDEX.videos[vid], w)
            if s:
                out[vid] = max(out.get(vid, 0.0), s)
    if db.FAVOURITES in cats:
        for vid in out:
            if db.FAVOURITES in INDEX.videos[vid].get("custom", ()):
                out[vid] += FAVOURITE_BONUS
    return out


def _shuffle(vid: int, seed: int) -> int:
    """Ties in a different, fixed order for each segment, so focus footage isn't the same few clips each time."""
    x = (vid ^ ((seed + 1) * 0x9E3779B1)) & 0xFFFFFFFF
    x = ((x ^ (x >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    return x ^ (x >> 16)


def rank(keyword_info: dict, aspect: str, span: float, top: int = TOP, focus: dict[int, float] | None = None,
         only: bool = False, seed: int = 0) -> list[dict]:
    """Best matching analyzed videos for one segment: [{"video_id", "score", "matched": [keywords]}].
    `focus` is focus_videos() of the reel; with `only`, nothing outside it."""
    INDEX.refresh()
    kws = [(k, words(k)) for k in keyword_info.get("keywords") or []]
    kws = [(k, w) for k, w in kws if w]
    candidates: set[int] = set()
    for _, w in kws:
        for token in w:
            candidates |= INDEX.postings.get(token, set())
    mood = MOODS.get(keyword_info.get("mood") or "")
    if mood:  # clips of the right mood, or showing its scenery, fill in when few match the keywords
        for w in [*mood["words"], *(t for x in mood["scenery"] for t in words(x))]:
            candidates |= INDEX.postings.get(w, set())
    if focus is not None:
        candidates = set(focus) if only else candidates | focus.keys()
    category = keyword_info.get("category")
    portrait = aspect == "9:16"
    results = []
    for vid in candidates:
        v = INDEX.videos[vid]
        score, matched = 0.0, []
        for k, w in kws:
            s = _score_keyword(v, w)
            if s:
                score += s
                matched.append(k)
        in_focus = focus is not None and vid in focus
        mood_points, fits = mood_fit(v, keyword_info)
        if not matched and not in_focus and not fits:
            continue
        score += mood_points
        if fits:
            matched.append(f"{keyword_info['mood']} mood")
        if in_focus:
            score += FOCUS_BONUS + focus[vid]
        if category and v["category"] == category:
            score += CATEGORY_BONUS
        if v["width"] and v["height"]:
            vertical = v["height"] > v["width"]
            if (portrait and vertical) or (aspect == "16:9" and not vertical) or aspect == "1:1":
                score += ORIENTATION_BONUS
        if (v["duration_sec"] or 0) >= span:
            score += LENGTH_BONUS
        score += JITTER * (_shuffle(vid, seed) % 1000) / 1000  # near-equal clips in another order for each line
        results.append({"video_id": vid, "score": round(score, 2), "matched": matched})
    results.sort(key=lambda r: (-r["score"], _shuffle(r["video_id"], seed)))
    out = []
    for r in results:  # skip files that are gone (drive unplugged, moved)
        if os.path.exists(INDEX.videos[r["video_id"]]["file_path"]):
            out.append(r)
            if len(out) >= top:
                break
    return out


# ---------- 3. picking ----------

def pick(ranked: dict[int, list[dict]], count: int, keep: dict[int, int],
         avoid: dict[int, set[int]] | None = None) -> dict[int, int]:
    """A clip for every segment that has suggestions, avoiding the clips of the last few segments.
    `keep` (segment -> video id) are picks that stay as they are; `avoid` (segment -> video ids) are
    videos already used in that segment by hand, so its other clips get something else."""
    picks: dict[int, int] = {}
    for i in range(count):
        if i in keep:
            picks[i] = keep[i]
            continue
        options = ranked.get(i) or []
        if not options:
            continue
        recent = {picks.get(j) for j in range(i - NO_REPEAT, i)} | (avoid or {}).get(i, set())
        used = set(picks.values()) | {v for j, v in keep.items() if j > i} | recent
        choice = (next((o for o in options if o["video_id"] not in used), None)  # one the reel doesn't have yet
                  or next((o for o in options if o["video_id"] not in recent), options[0]))
        picks[i] = choice["video_id"]
    return picks


# ---------- what can be chosen as a footage focus ----------

def focus_options(limit: int = 36) -> dict:
    """Library categories and the commonest words of its subcategories (waterfall, mosque, flower…), with how
    many analyzed videos each has, for the footage focus picker."""
    INDEX.refresh()
    cats = Counter(v["category"] for v in INDEX.videos.values() if v["category"])
    mine = Counter(k for v in INDEX.videos.values() for k in v.get("custom", ()))
    topic_count: Counter = Counter()  # by stem, so "flower" and "flowers" are one topic
    spelled: dict[str, Counter] = {}  # stem -> how it is written, to show the commonest form
    for v in INDEX.videos.values():
        seen = {w for w in re.split(r"[\W_]+", (v["subcategory"] or "").lower()) if len(w) > 2 and w not in STOP}
        for w in seen:
            spelled.setdefault(stem(w), Counter())[w] += 1
        topic_count.update({stem(w) for w in seen})
    return {
        "favourites": mine.get(db.FAVOURITES, 0),
        "custom": [{"id": g["key"], "name": g["name"], "count": mine.get(g["key"], 0)} for g in db.custom_categories()],
        "categories": [{"id": k, "count": cats.get(k, 0)} for k in analyzer.CATEGORIES],
        "topics": [{"id": spelled[s].most_common(1)[0][0], "count": n} for s, n in topic_count.most_common(limit) if n >= 2],
        "total": len(INDEX.videos),
    }


def focus_count(footage: dict) -> int:
    f = focus_videos(footage)
    return 0 if f is None else len(f)


# ---------- manual search ----------

def search(q: str = "", category: str = "", limit: int = 40, offset: int = 0) -> dict:
    """Analyzed library videos matching free text and/or a category (Footage Analyzer's search), and after them those
    that mean about the same in other words (similar: true)."""
    from .. import similar  # it reads Topic Search's index, which needs this package first

    INDEX.refresh()
    rows, total = db.list_videos(status="done", category=category, q=q, sort="newest", limit=limit, offset=offset)
    more = similar.find(q, "done", category) if q else []
    if more and len(rows) < limit:
        start = max(0, offset - total)
        rows += [{**r, "similar": True} for r in db.videos_by_id(more[start:start + limit - len(rows)])]
    total += len(more)
    items = [{**video_card(r), "similar": bool(r.get("similar"))} for r in rows if os.path.exists(r["file_path"])]
    return {"items": items, "total": total, "offset": offset, "missing": len(rows) - len(items)}


def video_card(v: dict) -> dict:
    tags = v.get("tags")
    if isinstance(tags, dict):
        tags = [t for kind in ("suggested", "object") for t in tags.get(kind) or []]
    return {
        "id": v["id"], "file_name": v.get("file_name"), "duration": v.get("duration_sec"),
        "width": v.get("width"), "height": v.get("height"), "category": v.get("category"),
        "subcategory": v.get("subcategory"), "scene": v.get("scene"), "tags": (tags or [])[:8],
        "favourite": bool(v.get("favourite")),
        "text": v["id"] in INDEX.text_footage,  # text over the picture: never picked automatically
    }


def cards(video_ids: list[int]) -> dict[int, dict]:
    """Display details for library videos by id, with whether the file is there now."""
    if not video_ids:
        return {}
    ids = sorted(set(video_ids))
    out = {}
    INDEX.refresh()  # which videos have text over the picture
    with db.connect() as c:
        marks = ",".join("?" * len(ids))
        for r in c.execute(f"SELECT id, file_path, file_name, duration_sec, width, height, category, subcategory, "
                           f"scene, status, favourite_at IS NOT NULL AS favourite FROM videos WHERE id IN ({marks})", ids):
            v = dict(r)
            tags = [t["tag"] for t in c.execute(
                "SELECT tag FROM video_tags WHERE video_id=? AND kind IN ('suggested','object') ORDER BY kind DESC, pos "
                "LIMIT 8", (v["id"],))]
            card = video_card({**v, "tags": tags})
            card["exists"] = os.path.exists(v["file_path"])
            out[v["id"]] = card
    return out
