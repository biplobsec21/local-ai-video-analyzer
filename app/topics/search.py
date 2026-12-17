"""Find and rank what suits a topic.

Every video gets a number from 0 to 1 for how much it is about what was asked: named in the title counts most, then the
summary and key points, then how often it is said for the length of the talk. Things people say about a topic without
naming it add a little. With two topics, what is about both comes before what is about one."""

import json
import math
import re
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache

from .dictionary import TOPICS
from .index import KINDS, Doc, _open, index
from .text import flat, stem, words
from .understand import Understood

TITLE, SUMMARY, TAGS = 0.85, 0.6, 0.4
SAID_FIRST, SAID_MOST = 0.12, 0.6
STRONG, GOOD = 0.72, 0.42
LEAST = 0.15  # below this it only happens to contain the word
UNSURE = 0.7  # a match with a suggested topic is good at best: nobody asked for that topic
GUESS = 0.5  # how much the topics the AI suggested count next to what was asked for
CLOSER = (1.0, 0.85, 0.7)  # its first suggestion fits best


@dataclass(frozen=True)
class Want:
    """One thing looked for: a topic, or a word that isn't one."""
    label: str
    names: tuple[str, ...]
    said: tuple[str, ...] = ()
    seen: tuple[str, ...] = ()
    filed: tuple[str, ...] = ()
    weight: float = 1.0
    written: tuple[tuple[str, str], ...] = ()  # (as compared, as written) of said and seen
    guess: bool = False  # suggested by the AI: any one of these will do
    extra: bool = False  # nice to have: raises what has it, and isn't missed where it is absent
    other: re.Pattern | None = None  # what has the name in it but is something else, such as a chapter of the Quran: quoting
    # Surah Al-Isra isn't talking about Shab-e-Meraj


SURAH = r" (?:surah|surat|sura|suratul|surahtul|سوره|সূরা|সুরা) (?:(?:al|a|an|ar|at|az|ad|adh|ash|ul) )?"


def _other(names: tuple[str, ...], others: tuple[str, ...], chapters: bool) -> re.Pattern | None:
    parts = [re.escape(o[:-1]) for o in others]
    if chapters:
        parts.append(f"{SURAH}(?:{'|'.join(re.escape(n.strip()) for n in names)})")
    return re.compile(f"(?:{'|'.join(parts)})(?= )") if parts else None


def without_others(text: str, w: Want) -> str:
    return w.other.sub(" ", text) if w.other else text


def named(text: str, w: Want) -> bool:
    return any(n in text for n in w.names) and (not w.other or any(n in without_others(text, w) for n in w.names))


@lru_cache(maxsize=512)
def topic_want(tid: str, weight: float = 1.0, guess: bool = False) -> Want:
    t = TOPICS[tid]
    once = lambda xs: tuple(dict.fromkeys(f for x in xs if len(f := flat(x)) > 2))
    names = once(t.names)
    return Want(t.name, names, once(t.said), once(t.seen), t.filed, weight,
                tuple((flat(x), x) for x in (*t.said, *t.seen)), guess, other=_other(names, once(t.others), t.group != "quran"))


def wants(u: Understood, also: Iterable[str] = ()) -> list[Want]:
    out = [topic_want(t) for t in u.topics]
    guesses = [t for t in also if t not in u.topics]
    out += [topic_want(t, w, True) for t, w in zip(guesses, CLOSER)]
    if u.words:
        # next to a topic, the other words only help to order what is about it
        each = (0.3 if out else 1.0) / math.sqrt(len(u.words))
        out += [Want(w, (flat(w),), seen=(flat(w),), weight=each, extra=not u.topics and bool(guesses)) for w in u.words]
        if len(u.words) > 1:
            out.append(Want(" ".join(u.words), (flat(" ".join(u.words)),), weight=each, extra=True))
    return out


def _sure(parts: Iterable[float]) -> float:
    left = 1.0
    for p in parts:
        left *= 1 - p
    return 1 - left


