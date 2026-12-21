"""HTTP API for Topic Search, under /api/topics.

The other tools' databases are only read here. What is marked or kept on the page goes into topics.db (store.py)."""

import logging
from collections import Counter
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..scholars import store as scholars
from ..reelgen import routes as reels
from .. import transcribe
from . import search, store, think, trends
from .dictionary import GROUPS, TOPICS
from .index import KINDS, Doc, index, key_of
from .listen import listener
from .meaning import meaning
from .understand import Understood, understand
from .used import used

log = logging.getLogger("analyzer.topics")
router = APIRouter(prefix="/api/topics", tags=["topic search"])

FIRST = {"talks": 6, "moments": 6, "footage": 10, "posts": 10, "mine": 5}  # how many of each on the first page
MAX_PAGE = 60
LENGTHS = {"short": (0, 60), "medium": (60, 180), "long": (180, 10 ** 9)}  # seconds


def _people() -> list[dict]:
    """Scholars who have talks, the one with the most first."""
    talks: dict[int, int] = {}
    for d in list(index.docs["talks"].values()):
        talks[d.extra["scholar_id"]] = talks.get(d.extra["scholar_id"], 0) + 1
    return sorted(({"id": s["id"], "name": s["name"], "talks": talks[s["id"]]} for s in scholars.scholars() if s["id"] in talks),
                  key=lambda s: -s["talks"])


def _languages() -> list[dict]:
    """What is spoken in the videos, the most common first."""
    n = Counter(d.extra.get("language") for k in ("talks", "posts", "footage") for d in list(index.docs[k].values()))
    return [{"id": k, "name": transcribe.LANGUAGE_NAMES.get(k, k.upper()), "videos": v} for k, v in n.most_common() if k]


def _filter(new: bool, length: str, language: str, hooks: bool) -> Callable[[Doc], bool] | None:
    least, most = LENGTHS.get(length, (0, 0))

    def keep(d: Doc) -> bool:
        x = d.extra
        if hooks and not x.get("hook") or language and x.get("language") != language:
            return False
        if most:  # of the whole video, also for a quote: that is what a reel is made of
            long = x.get("long") if d.kind == "moments" else x.get("seconds")
            if long is None or not least <= long < most:
                return False
        return not new or d.kind != "mine" and not used.of(d)
    return keep if new or most or language or hooks else None


def _sorted(found: list[tuple], by: str) -> list[tuple]:
    """Newest or most viewed: only what suits it well, or the top would be what happens to mention it."""
    if by not in ("date", "views"):
        return found
    good = [f for f in found if f[0] >= search.GOOD] or found
    return sorted(good, key=lambda f: -(f[1].extra.get(by) or 0))


@router.get("")
def browse(scholar: int = 0):
    """Every topic by group, with how many talks are about it (of one scholar, if given)."""
    index.refresh()
    n = search.counts(scholar or None)
    meaning.wake()
    return {"collections": store.collections(), "groups": [{"id": g, "name": name, "topics": [{"id": t.id, "name": t.name, "talks": n[t.id], "when": t.when}
                                                          for t in TOPICS.values() if t.group == g]} for g, name in GROUPS.items()],
            "scholars": _people(), "languages": _languages(), "meaning": meaning.status(), "have": {k: len(index.docs[k]) for k in KINDS}}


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
    if why.get("meaning"):
        out.insert(0, "Similar meaning")
    if why.get("around") and len(out) < 3:
        out.append("Mentions " + ", ".join(why["around"]))
    return out[:3]


