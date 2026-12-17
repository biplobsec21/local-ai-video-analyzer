"""Footage that means about the same as a search, said in other words: "calm sea at evening" finds "ocean at sunset".

Used by the search of Footage Analyzer and of Reel Generator's footage panel, below what has the exact words. What each
clip means is kept by Topic Search (topics/meaning.py); without its model nothing is added and searching stays as it was."""

import logging

from . import db
from .topics.index import index
from .topics.meaning import meaning
from .topics.text import words

log = logging.getLogger(__name__)

MOST = 60    # clips
FALL = 0.15  # how much less alike than the best one: a clear search has good answers, and then the vague ones only distract


def find(q: str, status: str = "all", category: str = "", folder: str = "", most: int = MOST) -> list[int]:
    """Ids of analyzed videos, the closest first. Those the words find already are left out."""
    q = " ".join(q.split()).lstrip("#")
    if not any(len(w) > 1 and not w.isdigit() for w in words(q)):  # a number, or the first letter being typed
        return []
    try:
        index.refresh(("footage",))
        meaning.wake()  # clips analyzed since are prepared for the next search
        found = meaning.alike(q, "footage")
    except Exception:  # an extra: never let Topic Search's database break searching by words
        log.exception("search by meaning failed")
        return []
    if not found:
        return []
    least = found[0][0] - FALL
    allowed = set(db.list_ids(status, category, folder)) - set(db.list_ids(status, category, folder, q))
    return [i for a, i in found if a >= least and i in allowed][:most]
