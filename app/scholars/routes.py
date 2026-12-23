"""Scholars: the API behind static/tools/scholars/."""

import logging
import os
import shutil
import sqlite3
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import config, db, from_downloads, media, transcribe
from ..downloader import store as downloads
from . import hooks, insight, reel, store
from .worker import TalkWorker

log = logging.getLogger("analyzer.scholars")
router = APIRouter(prefix="/api/scholars", tags=["scholars"])
worker = TalkWorker()

MAX_FOLDER = 20000  # files taken from one folder
# Measured on this app's models: seconds per talk, plus a share of its length
PER_TALK, PER_SECOND = 24, 0.05


def _talk_or_404(talk_id: int) -> dict:
    t = store.talk(talk_id)
    if not t:
        raise HTTPException(404, "That talk isn't here any more.")
    return t


def _name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name:
        raise HTTPException(400, "Type the scholar's name.")
    return name


def _language(code: str | None) -> str | None:
    if code and code not in transcribe.LANGUAGE_NAMES:
        raise HTTPException(400, "That language isn't known.")
    return code or None


def _seconds(talks: int, seconds: float) -> int:
    from ..worker import Worker

    return round(talks * (PER_TALK + Worker.rest_seconds()) + seconds * PER_SECOND)


# ---------- the page ----------

@router.get("/summary")
def summary():
    out = store.summary()
    out["waiting"]["left"] = _seconds(out["waiting"]["talks"], out["waiting"]["seconds"])
    people = store.scholars()
    for s in people:
        s["takes"] = _seconds(s["pending"], s.pop("pending_sec"))
    return {**out, "scholars": people, "current": worker.current, "paused": worker.paused,
            "cooling": worker.cooling}


@router.get("/options")
def options():
    return {"topics": list(insight.TOPICS), "languages": transcribe.LANGUAGE_NAMES, "hooks": list(hooks.KINDS),
            "reel": {"most": reel.MAX_SECONDS, "long": hooks.LONG, "part": hooks.PART}}


@router.get("/talks")
def list_talks(scholar: int = 0, topic: str = "", language: str = "", length: str = "", status: str = "", q: str = "",
               sort: str = "newest", page: int = 1, size: int = 30):
    size = max(1, min(size, 100))
    rows, total = store.talks(sort=sort, limit=size, offset=(max(1, page) - 1) * size, scholar=scholar, topic=topic,
                              language=language, length=length, status=status, q=q)
    return {"talks": rows, "total": total}


@router.get("/quotes")
def list_quotes(saved: bool = False, hooks: bool = False, scholar: int = 0, topic: str = "", language: str = "", length: str = "", q: str = "",
                page: int = 1, size: int = 40):
    size = max(1, min(size, 100))
    rows, total = store.quotes(saved=saved, hooks=hooks, limit=size, offset=(max(1, page) - 1) * size, q=q, scholar=scholar,
                               topic=topic, language=language, length=length)
    return {"quotes": rows, "total": total}


# ---------- talks to make reels of (the Reel Generator's page) ----------

@router.get("/speakers")
def speakers():
    """The scholars with talks to make reels of, and whose talk each reel was made of: {reel id: scholar id}."""
    return {"scholars": store.speakers(), "reels": reel.speakers()}


def _made(rows: list[dict]) -> dict[str, int]:
    try:
        return reel.reels.made_from([r["file_path"] for r in rows], [r["fingerprint"] for r in rows])
    except sqlite3.Error:  # the Reel Generator is off (its page says why)
        return {}


@router.get("/for-reels")
def for_reels(scholar: list[int] = Query([]), topic: str = "", length: str = "", q: str = "", sort: str = "newest",  # noqa: B008
              offset: int = 0, size: int = 30):
    """Talks no reel was made of yet, each with the reel it makes by itself (`best`: hook first).
    topics: how many talks each topic has with the other filters on."""
    size = max(1, min(size, 100))
    rows = store.for_reels(sort=sort, scholar=scholar, length=length, q=q)
    made = _made(rows)
    rows = [r for r in rows if r["file_path"] not in made and r["fingerprint"] not in made]
    topics = Counter(r["topic"] for r in rows if r["topic"])
    rows = [r for r in rows if not topic or r["topic"] == topic]
    at = max(0, offset)
    out = []
    for t in store.with_hooks([r["id"] for r in rows[at:at + size]]):
        got = {k: t[k] for k in ("id", "scholar_id", "scholar", "title", "topic", "language", "duration_sec", "file_path")}
        out.append({**got, "found": os.path.isfile(t["file_path"]), "best": reel.best(t)})
    return {"talks": out, "total": len(rows), "topics": [{"id": k, "count": n} for k, n in topics.most_common()]}


