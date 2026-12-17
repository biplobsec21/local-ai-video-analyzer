"""HTTP API for Topic Search, under /api/topics. It only reads: nothing in any database is changed here."""

import logging

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..scholars import store as scholars
from . import search, think
from .dictionary import GROUPS, TOPICS
from .index import KINDS, Doc, index
from .understand import Understood, understand

log = logging.getLogger("analyzer.topics")
router = APIRouter(prefix="/api/topics", tags=["topic search"])

FIRST = {"talks": 6, "moments": 6, "footage": 10, "posts": 10, "mine": 5}  # how many of each on the first page
MAX_PAGE = 60


def _people() -> list[dict]:
    """Scholars who have talks, the one with the most first."""
    talks: dict[int, int] = {}
    for d in list(index.docs["talks"].values()):
        talks[d.extra["scholar_id"]] = talks.get(d.extra["scholar_id"], 0) + 1
    return sorted(({"id": s["id"], "name": s["name"], "talks": talks[s["id"]]} for s in scholars.scholars() if s["id"] in talks),
                  key=lambda s: -s["talks"])


@router.get("")
def browse(scholar: int = 0):
    """Every topic by group, with how many talks are about it (of one scholar, if given)."""
    index.refresh()
    n = search.counts(scholar or None)
    return {"groups": [{"id": g, "name": name, "topics": [{"id": t.id, "name": t.name, "talks": n[t.id], "when": t.when}
                                                          for t in TOPICS.values() if t.group == g]} for g, name in GROUPS.items()],
            "scholars": _people(), "have": {k: len(index.docs[k]) for k in KINDS}}


def _why(why: dict) -> list[str]:
    """Why it was found, in plain words."""
    out = []
    if why.get("file"):
        return ["This file"]
    if why.get("title"):
        out.append("What it says" if why.get("kind") == "moments" else "In the title")
    if why.get("said"):
        out.append("Said once" if why["said"] == 1 else f"Said {why['said']} times")
    if why.get("summary") and not why.get("title"):
        out.append("In the description" if why.get("kind") in ("footage", "posts", "mine") else "In the words" if why.get("kind") == "moments" else "A key point")
    if why.get("seen"):
        out.append("Shows " + ", ".join(why["seen"]))
    if why.get("tags") and not out:
        out.append("In the tags")
    if why.get("talk") and not out:
        out.append("The talk is about it")
    if why.get("around") and len(out) < 3:
        out.append("Mentions " + ", ".join(why["around"]))
    return out[:3]


def _item(score: float, d: Doc, why: dict, said: dict | None = None) -> dict:
    x = {k: v for k, v in d.extra.items() if k not in ("path", "scholar_id")}
    out = {"kind": d.kind, "id": d.id, **x, "match": round(score * 100), "level": search.level(score), "why": _why({**why, "kind": d.kind})}
    if d.kind in ("talks", "moments"):
        talk = x.get("talk", d.id)
        out |= {"picture": f"/api/scholars/talks/{talk}/thumb", "play": f"/api/scholars/talks/{talk}/stream", "open": f"/scholars?talk={talk}"}
        if said:
            out["said"] = said
    elif d.kind == "footage":
        out |= {"picture": f"/api/videos/{d.id}/thumb", "play": f"/api/videos/{d.id}/stream"}
    elif d.kind == "posts":
        out |= {"picture": f"/api/download/files/{x['cover']}" if x.get("cover") else None, "play": f"/api/from-downloads/play/{d.id}"}
    elif x.get("project"):
        out["open"] = f"/reel-generator#/p/{x['project']}"
        out["picture"] = x.get("picture") or f"/api/reel-generator/projects/{x['project']}/thumbnail.jpg"
    return out


def _ids(text: str) -> list[str]:
    return [t for t in dict.fromkeys(text.split(",")) if t in TOPICS]


@router.get("/search")
def find(q: str = Query("", max_length=300), topic: str = Query("", max_length=300), also: str = Query("", max_length=300),
         without: str = Query("", max_length=300), scholar: int = 0, kind: str = "", page: int = 1, size: int = 30):
    """What suits the text. topic: topics picked by hand; also: topics the AI suggested; without: topics taken off."""
    index.refresh()
    people = _people()
    u = understand(q, index.common, people) if q.strip() else Understood()
    off = set(_ids(without))
    u.topics = [t for t in dict.fromkeys([*_ids(topic), *u.topics]) if t not in off]
    more = [t for t in _ids(also) if t not in off and t not in u.topics]
    who = scholar or u.scholar
    number = search.file_number(q)
    looked = search.wants(u, more)

    kinds = [kind] if kind in KINDS else list(KINDS)
    size = max(1, min(size, MAX_PAGE))
    found, at = {}, (max(1, page) - 1) * size
    for k in KINDS:
        if number:
            found[k] = search.by_file(number, k)
        elif who and k not in ("talks", "moments"):
            found[k] = []  # only talks have a scholar
        elif not looked and who and k == "talks":
            found[k] = [(0.0, d, {}) for d in index.docs[k].values() if d.extra["scholar_id"] == who]
            found[k].sort(key=lambda x: not x[1].extra["read"])  # analyzed ones first: the others have no summary yet
        else:
            found[k] = search.rank(looked, k, who)
    show = {k: found[k][at:at + size] if kind in KINDS else found[k][:FIRST[k]] for k in kinds}
    said = search.moments_in([d.id for _, d, _ in show.get("talks", [])], looked)
    best = None
    if kind not in KINDS and not number and looked:
        tops = [found[k][0] for k in ("talks", "posts", "footage") if found[k]]
        top = next((t for t in tops if t[0] >= search.GOOD), None)
        if top:
            best = _item(*top, said.get(top[1].id) if top[1].kind == "talks" else None)
    return {
        "understood": {
            "topics": [{"id": t, "name": TOPICS[t].name, "from": u.heard.get(t), "suggested": False} for t in u.topics]
            + [{"id": t, "name": TOPICS[t].name, "from": None, "suggested": True} for t in more],
            "words": u.words, "scholar": next(({"id": s["id"], "name": s["name"]} for s in people if s["id"] == who), None),
            "file": number},
        # a sentence the dictionary knows little of: worth asking the AI (POST /think)
        "unsure": bool(u.words) and not number and not more and not off and (not u.topics or len(u.words) >= 2),
        "totals": {k: len(v) for k, v in found.items()},
        "strong": {k: sum(x[0] >= search.STRONG for x in v) for k, v in found.items()},
        "best": best,
        "items": {k: [_item(s, d, y, said.get(d.id) if k == "talks" else None) for s, d, y in v] for k, v in show.items()},
    }


class Ask(BaseModel):
    q: str = Field(min_length=1, max_length=300)


@router.post("/think")
def ask(req: Ask):
    """The topics the AI on this Mac finds closest to a sentence. It may wait for a talk that is being analyzed."""
    try:
        return {"topics": [{"id": t, "name": TOPICS[t].name} for t in think.think(req.q)]}
    except think.Busy as e:
        raise HTTPException(503, str(e)) from e
    except think.EngineUnavailable as e:
        raise HTTPException(503, f"{e} The results here are by words only.") from e
    except think.AnalysisError as e:
        log.warning("topics of %r: %s", req.q, e)
        raise HTTPException(502, "The AI gave no answer. The results here are by words only.") from e
