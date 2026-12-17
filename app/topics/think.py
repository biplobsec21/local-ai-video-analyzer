"""Plain sentences ("my son doesn't listen to me"): the AI on this Mac picks the topics closest to them.

It only chooses from the dictionary. Asked freely what a search means, this small model makes things up (it took
Shab-e-Barat for a comedian), so names and spellings are never its job."""

import threading

from .. import config, gpu
from ..analyzer import AnalysisError, EngineUnavailable
from ..seo import _chat
from .dictionary import TOPICS

WAIT = 60  # seconds to wait for a talk or clip that is being analyzed
MOST = 3
KEEP = 500

_known: dict[str, list[str]] = {}
_lock = threading.Lock()


class Busy(Exception):
    pass


def _prompt(q: str, names: list[str]) -> str:
    return (f"These are the topics of a library of Islamic talks:\n{'; '.join(names)}\n\n"
            f'Somebody types this in the search box: "{q}"\n\n'
            f"What is their situation or question really about? Pick the 1 to {MOST} topics whose talks would help them most, "
            f"the closest first. Pick fewer rather than a topic that only loosely fits.")


def think(q: str) -> list[str]:
    key = " ".join(q.lower().split())
    with _lock:
        if key in _known:
            return _known[key]
    ids = {t.name: t.id for t in TOPICS.values()}
    schema = {"type": "object", "properties": {"topics": {"type": "array", "items": {"type": "string", "enum": list(ids)}, "maxItems": MOST}},
              "required": ["topics"]}
    if not gpu.model_lock.acquire(timeout=WAIT):
        raise Busy("The AI is busy with something long. The results here are by words only.")
    try:
        raw, _ = _chat(config.TEXT_MODEL, _prompt(q, list(ids)), schema, 0, 120, 4096)
    finally:
        gpu.model_lock.release()
    out = list(dict.fromkeys(ids[n] for n in raw.get("topics") or [] if n in ids))[:MOST]
    with _lock:
        if len(_known) >= KEEP:
            _known.pop(next(iter(_known)))
        _known[key] = out
    return out


__all__ = ["AnalysisError", "Busy", "EngineUnavailable", "think"]
