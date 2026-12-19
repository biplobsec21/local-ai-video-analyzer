"""The list on the page: every finished video once (copies have the same checksum), with the channels it was uploaded
to from this app, how it is there now, and the playlists it is in there (both as of Platforms' last sync)."""

import logging
import unicodedata
from pathlib import Path

from .. import series as series_list
from ..platforms import store as platform_store
from ..platforms import sync as platform_sync
from ..reelgen import store as reel_store
from . import scanner, store

log = logging.getLogger("exported.items")


def _key(path: str) -> str:
    return unicodedata.normalize("NFC", path)  # é can be written in two ways in a file's name


def _reels() -> tuple[dict[str, dict], dict[str, dict]]:
    """The reel each export is: by checksum, and by path."""
    by_sum, by_path = {}, {}
    if not reel_store.MIGRATION_ERROR:
        try:
            for e in reversed(reel_store.list_exports(None, 100_000, 0)[0]):  # the newest wins
                reel = {"id": e["project_id"], "name": e["project_name"]}
                by_path[_key(e["file_path"])] = reel
                if e["fingerprint"]:
                    by_sum[e["fingerprint"]] = reel
        except Exception:  # the Reel Generator's database may not exist yet
            log.exception("could not read Reel Generator exports")
    return by_sum, by_path


def _uploads() -> list[dict]:
    """Every upload that counts (the last of several to one channel as one video comes first), as the page shows it."""
    accounts = {a["id"]: a for a in platform_store.accounts()}
    videos = {(v["account_id"], v["id"]): v for v in platform_store.videos()}
    lists = {pk: platform_store.playlists(pk) for pk in accounts}
    out = []
    for u in platform_store.all_uploads():
        if u["status"] == "canceled" or u["account_id"] not in accounts or u.get("post_as") == "story":
            continue  # (a story is gone after a day)
        v = videos.get((u["account_id"], u["video_id"])) if u["video_id"] else None
        done = u["status"] == "done"
        out.append({
            "id": u["id"], "account_id": u["account_id"], "status": u["status"], "error": u["error"],
            "state": (platform_sync.state_of(v) if v else platform_sync.sent_state(u)) if done else u["status"],
            "synced": bool(v), "title": (v or {}).get("title") or u["title"],
            "publish_at": platform_sync.timestamp((v or {}).get("publish_at")) if v else u["publish_at"],
            "views": (v or {}).get("views"), "at": u["finished_at"] or u["created_at"],
            **_urls(accounts[u["account_id"]], u["video_id"], (v or {}).get("url")),
            # null: this channel's playlists were never read
            "playlists": [] if accounts[u["account_id"]]["platform"] != "youtube" else None if lists[u["account_id"]] is None else [
                {"id": p["id"], "title": p["title"]} for p in lists[u["account_id"]]
                if any(i["id"] == u["video_id"] for i in p["items"])],
            "checksum": u["fingerprint"], "path": u["file_path"], "size": u["file_size"],
            "project_id": u["project_id"], "progress": u["bytes_sent"] / u["file_size"] if u["file_size"] else 0,
        })
    # videos on a Page posted some other way, whose file was found (platforms/match.py) or picked by hand
    sent = {(u["account_id"], u["video_id"]) for u in platform_store.all_uploads() if u["video_id"]}
    for (pk, vid), link in platform_store.video_files().items():
        v, a = videos.get((pk, vid)), accounts.get(pk)
        if link["how"] == "none" or not link["checksum"] or (pk, vid) in sent or not v or not a:
            continue
        out.append({
            "id": f"found-{pk}-{vid}", "account_id": pk, "status": "done", "error": None,
            "state": platform_sync.state_of(v), "synced": True, "title": v["title"] or "",
            "publish_at": platform_sync.timestamp(v.get("publish_at")), "views": v.get("views"),
            "at": platform_sync.timestamp(v["published_at"]) or link["linked_at"], **_urls(a, vid, v.get("url")),
            "playlists": [], "checksum": link["checksum"], "path": "", "size": None, "project_id": link["project_id"],
            "progress": 1, "found": link["how"]})
    return out


def _urls(account: dict, video_id: str | None, url: str | None = None) -> dict:
    """Where a video is on its platform: to watch it, and to manage it (YouTube Studio, Meta Business Suite)."""
    if not video_id:
        return {"url": None, "studio_url": None, "platform": account["platform"]}
    if account["platform"] == "instagram":  # (a post's own address needs a call: the profile)
        return {"url": account.get("uploads_list"), "studio_url": None, "platform": "instagram"}
    if account["platform"] == "facebook":
        return {"url": url or f"https://www.facebook.com/reel/{video_id}", "platform": "facebook",
                "studio_url": f"https://business.facebook.com/latest/posts/published_posts?asset_id={account['account_id']}"}
    return {"url": f"https://www.youtube.com/watch?v={video_id}", "platform": "youtube",
            "studio_url": f"https://studio.youtube.com/video/{video_id}/edit"}