def _score(d: Doc, w: Want) -> tuple[float, dict]:
    """(how much it is about this, what that is based on)"""
    everything = d.all
    title, tags, summary, body = d.title, d.tags, d.summary, d.body
    here = [n for n in w.names if n in everything]
    if here and w.other and w.other.search(everything):
        title, tags, summary, body = (without_others(x, w) for x in (title, tags, summary, body))
        here = [n for n in here if any(n in x for x in (title, tags, summary, body))]
    why: dict = {}
    written = dict(w.written)
    parts = []
    if here:
        if any(n in title for n in here):
            parts.append(TITLE)
            why["title"] = True
        if any(n in summary for n in here):
            parts.append(SUMMARY if d.kind != "posts" else 0.5)
            why["summary"] = True
        if any(n in tags for n in here):
            parts.append(TAGS)
            why["tags"] = True
        times = sum(body.count(n) for n in here if not any(n != o and n in o for o in here))
        if times and d.kind != "moments":
            per = times / max(1.0, d.size / 150)  # about a minute of talking
            parts.append(min(SAID_MOST, SAID_FIRST + 0.1 * math.log2(1 + times) + 0.14 * min(per, 2)))
            why["said"] = times
        elif times:
            parts.append(0.25)  # the talk a quote comes from is about it
            why["talk"] = True
    around = [s for s in w.said if s in everything]
    if d.kind == "footage":
        shown = [s for s in w.seen if s in d.title or s in d.tags or s in d.summary]
        if shown:
            parts.append(min(0.8, sum(0.3 if s in d.title else 0.17 for s in shown)))
            why["seen"] = [written.get(s, s.strip()) for s in shown[:4]]
    if around:
        parts.append(min(0.4, 0.14 * len(around)))
        why["around"] = [written.get(s, s.strip()) for s in around[:3]]
    if parts and d.extra.get("topic") in w.filed:
        parts.append(0.1)
    return _sure(parts), why


def rank(looked: list[Want], kind: str, scholar: int | None = None, keep: Callable[[Doc], bool] | None = None,
         near: dict | None = None) -> list[tuple[float, Doc, dict]]:
    """The best first. near: {id: match} of what means about the same (meaning.py); it raises what the words found, and
    adds what they didn't."""
    sure = [w for w in looked if not w.guess]
    guesses = [w for w in looked if w.guess]
    total = sum(w.weight for w in sure if not w.extra)
    part = 0.0 if not guesses else GUESS if total else 1.0
    total += part
    least = LEAST * 0.8 if any(w.said for w in looked) else 0.3  # plain words alone: more than one of them in passing
    if not total:
        return []
    if kind == "footage":
        least = 0.3  # one small thing in the picture is not a match
    found, seen = [], set()
    for d in list(index.docs[kind].values()):
        if scholar and d.extra.get("scholar_id") != scholar or keep and not keep(d):
            continue
        score, hit, why = 0.0, 0.0, {}
        for w in sure:
            s, y = _score(d, w)
            if s >= LEAST:
                score += s * w.weight
                hit += 0 if w.extra else w.weight
                if len(y) > len(why) or not why:
                    why = {**y, "about": w.label}
        near_by = [(s * w.weight, y, w) for w in guesses for s, y in [_score(d, w)] if s >= LEAST]
        if near_by:
            s, y, w = max(near_by, key=lambda x: x[0])
            score += part * min(1.0, s + 0.05 * (len(near_by) - 1)) * (UNSURE if part == 1.0 else 1.0)
            hit += part
            if not why or part == 1.0:
                why = {**y, "about": w.label}
        alike = near.get(d.id) if near else None
        if not hit and not alike:
            continue
        score = min(1.0, score / total * (0.55 + 0.45 * hit / total))
        if alike and score < alike:
            why = {**why, "meaning": True}
        if alike:
            score = _sure((max(score, alike), 0.4 * min(score, alike)))
        if score >= least:
            found.append((score, d, why))
    found.sort(key=lambda x: (-x[0], -(x[1].extra.get("views") or 0), str(x[1].id)))
    out = []
    near: dict[tuple, list[set]] = {}
    for f in found:
        same = _same(f[1])
        if same and seen & same or _again(f[1], near):
            continue
        seen |= same
        out.append(f)
    return out