def _item(score: float, d: Doc, why: dict, said: dict | None = None) -> dict:
    x = {k: v for k, v in d.extra.items() if k not in ("path", "print", "scholar_id")}
    out = {"kind": d.kind, "id": d.id, **x, "match": round(score * 100), "level": search.level(score), "why": _why({**why, "kind": d.kind}), "used": used.of(d), "kept": used.kept.get(key_of(d), [])}
    if said:
        out["said"] = said
    if d.kind in ("talks", "moments"):
        talk = x.get("talk", d.id)
        out |= {"picture": f"/api/scholars/talks/{talk}/thumb", "play": f"/api/scholars/talks/{talk}/stream", "open": f"/scholars?talk={talk}"}
        if x.get("read", True):
            out["make"] = f"/scholars?talk={talk}&make={d.id if d.kind == 'moments' else 'best'}"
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
         without: str = Query("", max_length=300), scholar: int = 0, kind: str = "", new: bool = False,
         length: str = "", language: str = Query("", max_length=10), hooks: bool = False, sort: str = "", page: int = 1, size: int = 30):
    """What suits the text. topic: topics picked by hand; also: topics the AI suggested; without: topics taken off.
    new: only what wasn't used yet; length: short, medium or long; sort: date or views, else the best match first."""
    index.refresh()
    used.refresh()
    people = _people()
    u = understand(q, index.common, people) if q.strip() else Understood()
    off = set(_ids(without))
    u.topics = [t for t in dict.fromkeys([*_ids(topic), *u.topics]) if t not in off]
    more = [t for t in _ids(also) if t not in off and t not in u.topics]
    who = scholar or u.scholar
    number = search.file_number(q)
    looked = search.wants(u, more)
    meaning.wake()
    near = meaning.near(q) if u.words and len(q.split()) > 1 and not number else {}

    kinds = [kind] if kind in KINDS else list(KINDS)
    size = max(1, min(size, MAX_PAGE))
    keep = _filter(new, length, language, hooks)
    found, at = {}, (max(1, page) - 1) * size
    for k in KINDS:
        if number:
            found[k] = search.by_file(number, k)
        elif who and k not in ("talks", "moments"):
            found[k] = []  # only talks have a scholar
        elif not looked and who and k == "talks":
            found[k] = [(0.0, d, {}) for d in index.docs[k].values() if d.extra["scholar_id"] == who and (not keep or keep(d))]
            found[k].sort(key=lambda x: not x[1].extra["read"])  # analyzed ones first: the others have no summary yet
        else:
            found[k] = search.rank(looked, k, who, keep, near.get(k))
        if not number:
            found[k] = _sorted(found[k], sort)
    show = {k: found[k][at:at + size] if kind in KINDS else found[k][:FIRST[k]] for k in kinds}
    said = {k: search.moments_in(k, [d for _, d, _ in show[k]], looked) for k in ("talks", "posts") if k in show}
    # a topic that nothing here is really about: the page says so, or what only mentions it looks like an answer
    thin = bool(u.topics) and not number and not any(v and max(x[0] for x in v) >= search.GOOD for k, v in found.items() if k != "footage")
    best = None
    if kind not in KINDS and not number and looked and not sort and not thin:
        tops = [found[k][0] for k in ("talks", "posts", "footage") if found[k]]
        top = next((t for t in tops if t[0] >= search.GOOD), None)
        if top:
            best = _item(*top, said.get(top[1].kind, {}).get(top[1].id))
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
        "thin": thin,
        "best": best,
        "items": {k: [_item(s, d, y, said.get(k, {}).get(d.id)) for s, d, y in v] for k, v in show.items()},
    }


# ---------- planning ahead ----------

READY = 8  # this many unused videos: two days of posting
_plans: dict[tuple, dict] = {}


def _plan(tid: str) -> dict:
    """What there is for a topic, counting only what suits it well: unused talks and downloads, hooks, footage, and what
    was made of it already."""
    key = (tid, index.version, used.version)
    if key not in _plans:
        looked = [search.topic_want(tid)]
        good = {k: [d for s, d, _ in search.rank(looked, k) if s >= search.GOOD] for k in KINDS}
        fresh = {k: [d for d in good[k] if not used.of(d)] for k in ("talks", "moments", "posts")}
        n = len(fresh["talks"]) + len(fresh["posts"])
        if any(k[1:] != key[1:] for k in _plans):
            _plans.clear()
        _plans[key] = {"talks": len(fresh["talks"]), "posts": len(fresh["posts"]), "hooks": sum(bool(d.extra["hook"]) for d in fresh["moments"]),
                       "footage": len(good["footage"]), "made": len(good["mine"]), "state": "ready" if n >= READY else "few" if n else "none"}
    return _plans[key]


@router.get("/plan")
def plan(topics: str = Query(max_length=500)):
    """How ready each of these topics is, for the page's calendar (it knows the dates)."""
    index.refresh()
    used.refresh()
    return {"ready": READY, "topics": {t: _plan(t) for t in _ids(topics)}}


# ---------- trending on YouTube ----------

@router.get("/trends/channels")
def trend_channels():
    """The YouTube channels whose Trends can be shown (YouTube isn't asked)."""
    return {"channels": trends.list_channels()}


@router.get("/trends")
def trending(channel: int, region: str = "us", refresh: bool = False):
    """The topics in a channel's Trends list, and how much the library has for each. The list is kept 6 hours."""
    index.refresh()
    used.refresh()
    return trends.read(channel, region, refresh, _plan)


def _doc(kind: str, ref: int | str) -> Doc:
    index.refresh()
    docs = index.docs.get(kind, {})
    d = docs.get(ref) or docs.get(int(ref) if str(ref).isdigit() else ref)
    if not d:
        raise HTTPException(404, "This isn't there any more. Search again.")
    return d


class Mark(BaseModel):
    kind: str
    id: int | str
    on: bool


@router.post("/mark")
def mark(req: Mark):
    """Mark something as used by hand (a quote marks its talk), or take that mark off."""
    d = _doc(req.kind, req.id)
    if d.kind == "mine":
        raise HTTPException(400, "This is a video you made already.")
    store.mark(key_of(d, whole=True), req.on)
    used.refresh()
    return {"used": used.of(d)}


