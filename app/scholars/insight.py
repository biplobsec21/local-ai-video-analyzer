"""What a talk is about: its topic, a summary, the key points and the lines worth quoting, from its transcript.

Text only, with the same local model as the captions. That model is small, so it is never asked to write a quote:
the transcript is given to it as numbered sentences, it answers with numbers, and the quote is copied from the
transcript with its times. A long talk is read in parts, each with its own title, summary and quotes.
"""

import re

from .. import config
from ..seo import _chat

# The topics a talk can be filed under (the model picks from these, so the list on the page stays short).
TOPICS = {
    "belief": "faith, Allah's names and oneness, angels, destiny",
    "quran": "a verse or surah explained, reciting or memorising the Quran",
    "prophet_and_sunnah": "the Prophet Muhammad, his life, hadith, following the sunnah",
    "prophets_and_history": "earlier prophets, companions, Islamic history, stories",
    "prayer": "salah, wudu, adhan, mosque, Friday, night prayer",
    "dua_and_dhikr": "supplication and remembering Allah",
    "ramadan_and_fasting": "fasting, Ramadan, Laylat al-Qadr, Eid",
    "charity_and_zakat": "giving, zakat, helping the poor",
    "hajj_and_umrah": "pilgrimage, Makkah, Madinah",
    "death_and_hereafter": "death, the grave, the Day of Judgement, Paradise, Hell",
    "repentance_and_sins": "sin, tawbah, forgiveness, temptation, addiction",
    "character": "manners, honesty, pride, anger, envy, backbiting, kindness",
    "patience_and_hardship": "trials, sadness, anxiety, trust in Allah, gratitude, hope",
    "marriage_and_family": "marriage, spouses, parents, children, relatives",
    "women": "hijab, questions and rights of women",
    "youth_and_society": "young people, friends, media, modern life, current affairs",
    "halal_and_haram": "rulings: food, money, riba, work, clothing, what is allowed",
    "other_religions": "comparing religions, debates, the Bible, atheism, converts, calling to Islam",
    "knowledge": "learning, scholars, intention, using time well",
    "other": "only if nothing above fits",
}

PART_TOKENS = 3200  # of transcript per request; num_ctx below also holds the instructions and the answer
NUM_CTX = 8192
QUOTE_WORDS = (6, 75)
QUOTES_PER_PART = 4
MIN_WORDS = 15  # fewer spoken words say nothing to summarise
MIN_WORDS_A_MINUTE = 35  # a talk has 100 or more; whisper hears a few made-up words in music and nasheeds
SENTENCE_END = re.compile(r"[.!?؟۔।…][\"'”’)\]]*$")
SENTENCE_WORDS = 40  # a run of speech without punctuation is cut about here

_str = {"type": "string"}
PART_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": _str,
        "title": _str,
        "key_points": {"type": "array", "items": _str, "minItems": 1, "maxItems": 5},
        "topic": {"type": "string", "enum": list(TOPICS)},
        "quotes": {
            "type": "array", "minItems": 1, "maxItems": QUOTES_PER_PART,
            "items": {"type": "object", "properties": {"point": _str, "first": {"type": "integer"},
                                                        "last": {"type": "integer"}},
                      "required": ["point", "first", "last"]},
        },
    },
    "required": ["summary", "title", "key_points", "topic", "quotes"],
}
WHOLE_SCHEMA = {
    "type": "object",
    "properties": {k: PART_SCHEMA["properties"][k] for k in ("summary", "title", "topic")}
    | {"key_points": {"type": "array", "items": _str, "minItems": 3, "maxItems": 8}},
    "required": ["summary", "title", "key_points", "topic"],
}

RULES = """- Write in English, whatever language the talk is in.
- Use only what is said. Do not add facts, names, verse numbers or rulings that are not there.
- The transcript was made by a machine: skip words that make no sense instead of guessing."""
FIELDS = """- summary: 1-3 sentences giving the lesson itself, as advice or fact. Never write "the speaker", "he" or "they".
- title: 3-10 words naming the main point. No quotation marks, no hashtags.
- key_points: short separate sentences, each one lesson from the talk, most important first. No repeats."""

PART_PROMPT = """This is the automatic transcript of {what}. Each sentence has a number.

{lines}

Answer with:
{fields}
- topic: the one that fits the main point best:
{topics}
- quotes: up to {quotes} passages someone would share on their own, the strongest first, from anywhere in the text.
  point: in a few words, what the passage teaches. first and last: the numbers of its first and last sentence
  (1-4 sentences in a row). It must be a complete thought: wisdom, advice, a reminder, the answer to a question.
  Never a greeting, a question without its answer, talk about the event, or half a story. Fewer is better than weak.

{rules}"""

WHOLE_PROMPT = """A long talk was summarised part by part:

{parts}

Now describe the whole talk. Answer with:
{fields}
- topic: the one that fits the whole talk best:
{topics}

{rules}"""


def sentences(segments: list[dict]) -> list[dict]:
    """Whisper's timed pieces, joined into sentences: {"start", "end", "text"}."""
    out: list[dict] = []
    open_ = False
    for s in segments:
        text = str(s.get("text") or "").strip()
        if not text:
            continue
        if open_:
            out[-1]["text"] += f" {text}"
            out[-1]["end"] = s["end"]
        else:
            out.append({"start": s["start"], "end": s["end"], "text": text})
        open_ = not SENTENCE_END.search(text) and len(out[-1]["text"].split()) < SENTENCE_WORDS
    return out


def tokens(text: str) -> int:
    """About how many tokens the model needs: ~4 letters each in English, close to one each in other scripts."""
    plain = sum(1 for c in text if c.isascii())
    return plain // 4 + (len(text) - plain) + 4