def _folders(roots: list[Path], files: list[dict]) -> list[dict]:
    """The folders that hold the videos, each under the nearest one above it."""
    paths = {Path(f["path"]).parent for f in files} | set(roots)
    out = []
    for p in sorted(paths, key=lambda p: str(p).lower()):
        above = next((q for q in p.parents if q in paths), None)
        out.append({"path": str(p), "parent": str(above) if above else None,
                    "name": str(p.relative_to(above)) if above else p.name, "root": p in roots,
                    "away": p in roots and not p.is_dir()})
    return out


def listing() -> dict:
    roots, _ = scanner.where_to_look()
    mine = store.folders()
    files = store.files()
    by_sum, by_path = _reels()
    items: dict[str, dict] = {}
    path_item: dict[str, dict] = {}
    for f in files:
        p = Path(f["path"])
        it = items.get(f["checksum"])
        if not it:
            it = items[f["checksum"]] = {
                "checksum": f["checksum"], "name": p.stem, "size": f["size"], "duration": f["duration"],
                "width": f["width"], "height": f["height"], "at": f["mtime"], "gone": False, "files": [],
                "reel": by_sum.get(f["checksum"]) or by_path.get(_key(f["path"])), "uploads": [], "older": []}
        it["files"].append({"path": f["path"], "name": p.name, "folder": str(p.parent)})
        path_item[_key(f["path"])] = it
    for u in _uploads():
        at_path = path_item.get(_key(u["path"]))
        key = u["checksum"] or (at_path["checksum"] if at_path else f"upload-{u['id']}")
        if u.get("found") and key not in items:  # found by its file: only shown with that file
            continue
        if key in items:
            items[key]["uploads"].append(u)
        elif at_path:  # the file was made again since: what is on YouTube is an older version of it
            at_path["older"].append(u)
        elif not scanner.taken_off(Path(u["path"]), mine):  # moved or deleted: only the upload is left of it
            p = Path(u["path"])
            items[key] = {"checksum": key, "name": p.stem, "size": u["size"], "duration": None, "width": None,
                          "height": None, "at": u["at"], "gone": not p.is_file(),  # still there: just not read yet
                          "files": [{"path": u["path"], "name": p.name, "folder": str(p.parent)}],
                          "reel": by_sum.get(key) or by_path.get(_key(u["path"])), "uploads": [u], "older": []}
    # another export of the same reel that is already on a channel
    on = {}
    for it in items.values():
        for u in it["uploads"]:
            if it["reel"] and u["state"] != "removed":
                on.setdefault(it["reel"]["id"], []).append((it["checksum"], it["name"], u["account_id"]))
    for it in items.values():
        it["siblings"] = [{"checksum": c, "name": n, "account_id": a} for c, n, a in on.get((it["reel"] or {}).get("id"), [])
                          if c != it["checksum"]]
    channels = [{"id": a["id"], "platform": a["platform"], "title": a["title"], "handle": a["handle"],
                 "thumbnail": a["thumbnail"], "status": a["status"], "synced_at": platform_store.synced_at(a["id"]),
                 "playlists": [{"id": p["id"], "title": p["title"]} for p in platform_store.playlists(a["id"]) or []]}
                for a in platform_store.accounts() if a["platform"] in ("youtube", "facebook")]
    folders = _folders(roots, files)
    return {"items": sorted(items.values(), key=lambda i: -i["at"]), "channels": channels, "folders": folders,
            "series": _series(folders, path_item)}


def _series(folders: list[dict], path_item: dict[str, dict]) -> list[dict]:
    """The folders with a list of their shorts (series.py), each line with the video it is about."""
    out = []
    for f in folders:
        try:
            plan = series_list.plan(Path(f["path"]))
        except Exception:  # a list that can't be read must not hide the videos
            log.exception("could not read the list in %s", f["path"])
            continue
        if not plan:
            continue
        rows = []
        for r in plan["rows"]:
            it = path_item.get(_key(r["video"]))
            rows.append({k: r[k] for k in ("number", "title", "theme", "at", "date", "time", "seconds", "video")}
                        | {"checksum": it["checksum"] if it else None, "thumbnail": r["thumbnail"]})
        out.append({"folder": f["path"], "file": Path(plan["file"]).name, "zone": plan["zone"], "rows": rows})
    return out
