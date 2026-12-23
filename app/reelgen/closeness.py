"""How close in meaning two texts are, for the SEO: EmbeddingGemma (config.EMBED_MODEL, the model Topic Search
uses) turns a text into numbers, and texts that mean about the same get about the same numbers. It writes nothing;
the text model writes, and this picks among what it wrote and among the real searches:

- research(): each YouTube / Google search gets `near`, how close it is to what is said, and ranks higher for it,
  so "covering faults of others islam" comes before "hijab in islam" in a video about covering a believer's faults.
- rank_titles(): of the title options, the ones closest to what is said rank higher; one that says the same as
  another reel's title in other words ranks lower.
- checks(): "Title differs from your other reels" also catches a title that means the same as another reel's
  ("What Allah Told the Anxious Heart to Do" / "How Do You Overcome Anxiety? Allah Answers"): two videos that
  compete for one search.
- the note writer: of its drafts, the one closest to what is said.

Measured on 20 Dec 2026 (reel 270, the 213 titles in reels.db): a search about the video 0.47-0.65, about
something else 0.17-0.41; two titles for the same search 0.87-0.95, titles that are only related 0.80-0.85.

Without the model (Ollama stopped, model not pulled, SEO_MEANING=0) everything works as before, by words: each
function then answers None, and a failure is not tried again for RETRY seconds, so pages don't wait on it."""

import logging
import math
import threading
import time
from array import array
from collections import OrderedDict

import httpx

from .. import config

log = logging.getLogger("reelgen.closeness")

SIZE = 256         # numbers per text: the model is made to be cut to this (as in Topic Search)
TIMEOUT = 10.0     # seconds per request
BATCH = 64         # texts per request
RETRY = 120        # seconds before trying again after the model could not be used
KEEP = 5000        # texts remembered
TEXT_MAX = 1500    # characters of a text

SAID_FROM, SAID_TO = 0.35, 0.65  # closeness to what is said: from nothing to fully about it (see above)
TWIN = 0.87        # two titles this close compete for the same search

# How each kind of text is given to the model: what is said is a document, the rest is matched against it, and two
# titles are compared as sentences. (EmbeddingGemma's own prompts.)
PROMPTS = {
    "doc": "title: {name} | text: {text}",
    "query": "task: search result | query: {text}",
    "same": "task: sentence similarity | query: {text}",
}

_lock = threading.Lock()
_cache: OrderedDict[str, array] = OrderedDict()
_down_until = 0.0


def enabled() -> bool:
    return config.SEO_MEANING and bool(config.EMBED_MODEL) and time.time() >= _down_until


def _embed(texts: list[str]) -> list[array]:
    res = httpx.post(f"{config.OLLAMA_URL}/api/embed", timeout=TIMEOUT,
                     json={"model": config.EMBED_MODEL, "input": texts, "dimensions": SIZE, "keep_alive": "10m"})
    res.raise_for_status()
    return [array("f", v) for v in res.json()["embeddings"]]


def vectors(texts: list[str], kind: str = "query", name: str = "none") -> list[array] | None:
    """One vector per text, or None when the model can't be used. Remembered, so a title is sent once."""
    global _down_until
    if not texts or not enabled():
        return None
    full = [PROMPTS[kind].format(name=name or "none", text=" ".join(t.split())[:TEXT_MAX]) for t in texts]
    with _lock:
        missing = list(dict.fromkeys(t for t in full if t not in _cache))
    try:
        for i in range(0, len(missing), BATCH):
            part = missing[i:i + BATCH]
            got = _embed(part)
            with _lock:
                _cache.update(zip(part, got, strict=True))
                while len(_cache) > KEEP:
                    _cache.popitem(last=False)
    except (httpx.HTTPError, KeyError, ValueError) as e:
        _down_until = time.time() + RETRY
        log.warning("Meaning model (%s) not used for %ss: %s", config.EMBED_MODEL, RETRY, str(e)[:160])
        return None
    with _lock:
        out = [_cache.get(t) for t in full]
    return out if all(v is not None for v in out) else None


def alike(a: array, b: array) -> float:
    return math.sumprod(a, b)  # the vectors come normalised: this is the cosine


def to_said(b: dict, texts: list[str]) -> list[float] | None:
    """How close each text is to what is said in the reel (its narration, with the note and the name as its title),
    or None without the model or a narration."""
    said = b.get("text") or ""
    if not texts or not said:
        return None
    name = " - ".join(x for x in (b.get("name"), b.get("about")) if x)
    doc = vectors([said], "doc", name)
    found = vectors(texts, "query")
    if not doc or not found:
        return None
    return [alike(doc[0], v) for v in found]


def said_bonus(near: float | None, weight: float) -> float:
    """`weight` for a text fully about what is said, 0 for one about something else, in between on a straight line."""
    if near is None:
        return 0.0
    return weight * min(1.0, max(0.0, (near - SAID_FROM) / (SAID_TO - SAID_FROM)))


def twins(titles: list[str], others: list[str]) -> list[tuple[str, float] | None] | None:
    """For each title, the other reel's title that means the same (at least TWIN alike) and how alike, or None.
    None for all of them without the model."""
    others = [x for x in dict.fromkeys(others) if x]
    if not titles or not others:
        return [None] * len(titles) if titles else []
    mine, theirs = vectors(titles, "same"), vectors(others, "same")
    if not mine or not theirs:
        return None
    out: list[tuple[str, float] | None] = []
    for t, v in zip(titles, mine, strict=True):
        best = max(((alike(v, w), o) for o, w in zip(others, theirs, strict=True) if o != t), default=(0.0, ""))
        out.append((best[1], round(best[0], 3)) if best[0] >= TWIN else None)
    return out


def closest(text: str, others: list[str], n: int) -> list[str]:
    """The `n` of `others` that mean the most like `text`, the closest first; [] without the model."""
    others = [x for x in dict.fromkeys(others) if x]
    if not text or not others:
        return []
    v, theirs = vectors([text], "same"), vectors(others, "same")
    if not v or not theirs:
        return []
    ranked = sorted(zip(others, theirs, strict=True), key=lambda x: -alike(v[0], x[1]))
    return [o for o, _ in ranked[:n]]