def parts(lines: list[dict]) -> list[list[dict]]:
    """The sentences in groups that fit one request, about the same size, so no tiny last part."""
    sizes = [tokens(s["text"]) for s in lines]
    total = sum(sizes)
    count = max(1, -(-total // PART_TOKENS))
    out: list[list[dict]] = [[]]
    used = 0
    for s, size in zip(lines, sizes, strict=True):
        if out[-1] and len(out) < count and used >= total * len(out) / count:
            out.append([])
        out[-1].append(s)
        used += size
    return out


def _text(value: object, limit: int) -> str:
    return " ".join(str(value or "").split()).strip().strip("\"“”").strip()[:limit]


def _points(value: object, limit: int) -> list[str]:
    seen, out = set(), []
    for p in value if isinstance(value, list) else []:
        p = _text(p, 300)
        key = re.sub(r"\W+", "", p.lower())
        if len(p) > 5 and key not in seen:
            seen.add(key)
            out.append(p)
    return out[:limit]


def _quotes(value: object, lines: list[dict]) -> list[dict]:
    """The chosen passages, copied from the transcript. Numbers that don't exist and overlaps are dropped."""
    out, taken = [], set()
    for q in value if isinstance(value, list) else []:
        try:
            first, last = int(q["first"]) - 1, int(q["last"]) - 1
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= first <= last < len(lines):
            continue
        last = min(last, first + 3)
        while last > first and len(" ".join(s["text"] for s in lines[first:last + 1]).split()) > QUOTE_WORDS[1]:
            last -= 1
        text = " ".join(s["text"] for s in lines[first:last + 1])
        if not QUOTE_WORDS[0] <= len(text.split()) or taken & set(range(first, last + 1)):
            continue
        taken |= set(range(first, last + 1))
        out.append({"first": first, "last": last, "point": _text(q.get("point"), 120)})
    # Passages right after each other are one thought cut in two: join them while they stay short
    for q in sorted(out, key=lambda q: q["first"]):
        before = next((b for b in out if b["last"] + 1 == q["first"]), None)
        if before and len(" ".join(s["text"] for s in lines[before["first"]:q["last"] + 1]).split()) <= QUOTE_WORDS[1]:
            before["last"] = q["last"]
            out.remove(q)
    return [{"start": lines[q["first"]]["start"], "end": lines[q["last"]]["end"], "point": q["point"],
             "text": " ".join(s["text"] for s in lines[q["first"]:q["last"] + 1])} for q in out[:QUOTES_PER_PART]]


def _topics() -> str:
    return "\n".join(f"    {k}: {v}" for k, v in TOPICS.items())


def _ask(prompt: str, schema: dict) -> dict:
    raw, _metrics = _chat(config.TEXT_MODEL, prompt, schema, temperature=0.2, num_predict=1100, num_ctx=NUM_CTX)
    return {"title": _text(raw.get("title"), 120), "summary": _text(raw.get("summary"), 900),
            "topic": raw.get("topic") if raw.get("topic") in TOPICS else "other", "raw": raw}


def repeats(segments: list[dict]) -> bool:
    """Whether most of it is the same words again and again: Whisper lost in music or in the wrong language."""
    words = " ".join(str(s.get("text") or "") for s in segments).lower().split()
    threes = list(zip(words, words[1:], words[2:]))
    return len(threes) >= 20 and len(set(threes)) < len(threes) * 0.5


def says_something(segments: list[dict], duration: float | None) -> bool:
    words = sum(len(str(s.get("text") or "").split()) for s in segments)
    if any("\u3040" <= c <= "\u9fff" for s in segments for c in str(s.get("text") or "")):
        words = sum(len(str(s.get("text") or "")) for s in segments) // 2  # Chinese and Japanese: no spaces
    return words >= MIN_WORDS and (not duration or words / (duration / 60) >= MIN_WORDS_A_MINUTE)


def analyze(segments: list[dict], duration: float | None = None, on_part=None) -> dict | None:
    """{"title", "summary", "topic", "points", "quotes", "parts"} of a talk, or None when too little is said.
    parts is empty for a talk short enough to read in one go. on_part(n, total) is called before each request."""
    lines = sentences(segments)
    if not says_something(segments, duration) or repeats(segments):
        return None
    groups = parts(lines)
    done = []
    for n, group in enumerate(groups, 1):
        if on_part:
            on_part(n, len(groups))
        what = "a short talk" if len(groups) == 1 else f"part {n} of {len(groups)} of a long talk"
        got = _ask(PART_PROMPT.format(
            what=what, lines="\n".join(f"{i}. {s['text']}" for i, s in enumerate(group, 1)), fields=FIELDS,
            topics=_topics(), quotes=QUOTES_PER_PART, rules=RULES), PART_SCHEMA)
        done.append({"start": group[0]["start"], "end": group[-1]["end"], **got,
                     "points": _points(got["raw"].get("key_points"), 5), "quotes": _quotes(got["raw"].get("quotes"), group)})
    whole = done[0]
    points = whole["points"]
    if len(done) > 1:
        told = "\n\n".join(f"Part {n}: {p['title']}\n{p['summary']}\n" + "\n".join(f"- {x}" for x in p["points"][:3])
                           for n, p in enumerate(done, 1))
        whole = _ask(WHOLE_PROMPT.format(parts=told, fields=FIELDS, topics=_topics(), rules=RULES), WHOLE_SCHEMA)
        points = _points(whole["raw"].get("key_points"), 8)
    return {
        "title": whole["title"], "summary": whole["summary"], "topic": whole["topic"], "points": points,
        "quotes": [q for p in done for q in p["quotes"]],
        "parts": [{k: p[k] for k in ("start", "end", "title", "summary")} for p in done] if len(done) > 1 else [],
    }
