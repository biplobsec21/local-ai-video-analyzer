"""Footage Analyzer's view of Download Any Content: the videos saved there, and where each one is in the library.

The two tools keep separate databases. A downloaded video is linked to a library video by its path
(downloads.db files.path = library.db videos.file_path) or, for a copy kept somewhere else, by the fingerprint
both databases store for every file. Nothing here changes downloads.db.
"""

import os
import time
from pathlib import Path

from . import db
from .downloader import store
from .scholars import store as scholars

CHUNK = 900  # SQLite caps bound parameters


def _chunks(values: list) -> list[list]:
    return [values[i:i + CHUNK] for i in range(0, len(values), CHUNK)]


def _library(paths: list[str], fingerprints: list[str]) -> tuple[dict[str, dict], dict[str, dict]]:
    """Library videos at these paths, and library videos with these fingerprints (copies kept elsewhere)."""
    cols = "id, file_path, status, category, subcategory, duplicate_of"
    by_path: dict[str, dict] = {}
    by_fp: dict[str, dict] = {}
    with db.connect() as c:
        for part in _chunks(paths):
            marks = ",".join("?" * len(part))
            for r in c.execute(f"SELECT {cols} FROM videos WHERE file_path IN ({marks})", part):
                by_path[r["file_path"]] = dict(r)
        fps = [f for f in fingerprints if f]
        for part in _chunks(fps):
            marks = ",".join("?" * len(part))
            for r in c.execute(f"SELECT {cols}, fingerprint FROM videos WHERE fingerprint IN ({marks}) "
                               "ORDER BY duplicate_of IS NOT NULL, id", part):
                by_fp.setdefault(r["fingerprint"], dict(r))
    return by_path, by_fp


def library_paths(paths: list[str]) -> list[str]:
    """Which of these files are in the footage library."""
    return list(_library(paths, [])[0])


def _match(f: dict, by_path: dict, by_fp: dict) -> dict | None:
    return by_path.get(f["path"]) or (by_fp.get(f["fingerprint"]) if f["fingerprint"] else None)


def _state(video: dict | None, talk: bool = False) -> str:
    """new | waiting | queued | working | done | failed | copy | scholar, for one downloaded video.
    scholar: it is in Scholars, so it isn't offered as footage."""
    if not video:
        return "scholar" if talk else "new"
    if video["status"] == "queued":
        return "queued"
    if video["status"] == "analyzing":
        return "working"
    if video["status"] == "pending":
        return "waiting"
    if video["status"] == "discarded":
        return "copy"
    return video["status"]  # done | failed


# Every saved video of every download list, newest list first. items.file_path is where the list's own copy is
# (a post saved by an earlier list points at that earlier file).
VIDEO_ROWS = """
SELECT b.id AS batch_id, f.id AS file_id, f.path, f.fingerprint, f.size_bytes, f.duration_ms, i.media_ref
FROM items i
JOIN batches b ON b.id = i.batch_id
JOIN files f ON f.path = i.file_path AND f.kind = 'video'
WHERE i.status IN ('done', 'skipped')
"""


def _video_rows(batch_id: int | None = None, file_ids: list[int] | None = None) -> list[dict]:
    sql, args = VIDEO_ROWS, []
    if batch_id is not None:
        sql += " AND b.id = ?"
        args.append(batch_id)
    with store.connect() as d:
        if file_ids:
            out = []
            for part in _chunks(file_ids):
                marks = ",".join("?" * len(part))
                out += [dict(r) for r in d.execute(f"{sql} AND f.id IN ({marks}) ORDER BY i.id", [*args, *part])]
            return out
        return [dict(r) for r in d.execute(sql + " ORDER BY b.id DESC, i.id", args)]


