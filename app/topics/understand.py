"""What a search is about: the topics in it, the scholar, and the words left over.

A name is recognised as it is written, then by how it sounds, then with a typing mistake in it. An ordinary word that
the databases are full of is never bent into a topic that happens to sound like it."""

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

from .dictionary import TOPICS
from .text import alike, sound, stem, words

LONGEST = 6  # words in a name
FILLER = set("""a about all allah god am an and any are as at be best by can clip clips content contents could did do does find for from
get give good had has have help her him his how i if im in into is it its just kind like lecture lectures list me more most my need no not never of on one only or
our please quote quotes reel reels related relevant say says search she shorts short show so some someone something speak speaking speaks speech
such suggest suggestion suitable talk talking talks tell than that the their them then there these they thing things this those to today
tonight topic topics tomorrow up us use video videos want was we what when where which who whose why will with without would you your hook hooks
footage story stories virtue virtues benefit benefits importance fojilot fazilat ফজিলত ফযীলত নিয়ে islam islamic muslim muslims bayan waz jonno niye somporke er ki""".split())


@dataclass
class Understood:
    topics: list[str] = field(default_factory=list)       # ids, in the order they were written
    heard: dict[str, str] = field(default_factory=dict)   # id -> the words it was recognised from
    words: list[str] = field(default_factory=list)        # what isn't a topic, a scholar or a filler
    scholar: int | None = None


@lru_cache(maxsize=1)
def _names() -> tuple[dict, dict, list, dict]:
    exact: dict[tuple, str] = {}
    leads: dict[tuple, str] = {}
    by_sound: dict[str, list] = {}
    single = []
    for t in TOPICS.values():
        for n in (t.name.split(" (")[0], *t.names, *t.asks):
            ws = words(n)
            if not ws:
                continue
            exact.setdefault(tuple(stem(w) for w in ws), t.id)
            bones, letters = sound(ws)
            if len(bones) >= 3:
                by_sound.setdefault(bones, []).append((letters, t.id))
            if len(letters) >= 5:
                single.append((letters, t.id))
    for t in TOPICS.values():  # "a man who killed 99 people": what is said about a topic leads to it too
        for n in t.said:
            if len(ws := words(n)) > 1:
                leads.setdefault(tuple(stem(w) for w in ws), t.id)
    return exact, by_sound, single, leads


def _by_ear(ws: list[str]) -> tuple[str, float] | None:
    _, by_sound, single, _ = _names()
    bones, letters = sound(ws)
    best = None
    if len(bones) >= 3:
        for known, tid in by_sound.get(bones, ()):
            r = alike(letters, known)
            if r >= 0.6 and (not best or r > best[1]):
                best = (tid, r)
    if not best and len(letters) >= 5:
        for known, tid in single:  # a letter missing or swapped
            if abs(len(known) - len(letters)) <= 2 and known[0] == letters[0]:
                r = alike(letters, known)
                if r >= 0.84 and (not best or r > best[1]):
                    best = (tid, r)
    return best


def _scholar(ws: list[str], people: list[dict]) -> tuple[int, int, int] | None:
    """(scholar id, first word, after the last) when a scholar is named: the whole name, or the last part of it."""
    found = None
    for p in people:
        name = [w for w in words(p["name"]) if w not in {"dr", "sheikh", "shaykh", "mufti", "ustadh", "imam"}]
        for part in {tuple(name), tuple(name[-2:]), tuple(name[-1:]), tuple(name[:1])}:
            if not part or (len(part) == 1 and len(part[0]) < 4):
                continue
            bones, letters = sound(list(part))
            for i in range(len(ws) - len(part) + 1):
                here = ws[i:i + len(part)]
                b, l = sound(here)
                same = tuple(here) == part or (len(bones) >= 3 and b == bones and alike(l, letters) >= 0.7)
                if same and len(part) == 1 and len(name) > 1 and tuple(stem(w) for w in here) in _names()[0]:
                    continue  # "umar" is somebody else too
                if same and (not found or len(part) > found[2] - found[1]):
                    found = (p["id"], i, i + len(part))
    return found


def understand(q: str, common: Callable[[str], bool], people: list[dict] = ()) -> Understood:
    """common(word): is this an everyday word in the databases?"""
    out = Understood()
    ws = words(q)[:40]
    who = _scholar(ws, list(people)) if people else None
    if who:
        out.scholar = who[0]
        while who[1] and ws[who[1] - 1] in {"dr", "sheikh", "shaykh", "mufti", "ustadh", "imam", "by"}:
            who = (who[0], who[1] - 1, who[2])
        ws = ws[:who[1]] + ["|"] + ws[who[2]:]
    exact, _, _, leads = _names()

    def take(i: int, n: int) -> str | None:
        part = ws[i:i + n]
        if "|" in part or len(part) < n:
            return None
        if tid := exact.get(tuple(stem(w) for w in part)):
            return tid
        if part[0] in FILLER or part[-1] in FILLER:
            return None
        if all(w in FILLER or common(w) for w in part):
            return None  # plain words, spelled right
        found = _by_ear(part)
        return found[0] if found else None

    i = 0
    while i < len(ws):
        for n in range(min(LONGEST, len(ws) - i), 0, -1):
            if tid := take(i, n):
                if tid not in out.topics:
                    out.topics.append(tid)
                    out.heard[tid] = " ".join(ws[i:i + n])
                i += n
                break
        else:
            for n in range(min(LONGEST, len(ws) - i), 1, -1):  # these words are still looked for as well
                tid = leads.get(tuple(stem(w) for w in ws[i:i + n]))
                if tid and tid not in out.topics:
                    out.topics.append(tid)
                    out.heard[tid] = " ".join(ws[i:i + n])
            if ws[i] != "|" and ws[i] not in FILLER and (len(ws[i]) > 1 or not ws[i].isascii()):
                out.words.append(ws[i])
            i += 1
    return out