def _same(d: Doc) -> set:
    """What tells that two results are the same thing, saved twice. Clips that look alike are still two clips."""
    if d.kind == "footage":
        return set()
    if d.kind == "moments":
        return {d.summary[:90]}
    out = {(d.title, int((d.extra.get("seconds") or 0) / 3))} if d.title.strip() else set()
    if len(d.body) > 80:
        out.add(d.body[:80])
    return out


def _again(d: Doc, near: dict[tuple, list[set]]) -> bool:
    """The same talk posted twice, or a quote from it: as long (or at the same time), by the same scholar, in nearly the
    same words. Two recordings are never written down exactly alike."""
    at, text = {"talks": (d.extra.get("seconds"), d.body), "moments": (d.extra.get("start"), d.summary)}.get(d.kind, (None, ""))
    if at is None or len(text) < 60:
        return False
    said, slot = set(text.split()), int(at / 3)
    for i in (slot - 1, slot, slot + 1):
        for other in near.get((d.extra["scholar_id"], i), ()):
            if len(said & other) >= 0.75 * len(said | other):
                return True
    near.setdefault((d.extra["scholar_id"], slot), []).append(said)
    return False


def level(score: float) -> str:
    return "strong" if score >= STRONG else "good" if score >= GOOD else "some"


def moments_in(kind: str, docs: list[Doc], looked: list[Want]) -> dict:
    """Where in each talk or download it is said: the sentence with the most of it, and its time."""
    c = _open({"talks": "scholars.db", "posts": "topics.db"}[kind])
    if not c or not docs:
        return {}
    marks, out = ",".join("?" * len(docs)), {}
    with closing(c):
        if kind == "talks":
            rows = c.execute(f"SELECT id, segments_json FROM talks WHERE id IN ({marks})", [d.id for d in docs]).fetchall()
        else:
            by = {d.extra["path"]: d.id for d in docs}
            rows = [(by[p], text) for p, text in c.execute(f"SELECT path, segments_json FROM heard WHERE path IN ({marks})", list(by))]
    for key, text in rows:
        if best := _sentence(json.loads(text or "[]"), looked):
            out[key] = best
    return out


def _sentence(segs: list[dict], looked: list[Want]) -> dict | None:
    best = None
    plain = [flat(s.get("text")) for s in segs]
    for i, s in enumerate(segs):
        both = plain[i] + (plain[i + 1][1:] if i + 1 < len(segs) else " ")
        points = sum((1 + 0.5 * (n in plain[i])) * w.weight for w in looked for n in w.names if n in both and named(both, w))
        points += sum(0.4 * w.weight for w in looked for n in w.said if n in both)
        if points and (not best or points > best[0]):
            best = (points, i)
    if not best:
        return None
    i = best[1]
    long = len(segs[i]["text"].split()) > 6 or i + 1 >= len(segs)
    return {"start": segs[i]["start"], "text": segs[i]["text"] if long else f"{segs[i]['text']} {segs[i + 1]['text']}"}


def counts(scholar: int | None = None) -> dict[str, int]:
    """How many talks are about each topic, for browsing: it is in the title, the summary or the key points."""
    return _counts(index.version, scholar or 0)


@lru_cache(maxsize=32)
def _counts(_version: int, scholar: int) -> dict[str, int]:
    heads = [d.title + d.summary for d in list(index.docs["talks"].values()) if not scholar or d.extra["scholar_id"] == scholar]
    return {tid: sum(named(h, topic_want(tid)) for h in heads) for tid in TOPICS}


def file_number(q: str) -> str | None:
    """A file's number or name was pasted."""
    ws = words(q)
    long = [w for w in ws if w.isdigit() and len(w) >= 8]
    return long[0] if long and len(ws) <= 3 else None


def by_file(number: str, kind: str) -> list[tuple[float, Doc, dict]]:
    return [(1.0, d, {"file": True}) for d in index.docs[kind].values() if number in (d.extra.get("file") or "")]


__all__ = ["KINDS", "by_file", "counts", "file_number", "level", "moments_in", "rank", "stem", "topic_want", "wants"]
