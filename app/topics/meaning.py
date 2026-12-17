"""Search by meaning: finds "my heart feels far from God" in a talk that says it in other words, or in another language.

A small model turns each talk, quote, clip and download into a list of numbers (a vector): what means about the same gets
about the same numbers. They are made in the background when the page is used, kept in topics.db, and made again only
when the text changes. Without the model everything else still works, by words."""

import hashlib
import logging
import math
import threading
from array import array
from functools import lru_cache

import httpx

from .. import config, gpu
from ..analyzer import AnalysisError, EngineUnavailable
from . import store
from .index import Doc, index

log = logging.getLogger("analyzer.topics")

SIZE = 256       # numbers in a vector: the model is made to be cut to this
LONGEST = 1500   # characters of a text
BATCH = 32       # texts at a time, so that other AI jobs get their turn in between
RETRY = 300      # seconds before trying again when the model can't be used
KINDS = ("talks", "moments", "footage", "posts")
# How alike something is to be shown at all, and to be surely about it. Measured on the library: what has nothing to do
# with it stays under the first. Quotes are short, and short texts are all a bit alike.
ALIKE = {"talks": (0.44, 0.62), "moments": (0.49, 0.68), "footage": (0.44, 0.62), "posts": (0.44, 0.62)}
LEAST, MOST = 0.35, 0.8  # the match these two stand for
MANY = 40        # of each kind by meaning alone


def embed(texts: list[str]) -> list[array]:
    try:
        res = httpx.post(f"{config.OLLAMA_URL}/api/embed", timeout=60,
                         json={"model": config.EMBED_MODEL, "input": texts, "dimensions": SIZE, "keep_alive": "5m"})
    except httpx.ConnectError as e:
        raise EngineUnavailable("Ollama is not running.") from e
    except httpx.HTTPError as e:
        raise AnalysisError(f"The model did not answer: {type(e).__name__}") from e
    if res.status_code == 404:
        raise EngineUnavailable(f"The model is not installed. Run: ollama pull {config.EMBED_MODEL}")
    if "wrong number of tensors" in res.text:
        raise EngineUnavailable("This Ollama can't load the model. Run: python3 scripts/fix_embeddinggemma.py")
    if res.status_code != 200:
        raise AnalysisError(f"Ollama error {res.status_code}: {res.text[:200]}")
    return [array("f", v) for v in res.json()["embeddings"]]


def text_of(d: Doc) -> str:
    """What stands for it, written the way the model was taught."""
    x = d.extra
    if d.kind == "moments":
        title, text = x["title"], x.get("talk_title")
    elif d.kind == "footage":
        title, text = x["title"], f"{x.get('text') or ''} {d.tags}"
    elif d.kind == "posts":
        title, text = x["title"], f"{x.get('text') or ''} {d.body}"
    else:
        title, text = x["title"], x.get("text") or d.body
    return f"title: {title or 'none'} | text: {' '.join((text or '').split())}"[:LONGEST]


class Meaning:
    def __init__(self) -> None:
        self.vectors: dict[str, array] = {}
        self.error: str | None = None
        self._of: dict[tuple, tuple] = {}  # (kind, id) -> (version, name of its vector)
        self._loaded, self._loading = False, threading.Lock()
        self._stop, self._wake = threading.Event(), threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="topics-meaning", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        """The page is used: look for what is new."""
        self._wake.set()

    def _name(self, d: Doc) -> str:
        known = self._of.get((d.kind, d.id))
        if not known or known[0] != d.version:
            known = (d.version, hashlib.sha1(f"{config.EMBED_MODEL} {SIZE} {text_of(d)}".encode()).hexdigest())
            self._of[(d.kind, d.id)] = known
        return known[1]

    def _load(self) -> None:
        with self._loading:
            if not self._loaded:
                self.vectors = {k: array("f", v) for k, v in store.vectors().items()}
                self._loaded = True

    def missing(self) -> dict[str, Doc]:
        self._load()
        return {n: d for k in KINDS for d in list(index.docs[k].values()) if (n := self._name(d)) not in self.vectors}

    def make(self) -> bool:
        """Make what is missing. False: it could not be done now."""
        todo = list(self.missing().items())
        for i in range(0, len(todo), BATCH):
            part = todo[i:i + BATCH]
            with gpu.model_lock:
                if self._stop.is_set():
                    return False
                try:
                    made = embed([text_of(d) for _, d in part])
                except AnalysisError as e:
                    if str(e) != self.error:
                        log.warning("search by meaning: %s", e)
                    self.error = str(e)
                    return False
            new = {n: v for (n, _), v in zip(part, made)}
            store.save_vectors({n: v.tobytes() for n, v in new.items()})
            self.vectors.update(new)
            self.error = None
            self._stop.wait(0.05)  # lets another job take the lock
        self.error = None
        return True

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                done = self.make()
            except Exception:  # the next visit tries again
                log.exception("search by meaning")
                done = False
            if not done:
                self._stop.wait(RETRY if self.error else 5)

    def near(self, q: str) -> dict[str, dict]:
        """{kind: {id: match from 0 to 1}} of what means about the same. Empty when the model can't be used."""
        out = {}
        for kind in KINDS:
            low, high = ALIKE[kind]
            found = self.alike(q, kind)
            if found is None:
                return {}
            out[kind] = {i: LEAST + (MOST - LEAST) * min(1.0, (a - low) / (high - low)) for a, i in found[:MANY]}
        return out

    def alike(self, q: str, kind: str) -> list[tuple[float, int | str]] | None:
        """(how alike, id) of one kind, the closest first. None when the model can't be used."""
        self._load()
        if not self.vectors:
            return None
        try:
            asked = _asked(" ".join(q.split()))
        except AnalysisError as e:
            self.error = str(e)
            return None
        found = []
        for d in list(index.docs[kind].values()):
            v = self.vectors.get(self._name(d))
            if v and (alike := math.sumprod(asked, v)) >= ALIKE[kind][0]:
                found.append((alike, d.id))
        return sorted(found, key=lambda x: -x[0])

    def status(self) -> dict:
        have = sum(len(index.docs[k]) for k in KINDS)
        left = len(self.missing())
        return {"ready": have > 0 and left < have * 0.02, "left": left, "all": have, "error": self.error}


@lru_cache(maxsize=256)
def _asked(q: str) -> array:
    """One short sentence takes a hundredth of a second, so it doesn't wait for its turn behind a long talk."""
    return embed([f"task: search result | query: {q}"])[0]


meaning = Meaning()