# ---------- collections ----------

class Name(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class Keep(BaseModel):
    kind: str
    id: int | str
    on: bool = True


def _collection(cid: int) -> dict:
    got = store.collection(cid)
    if not got:
        raise HTTPException(404, "This collection isn't there any more.")
    return got


def _named(raw: str) -> str:
    name = " ".join(raw.split())
    if not name:
        raise HTTPException(400, "Give it a name.")
    return name


@router.get("/collections")
def collections():
    return {"collections": store.collections()}


@router.post("/collections")
def new_collection(req: Name):
    cid = store.add_collection(_named(req.name))
    if not cid:
        raise HTTPException(409, "There is a collection with this name already.")
    return {"id": cid, "collections": store.collections()}


@router.patch("/collections/{cid}")
def rename_collection(cid: int, req: Name):
    _collection(cid)
    if not store.rename_collection(cid, _named(req.name)):
        raise HTTPException(409, "There is a collection with this name already.")
    return {"collections": store.collections()}


@router.delete("/collections/{cid}")
def delete_collection(cid: int):
    """Only the list: the videos in it stay."""
    store.delete_collection(cid)
    return {"collections": store.collections()}


@router.get("/collections/{cid}")
def open_collection(cid: int):
    index.refresh()
    used.refresh()
    c = _collection(cid)
    docs = [(k, index.by_key(k["kind"], k["key"])) for k in c["kept"]]
    return {"id": c["id"], "name": c["name"], "items": [_item(0.0, d, {}) for _, d in docs if d],
            "missing": [{"key": k["key"], "title": k["title"]} for k, d in docs if not d]}


@router.post("/collections/{cid}/items")
def keep(cid: int, req: Keep):
    _collection(cid)
    d = _doc(req.kind, req.id)
    store.keep(cid, key_of(d), d.kind, d.extra["title"], req.on)
    used.refresh()
    return {"kept": used.kept.get(key_of(d), []), "collections": store.collections()}


@router.post("/collections/{cid}/tidy")
def tidy(cid: int):
    """Take out what isn't in the library any more."""
    index.refresh()
    for k in _collection(cid)["kept"]:
        if not index.by_key(k["kind"], k["key"]):
            store.keep(cid, k["key"], k["kind"], "", False)
    return open_collection(cid)


@router.post("/collections/{cid}/bucket")
def to_bucket(cid: int):
    """Put its talks and downloads in the Reel Generator's bucket, to make reels of them in bulk."""
    index.refresh()
    if reels.store.MIGRATION_ERROR:
        raise HTTPException(503, reels.store.MIGRATION_ERROR)
    items = {}
    for k in _collection(cid)["kept"]:
        d = index.by_key(k["kind"], k["key"])
        if d and d.kind in ("talks", "moments", "posts"):
            x = d.extra
            items[x["path"]] = reels.BucketItem(
                path=x["path"], title=" ".join((x.get("talk_title") or x["title"] or "").split())[:300], duration=x.get("long") or x.get("seconds"),
                download_file_id=d.id if d.kind == "posts" else None, cover_file_id=x.get("cover"))
    if not items:
        raise HTTPException(400, "There is no talk or download in this collection.")
    got = reels.bucket_add(reels.BucketAdd(items=list(items.values())))
    return {"added": len(items), "count": got["count"]}


# ---------- listening to the downloads ----------

class Switch(BaseModel):
    on: bool


@router.get("/listen")
def listening():
    index.refresh()
    return listener.status()


@router.post("/listen")
def listen(req: Switch):
    """Start listening to the downloads that were never listened to, and to new ones; or pause it."""
    if req.on:
        listener.resume()
    else:
        listener.pause()
    return listening()


class MakeReel(BaseModel):
    id: int  # a downloaded video
    own: bool  # keep its own picture; False: match the library's footage to what it says
    again: bool = False  # even if there is a reel of it already


@router.post("/reel")
def make_reel(req: MakeReel):
    """A draft in the Reel Generator of a downloaded video. (A talk's reel opens with a hook: Scholars makes it.)"""
    d = _doc("posts", req.id)
    if reels.store.MIGRATION_ERROR:
        raise HTTPException(503, reels.store.MIGRATION_ERROR)
    got = reels.bulk(reels.BulkBody(name="Topic Search", source_kind="files", original=req.own, skip_made=not req.again, items=[
        reels.BulkItem(path=d.extra["path"], title=" ".join(d.extra["title"].split())[:300], download_file_id=req.id)]))
    if got["created"]:
        return {"reel": got["created"][0], "made": True}
    why = got["skipped"][0]
    if why.get("reel_id"):
        return {"reel": why["reel_id"], "made": False}
    raise HTTPException(400, f"{why['reason']}.")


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