def lists() -> dict:
    """Each download list that has saved videos: its source, a few covers and how far its videos got here."""
    rows = _video_rows()
    by_path, by_fp = _library([r["path"] for r in rows], [r["fingerprint"] for r in rows])
    talks = scholars.known_paths([r["path"] for r in rows])
    per: dict[int, dict] = {}
    seen_paths: set[str] = set()
    for r in rows:
        s = per.setdefault(r["batch_id"], {k: 0 for k in ("videos", "new", "waiting", "queued", "working", "done",
                                                           "failed", "copy", "scholar")} | {"bytes": 0, "refs": []})
        s["videos"] += 1
        s[_state(_match(r, by_path, by_fp), r["path"] in talks)] += 1
        s["bytes"] += r["size_bytes"] or 0
        if r["media_ref"] and len(s["refs"]) < 4:
            s["refs"].append(r["media_ref"])
        seen_paths.add(r["path"])

    if not per:
        return {"lists": [], "totals": {"videos": 0, "new": 0, "lists": 0}}

    ids = list(per)
    marks = ",".join("?" * len(ids))
    with store.connect() as d:
        meta = {r["id"]: dict(r) for r in d.execute(
            f"""SELECT b.id, b.folder, b.file_name, b.created_at, b.finished_at, s.platform, s.slug, s.name,
                       s.folder_alias,
                       (SELECT COUNT(*) FROM items i WHERE i.batch_id=b.id
                        AND i.status IN ('queued','downloading')) AS downloading,
                       (SELECT COUNT(*) FROM items i JOIN files f ON f.path=i.file_path AND f.kind='image'
                        WHERE i.batch_id=b.id) AS images
                FROM batches b JOIN sources s ON s.id=b.source_id WHERE b.id IN ({marks})""", ids)}
        refs = sorted({ref for s in per.values() for ref in s["refs"]})
        covers: dict[int, int] = {}
        for part in _chunks(refs):
            q = ",".join("?" * len(part))
            for r in d.execute(f"SELECT media_ref, MIN(id) AS id FROM files WHERE kind='thumbnail' "
                               f"AND media_ref IN ({q}) GROUP BY media_ref", part):
                covers[r["media_ref"]] = r["id"]

    out = []
    for batch_id in ids:
        s, m = per[batch_id], meta.get(batch_id)
        if not m:
            continue
        folder = m["folder"] or ""
        out.append({
            "batch_id": batch_id,
            "name": m["folder_alias"] or m["name"] or m["slug"],
            "source_name": m["name"] or m["slug"],
            "platform": m["platform"],
            "folder": folder,
            "folder_found": bool(folder) and os.path.isdir(folder),
            "created_at": m["created_at"],
            "downloading": m["downloading"],
            "images": m["images"],
            "covers": [covers[r] for r in s.pop("refs") if r in covers],
            **s,
        })
    totals = {"videos": len(seen_paths), "lists": len(out),
              "new": sum(1 for r in rows if not _match(r, by_path, by_fp) and r["path"] not in talks)}
    return {"lists": out, "totals": totals}


def new_count() -> int:
    """How many saved videos aren't in the library yet (for the sidebar)."""
    rows = _video_rows()
    by_path, by_fp = _library([r["path"] for r in rows], [r["fingerprint"] for r in rows])
    paths = {r["path"] for r in rows if not _match(r, by_path, by_fp)}
    return len(paths - scholars.known_paths(list(paths)))


def posts(batch_id: int) -> dict | None:
    """Every saved video of one list, with its post's details and its place in the library."""
    with store.connect() as d:
        b = d.execute("SELECT b.*, s.platform, s.name, s.slug, s.folder_alias FROM batches b "
                      "JOIN sources s ON s.id=b.source_id WHERE b.id=?", (batch_id,)).fetchone()
    if not b:
        return None
    rows = _video_rows(batch_id)
    refs = sorted({r["media_ref"] for r in rows if r["media_ref"]})
    media, covers = {}, {}
    with store.connect() as d:
        for part in _chunks(refs):
            q = ",".join("?" * len(part))
            for r in d.execute(
                f"""SELECT m.id, m.title, m.description, m.published_at, m.view_count, m.like_count, m.comment_count,
                           m.product, m.duration_ms, a.username, a.name AS author_name
                    FROM media m LEFT JOIN authors a ON a.id=m.author_id WHERE m.id IN ({q})""", part):
                media[r["id"]] = dict(r)
            for r in d.execute(f"SELECT media_ref, MIN(id) AS id FROM files WHERE kind='thumbnail' "
                               f"AND media_ref IN ({q}) GROUP BY media_ref", part):
                covers[r["media_ref"]] = r["id"]
    by_path, by_fp = _library([r["path"] for r in rows], [r["fingerprint"] for r in rows])
    talks = scholars.known_paths([r["path"] for r in rows])
    out = []
    for r in rows:
        m = media.get(r["media_ref"], {})
        video = _match(r, by_path, by_fp)
        out.append({
            "file_id": r["file_id"],
            "path": r["path"],
            "file_name": Path(r["path"]).name,
            "found": os.path.isfile(r["path"]),
            "cover": covers.get(r["media_ref"]),
            "title": m.get("title") or (m.get("description") or "").split("\n")[0][:140] or None,
            "description": (m.get("description") or "")[:1500] or None,
            "comment_count": m.get("comment_count"),
            "username": m.get("username"),
            "author_name": m.get("author_name"),
            "published_at": m.get("published_at"),
            "view_count": m.get("view_count"),
            "like_count": m.get("like_count"),
            "product": m.get("product"),
            "duration_ms": r["duration_ms"] or m.get("duration_ms"),
            "size_bytes": r["size_bytes"],
            "state": _state(video, r["path"] in talks),
            "video_id": video["id"] if video else None,
            "elsewhere": bool(video) and video["file_path"] != r["path"],
            "category": video["category"] if video and video["status"] == "done" else None,
            "subcategory": video["subcategory"] if video and video["status"] == "done" else None,
        })
    return {
        "batch_id": batch_id,
        "name": b["folder_alias"] or b["name"] or b["slug"],
        "source_name": b["name"] or b["slug"],
        "platform": b["platform"],
        "folder": b["folder"] or "",
        "folder_found": bool(b["folder"]) and os.path.isdir(b["folder"]),
        "created_at": b["created_at"],
        "posts": out,
    }