class Saved(BaseModel):
    on: bool = True


@router.post("/quotes/{quote_id}/save")
def save_quote(quote_id: int, req: Saved):
    if not store.save_quote(quote_id, req.on):
        raise HTTPException(404, "That quote isn't here any more.")
    return {"saved": req.on}


@router.get("/talks/{talk_id}")
def get_talk(talk_id: int):
    t = _talk_or_404(talk_id)
    t["found"] = os.path.isfile(t["file_path"])
    t["reels"] = reel.made_from(t)
    return t


class ReelRequest(BaseModel):
    """Seconds in the talk. Without start and end, the whole talk follows the hook."""
    hook_start: float = Field(ge=0, allow_inf_nan=False)
    hook_end: float = Field(gt=0, allow_inf_nan=False)
    start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    end: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    repeat: bool = True  # hear the hook again where it belongs
    subtitles: bool = True


@router.post("/talks/{talk_id}/reel")
def make_reel(talk_id: int, req: ReelRequest):
    """A draft in the Reel Generator that opens with the hook. Returns when the video is cut (a few seconds)."""
    t = _talk_or_404(talk_id)
    path = Path(t["file_path"])
    if not path.is_file():
        raise HTTPException(404, "File not found. Is the drive connected?")
    if reel.reels.MIGRATION_ERROR:
        raise HTTPException(503, reel.reels.MIGRATION_ERROR)
    try:
        duration = t["duration_sec"] or media.probe(path)["duration_sec"]
        if not duration or not transcribe.has_audio(path):
            raise HTTPException(400, "This video has no sound.")
        hook = (req.hook_start, min(req.hook_end, duration))
        body = (req.start or 0.0, min(req.end or duration, duration))
        if not 0.5 <= hook[1] - hook[0] <= 30:
            raise HTTPException(400, "A hook is half a second to 30 seconds long.")
        if body[1] - body[0] < 1:
            raise HTTPException(400, "The part after the hook has to end after it starts.")
        parts = reel.plan(hook, body, req.repeat)
        if sum(b - a for a, b in parts) > reel.MAX_SECONDS:
            raise HTTPException(400, f"A reel can be up to {reel.MAX_SECONDS // 60} minutes. Choose a shorter part of the talk.")
        return {"reel": reel.make(t, parts, req.subtitles)}
    except (media.MediaError, OSError) as e:
        log.warning("hook reel of %s: %s", t["file_name"], e)
        raise HTTPException(500, f"The video could not be cut: {e}") from e


