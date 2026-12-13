"""Footage for each part of the narration.

1. keywords(): the local text model (Ollama) reads the transcript in batches and gives each segment a few
   English keywords for things that could be seen on screen, and a library category. English, because the
   library's tags are written in English by the vision model, whatever language is spoken.
2. rank(): those keywords are scored against every analyzed library video (status 'done'), using an
   in-memory index of tags, objects, atmosphere, category, subcategory, scene and description.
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
ORIENTATION_BONUS = 0.5
LENGTH_BONUS = 0.3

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


# ---------- 1. keywords from the local AI ----------

KEYWORD_SCHEMA = {
    "type": "object",
    "properties": {
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "category": {"type": "string", "enum": analyzer.CATEGORIES},
                },
                "required": ["index", "keywords", "category"],
            },
        }
    },
    "required": ["segments"],
}

PROMPT = """You choose stock footage for a narrated short video (a reel).
For EACH numbered line of the narration below, give 3 to 8 short English keywords (1-2 words each) naming
things a viewer could SEE on screen to illustrate that line: places, objects, people, actions, scenery,
time of day. Prefer concrete visual nouns over abstract ideas. Write the keywords in English even when the
narration is in another language. Also give the one library category that fits the line best.

Categories: {categories}

Lines marked "context" are only there to help you understand; do not answer for them.

Narration:
{lines}

Answer with one entry per numbered line, using its number as "index"."""


def keywords(segments: list[dict], only: set[int] | None = None) -> dict[int, dict]:
    """{segment index: {"keywords": [...], "category": str}}. Raises analyzer.EngineUnavailable when Ollama
    or the model is missing, analyzer.AnalysisError when the model answers badly twice."""
    wanted = [i for i in range(len(segments)) if only is None or i in only]
    out: dict[int, dict] = {}
    categories = ", ".join(f"{k} ({v})" for k, v in analyzer.CATEGORY_GUIDE.items())
    for b in range(0, len(wanted), BATCH):
        batch = wanted[b:b + BATCH]
        lines = []
        lo, hi = max(0, batch[0] - 1), min(len(segments) - 1, batch[-1] + 1)
        for i in range(lo, hi + 1):
            mark = f"{i}." if i in batch else "context:"
            lines.append(f"{mark} {segments[i]['text']}")
        raw, _ = seo._chat(config.TEXT_MODEL, PROMPT.format(categories=categories, lines="\n".join(lines)),
                           KEYWORD_SCHEMA, temperature=0.2, num_predict=200 * len(batch))
        for item in raw.get("segments") or []:
            try:
                i = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            if i not in batch:
                continue
            kws = []
            for k in item.get("keywords") or []:
                k = " ".join(str(k).lower().split())[:40]
                if k and k not in kws:
                    kws.append(k)
            cat = item.get("category") if item.get("category") in analyzer.CATEGORY_GUIDE else None
            out[i] = {"keywords": kws[:8], "category": cat}
        for i in batch:  # a line the model skipped: fall back to its own words
            out.setdefault(i, {"keywords": list(dict.fromkeys(words(segments[i]["text"])))[:6], "category": None})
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
        return (*tuple(row), *tuple(text))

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
                                   "subcategory, scene, description FROM videos WHERE status='done'"):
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
                    videos[v["id"]] = v
                for r in c.execute("SELECT t.video_id, t.kind, t.tag FROM video_tags t "
                                   "JOIN videos v ON v.id = t.video_id WHERE v.status='done'"):
                    v = videos.get(r["video_id"])
                    if v and r["kind"] in v["fields"]:
                        v["fields"][r["kind"]].append(words(r["tag"]))
            postings: dict[str, set[int]] = {}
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
    only)}. A video is in when its category is chosen OR it matches a topic. None when nothing is chosen."""
    footage = footage or {}
    cats, topics = set(footage.get("categories") or []), footage.get("topics") or []
    if not cats and not topics:
        return None
    INDEX.refresh()
    out = {vid: 0.0 for vid, v in INDEX.videos.items() if v["category"] in cats}
    for t in topics:
        w = words(t)
        if not w:
            continue
        for vid in set().union(*(INDEX.postings.get(x, set()) for x in w)):
            s = _score_keyword(INDEX.videos[vid], w)
            if s:
                out[vid] = max(out.get(vid, 0.0), s)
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
        if not matched and not in_focus:
            continue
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
        choice = next((o for o in options if o["video_id"] not in recent), options[0])
        picks[i] = choice["video_id"]
    return picks


# ---------- what can be chosen as a footage focus ----------

def focus_options(limit: int = 36) -> dict:
    """Library categories and the commonest words of its subcategories (waterfall, mosque, flower…), with how
    many analyzed videos each has, for the footage focus picker."""
    INDEX.refresh()
    cats = Counter(v["category"] for v in INDEX.videos.values() if v["category"])
    topic_count: Counter = Counter()  # by stem, so "flower" and "flowers" are one topic
    spelled: dict[str, Counter] = {}  # stem -> how it is written, to show the commonest form
    for v in INDEX.videos.values():
        seen = {w for w in re.split(r"[\W_]+", (v["subcategory"] or "").lower()) if len(w) > 2 and w not in STOP}
        for w in seen:
            spelled.setdefault(stem(w), Counter())[w] += 1
        topic_count.update({stem(w) for w in seen})
    return {
        "categories": [{"id": k, "count": cats.get(k, 0)} for k in analyzer.CATEGORIES],
        "topics": [{"id": spelled[s].most_common(1)[0][0], "count": n} for s, n in topic_count.most_common(limit) if n >= 2],
        "total": len(INDEX.videos),
    }


def focus_count(footage: dict) -> int:
    f = focus_videos(footage)
    return 0 if f is None else len(f)


# ---------- manual search ----------

def search(q: str = "", category: str = "", limit: int = 40, offset: int = 0) -> dict:
    """Analyzed library videos matching free text and/or a category (Footage Analyzer's search)."""
    INDEX.refresh()
    rows, total = db.list_videos(status="done", category=category, q=q, sort="newest", limit=limit, offset=offset)
    items = [video_card(r) for r in rows if os.path.exists(r["file_path"])]
    return {"items": items, "total": total, "offset": offset, "missing": len(rows) - len(items)}


def video_card(v: dict) -> dict:
    tags = v.get("tags")
    if isinstance(tags, dict):
        tags = [t for kind in ("suggested", "object") for t in tags.get(kind) or []]
    return {
        "id": v["id"], "file_name": v.get("file_name"), "duration": v.get("duration_sec"),
        "width": v.get("width"), "height": v.get("height"), "category": v.get("category"),
        "subcategory": v.get("subcategory"), "scene": v.get("scene"), "tags": (tags or [])[:8],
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
                           f"scene, status FROM videos WHERE id IN ({marks})", ids):
            v = dict(r)
            tags = [t["tag"] for t in c.execute(
                "SELECT tag FROM video_tags WHERE video_id=? AND kind IN ('suggested','object') ORDER BY kind DESC, pos "
                "LIMIT 8", (v["id"],))]
            card = video_card({**v, "tags": tags})
            card["exists"] = os.path.exists(v["file_path"])
            out[v["id"]] = card
    return out