def add(batch_ids: list[int], file_ids: list[int], analyze: bool) -> dict:
    """Put downloaded videos in the library, where they are (nothing is copied), and queue them if asked.

    Videos already in the library that were never analyzed (or failed) are queued; analyzed ones are left alone.
    A video whose copy is already in the library somewhere else is not added a second time: that copy is used.
    """
    rows = []
    for batch_id in dict.fromkeys(batch_ids):
        rows += _video_rows(batch_id)
    if file_ids:
        rows += _video_rows(file_ids=list(dict.fromkeys(file_ids)))
    unique = list({r["path"]: r for r in rows}.values())
    by_path, by_fp = _library([r["path"] for r in unique], [r["fingerprint"] for r in unique])
    talks = scholars.known_paths([r["path"] for r in unique])
    unique = [r for r in unique if r["path"] not in talks]

    new, requeue, missing, already, copies = [], [], 0, 0, 0
    for r in unique:
        video = _match(r, by_path, by_fp)
        if video:
            if video["status"] in ("pending", "failed"):
                requeue.append(video["id"])  # in the library (here, or a copy elsewhere) but not analyzed yet
            elif video["file_path"] != r["path"]:
                copies += 1
            else:
                already += 1
            continue
        if not os.path.isfile(r["path"]):
            missing += 1
            continue
        new.append(r)

    added = db.add_videos_bulk([(r["path"], r["size_bytes"]) for r in new], queue_them=analyze)
    # The download already took each file's fingerprint: save the worker from reading the file again.
    db.set_fingerprints_by_path([(r["fingerprint"], r["path"]) for r in new if r["fingerprint"]])
    requeue = list(dict.fromkeys(requeue))
    queued = db.queue(ids=requeue) if analyze and requeue else 0
    if not analyze:
        already += len(requeue)
    return {"added": added, "queued": queued + (added if analyze else 0), "already": already,
            "copies": copies, "missing": missing, "at": time.time()}


def origins(paths: list[str]) -> dict[str, dict]:
    """Platform and post title of library videos that were downloaded, by path (for the library's cards)."""
    out: dict[str, dict] = {}
    with store.connect() as d:
        for part in _chunks(paths):
            marks = ",".join("?" * len(part))
            for r in d.execute(
                f"""SELECT f.path, m.platform, m.title, m.description, a.username
                    FROM files f JOIN media m ON m.id=f.media_ref LEFT JOIN authors a ON a.id=m.author_id
                    WHERE f.kind='video' AND f.path IN ({marks})""", part):
                title = r["title"] or (r["description"] or "").split("\n")[0][:140] or None
                out[r["path"]] = {"platform": r["platform"], "title": title, "username": r["username"]}
    return out


def origin(path: str, fingerprint: str | None) -> dict | None:
    """Everything known about the post a library video was downloaded from (for its details panel)."""
    with store.connect() as d:
        r = d.execute("SELECT media_ref FROM files WHERE kind='video' AND path=?", (path,)).fetchone()
        if not r and fingerprint:
            r = d.execute("SELECT media_ref FROM files WHERE kind='video' AND fingerprint=? ORDER BY id LIMIT 1",
                          (fingerprint,)).fetchone()
        if not r or not r["media_ref"]:
            return None
        cover = d.execute("SELECT id FROM files WHERE kind='thumbnail' AND media_ref=? ORDER BY id LIMIT 1",
                          (r["media_ref"],)).fetchone()
        batch = d.execute(
            """SELECT b.id, COALESCE(s.folder_alias, s.name, s.slug) AS name FROM items i
               JOIN batches b ON b.id=i.batch_id JOIN sources s ON s.id=b.source_id
               WHERE i.media_ref=? ORDER BY i.id DESC LIMIT 1""", (r["media_ref"],)).fetchone()
    m = store.media_detail(r["media_ref"])
    if not m:
        return None
    a = m.get("author") or {}
    return {
        "media_ref": m["id"],
        "platform": m["platform"],
        "product": m.get("product"),
        "title": m.get("title"),
        "description": m.get("description"),
        "url": m.get("canonical_url") or m.get("page_url"),
        "published_at": m.get("published_at"),
        "counts": {k: m.get(f"{k}_count") for k in ("view", "like", "comment", "share", "save")},
        "music": " · ".join(x for x in (m.get("music_title"), m.get("music_artist")) if x) or None,
        "author": {k: a.get(k) for k in ("username", "name", "url", "verified", "followers")} if a else None,
        "hashtags": [t["tag"] for t in m.get("tags", []) if t["kind"] == "hashtag"][:30],
        "cover": cover["id"] if cover else None,
        "batch": dict(batch) if batch else None,
    }