class TalkChange(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    topic: str | None = None
    scholar: str | None = Field(default=None, max_length=120)


@router.patch("/talks/{talk_id}")
def change_talk(talk_id: int, req: TalkChange):
    _talk_or_404(talk_id)
    if req.topic is not None and req.topic not in insight.TOPICS:
        raise HTTPException(400, "That topic isn't known.")
    title = " ".join(req.title.split()) if req.title else None
    sid = store.scholar_id(_name(req.scholar)) if req.scholar is not None else None
    store.update_talk(talk_id, title=title, topic=req.topic, scholar_id=sid)
    return get_talk(talk_id)


@router.get("/talks/{talk_id}/stream")
def stream(talk_id: int):
    path = Path(_talk_or_404(talk_id)["file_path"])
    if not path.is_file():
        raise HTTPException(404, "File not found. Is the drive connected?")
    return FileResponse(path)


@router.get("/talks/{talk_id}/thumb")
def thumb(talk_id: int):
    out = config.DATA_DIR / "scholars" / "thumbs" / f"{talk_id}.jpg"
    if not out.exists():
        t = _talk_or_404(talk_id)
        path = Path(t["file_path"])
        if not path.is_file() or not media.thumbnail(path, out, t["duration_sec"]):
            raise HTTPException(404, "No picture")
    return FileResponse(out, headers={"Cache-Control": "max-age=86400"})


# ---------- scholars ----------

class ScholarChange(BaseModel):
    name: str = Field(max_length=120)
    language: str | None = None


@router.patch("/people/{sid}")
def change_scholar(sid: int, req: ScholarChange):
    if not store.update_scholar(sid, _name(req.name), _language(req.language)):
        raise HTTPException(409, "There is already a scholar with that name.")
    return {"scholars": store.scholars()}


@router.delete("/people/{sid}")
def delete_scholar(sid: int):
    if not store.delete_scholar(sid):
        raise HTTPException(409, "This scholar still has talks.")
    return {"scholars": store.scholars()}


# ---------- adding ----------

def _authors(batch_ids: list[int]) -> dict[int, str]:
    """Who posted most of a download list's videos, by list: the likely scholar."""
    names: dict[int, Counter] = {}
    with downloads.connect() as d:
        for r in d.execute("SELECT i.batch_id, a.name, COUNT(*) AS n FROM items i JOIN media m ON m.id=i.media_ref "
                           "JOIN authors a ON a.id=m.author_id WHERE a.name IS NOT NULL GROUP BY i.batch_id, a.name"):
            names.setdefault(r["batch_id"], Counter())[r["name"]] += r["n"]
    return {b: names[b].most_common(1)[0][0] for b in batch_ids if b in names}


def _usable(rows: list[dict]) -> tuple[list[dict], dict]:
    """Leave out files that are talks already, in the footage library, or missing."""
    paths = [r["path"] for r in rows]
    mine, footage = store.known_paths(paths), set(from_downloads.library_paths(paths))
    out = [r for r in rows if r["path"] not in mine and r["path"] not in footage]
    here = [r for r in out if os.path.isfile(r["path"])]
    return here, {"already": len(mine), "in_footage": len(footage - mine), "missing": len(out) - len(here)}


@router.get("/sources")
def sources():
    """The download lists, with how many of their videos can still be added."""
    rows: dict[int, dict[str, dict]] = {}
    for r in from_downloads._video_rows():
        rows.setdefault(r["batch_id"], {})[r["path"]] = r
    everything = [p for per in rows.values() for p in per]
    mine, footage = store.known_paths(everything), set(from_downloads.library_paths(everything))
    with downloads.connect() as d:
        lists = [dict(r) for r in d.execute(
            "SELECT b.id, b.folder, s.platform, COALESCE(s.folder_alias, s.name, s.slug) AS name FROM batches b "
            "JOIN sources s ON s.id=b.source_id ORDER BY b.id DESC")]
    authors = _authors(list(rows))
    out = []
    for b in lists:
        per = rows.get(b["id"])
        if not per:
            continue
        new = [r for p, r in per.items() if p not in mine and p not in footage]
        seconds = sum((r["duration_ms"] or 120000) / 1000 for r in new)
        out.append({**b, "videos": len(per), "new": len(new), "already": sum(p in mine for p in per),
                    "in_footage": sum(p in footage for p in per), "seconds": round(seconds),
                    "takes": _seconds(len(new), seconds), "scholar": authors.get(b["id"], b["name"])})
    return {"lists": out}


@router.get("/sources/{batch_id}")
def source_videos(batch_id: int):
    """One download list's videos, to choose some of them: new | here | footage | missing."""
    d = from_downloads.posts(batch_id)
    if not d:
        raise HTTPException(404, "That download list isn't there any more.")
    posts = {p["path"]: p for p in d["posts"]}
    mine, footage = store.known_paths(list(posts)), set(from_downloads.library_paths(list(posts)))
    out = []
    for path, p in posts.items():
        seconds = (p["duration_ms"] or 0) / 1000
        out.append({
            "file_id": p["file_id"], "title": p["title"] or p["file_name"], "file_name": p["file_name"], "account": p["author_name"] or p["username"],
            "cover": p["cover"], "seconds": seconds or None,
            "state": "here" if path in mine else "footage" if path in footage else "new" if p["found"] else "missing"})
    return {"id": batch_id, "name": d["name"], "scholar": _authors([batch_id]).get(batch_id, d["name"]), "videos": out}


class ListPick(BaseModel):
    batch_id: int
    scholar: str = Field(max_length=120)
    file_ids: list[int] | None = Field(default=None, max_length=MAX_FOLDER)  # only these videos; None: the whole list


class AddRequest(BaseModel):
    lists: list[ListPick] = Field(default_factory=list, max_length=200)
    folder: str = ""
    recursive: bool = True
    scholar: str = Field(default="", max_length=120)  # for the folder
    language: str | None = None
    analyze: bool = True


@router.post("/add")
def add(req: AddRequest):
    """Put videos in Scholars where they are (nothing is copied)."""
    language = _language(req.language)
    groups: list[tuple[str, list[dict]]] = []
    for pick in req.lists:
        only = None if pick.file_ids is None else set(pick.file_ids)
        rows = list({r["path"]: r for r in from_downloads._video_rows(pick.batch_id)
                     if only is None or r["file_id"] in only}.values())
        posts = _posts([r["path"] for r in rows])
        groups.append((_name(pick.scholar), [{
            "path": r["path"], "size_bytes": r["size_bytes"], "fingerprint": r["fingerprint"],
            "duration_sec": r["duration_ms"] / 1000 if r["duration_ms"] else None, "origin": posts.get(r["path"])} for r in rows]))
    if req.folder.strip():
        folder = Path(req.folder.strip()).expanduser()
        if not folder.is_dir():
            raise HTTPException(400, f"Folder not found: {folder} (is the drive connected?)")
        rows = []
        for path in media.iter_videos(folder, req.recursive, config.VIDEO_EXTENSIONS):
            rows.append({"path": str(path), "size_bytes": path.stat().st_size})
            if len(rows) >= MAX_FOLDER:
                break
        posts = _posts([r["path"] for r in rows])
        groups.append((_name(req.scholar), [{**r, "origin": posts.get(r["path"])} for r in rows]))
    if not groups:
        raise HTTPException(400, "Choose a download list or a folder.")
    total = Counter(added=0, already=0, in_footage=0, missing=0)
    for name, rows in groups:
        new, left = _usable(rows)
        total.update(left)
        if new:
            total["added"] += store.add_talks(new, store.scholar_id(name, language), req.analyze)
    worker.wake()
    return dict(total)


def _posts(paths: list[str]) -> dict[str, dict]:
    """The post each downloaded file came from, by path."""
    out: dict[str, dict] = {}
    with downloads.connect() as d:
        for i in range(0, len(paths), store.CHUNK):
            part = paths[i:i + store.CHUNK]
            for r in d.execute(
                f"""SELECT f.path, m.platform, m.title, m.description, m.view_count, m.published_at,
                           COALESCE(m.canonical_url, m.page_url) AS url
                    FROM files f JOIN media m ON m.id=f.media_ref WHERE f.path IN ({','.join('?' * len(part))})""", part):
                title = r["title"] or (r["description"] or "").split("\n")[0]
                out[r["path"]] = {"platform": r["platform"], "title": title[:300] or None, "url": r["url"],
                                  "views": r["view_count"], "published_at": r["published_at"]}
    return out


class FromFootage(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    scholar: str = Field(max_length=120)
    analyze: bool = True


@router.post("/from-footage")
def from_footage(req: FromFootage):
    """Move videos out of the footage library. Their footage tags, favourite mark and captions go; the files stay."""
    name = _name(req.scholar)
    rows, busy = [], 0
    for video_id in dict.fromkeys(req.ids):
        v = db.get_video(video_id)
        if not v:
            continue
        if v["status"] == "analyzing" or v["audio_job"] == "running" or v["seo_status"] == "writing":
            busy += 1
            continue
        rows.append(v)
    posts = _posts([v["file_path"] for v in rows])
    added = store.add_talks([{
        "path": v["file_path"], "size_bytes": v["size_bytes"], "duration_sec": v["duration_sec"],
        "fingerprint": v["fingerprint"], "origin": posts.get(v["file_path"])} for v in rows],
        store.scholar_id(name), req.analyze) if rows else 0
    for v in rows:
        db.delete_video(v["id"])
        shutil.rmtree(config.FRAMES_DIR / str(v["id"]), ignore_errors=True)
        (config.THUMBS_DIR / f"{v['id']}.jpg").unlink(missing_ok=True)
    worker.wake()
    return {"moved": added, "busy": busy}


# ---------- removing and the queue ----------

class Ids(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)


class RemoveRequest(Ids):
    to_footage: bool = False


@router.post("/talks/remove")
def remove(req: RemoveRequest):
    """Forget talks (the files stay), or hand them to the footage library."""
    rows = store.remove(req.ids)
    if not rows:
        raise HTTPException(409, "This talk is being analyzed right now. Try again in a moment.")
    for r in rows:
        (config.DATA_DIR / "scholars" / "thumbs" / f"{r['id']}.jpg").unlink(missing_ok=True)
    if req.to_footage:
        db.add_videos_bulk([(r["file_path"], r["size_bytes"]) for r in rows], queue_them=False)
    return {"removed": len(rows)}


class QueueRequest(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=5000)
    scholar: int = 0
    status: str = Field(default="pending", pattern="^(pending|failed)$")  # without ids
    listen: bool = False


@router.post("/queue")
def queue(req: QueueRequest):
    n = store.queue(req.ids or None, req.scholar, req.status, req.listen)
    worker.wake()
    return {"queued": n}


@router.post("/queue/pause")
def pause():
    worker.pause()
    return {"paused": worker.paused}


@router.post("/queue/resume")
def resume():
    worker.resume()
    return {"paused": None}


@router.post("/queue/cancel")
def cancel():
    return {"cancelled": store.cancel()}
