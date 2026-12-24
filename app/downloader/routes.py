"""HTTP API for Download Any Content, under /api/download."""

import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import folders
from . import platforms, store
from .common import BadExport
from .worker import DownloadWorker

router = APIRouter(prefix="/api/download", tags=["download"])
worker = DownloadWorker()
MAX_IMPORT_BYTES = 20 * 1024 * 1024
BAD_FOLDER_CHARS = re.compile(r'[/\\:\x00-\x1f]')


def _batch_or_404(batch_id: int) -> dict:
    b = store.batch(batch_id)
    if not b:
        raise HTTPException(404, "That download isn't in the list any more.")
    return b


def _clean_folder_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name or name in {".", ".."} or name.startswith(".") or BAD_FOLDER_CHARS.search(name) or len(name) > 120:
        raise HTTPException(400, "Use a folder name without / : or a leading dot (up to 120 characters).")
    return name


# ---------- status ----------

@router.get("/status")
def status():
    cur = worker.current
    return {
        "paused": worker.paused,
        "pause_reason": worker.pause_reason,
        "current": dict(cur) if cur else None,
        **store.queue_counts(),
    }


@router.get("/summary")
def summary():
    return store.summary()


@router.post("/pause")
def pause():
    worker.pause()
    return {"paused": True}


@router.post("/resume")
def resume():
    worker.resume()
    return {"paused": False}


# ---------- importing ----------

@router.post("/import")
def import_file(file: UploadFile = File(...)):  # noqa: B008 (FastAPI's way to declare an upload)
    """Read a file from a Chrome extension (Facebook, Instagram, TikTok, YouTube or Pinterest). Nothing downloads
    until it's started."""
    raw = file.file.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "That file is too big for a video list.")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        site = platforms.for_export(data)
        parsed = site.parse_export(data, Path(file.filename or "").name)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise HTTPException(400, "That file isn't valid JSON.") from e
    except BadExport as e:
        raise HTTPException(400, str(e)) from e
    src = parsed["source"]
    source = store.upsert_source(src["platform"], src["slug"], src["name"], src["url"], src["followers"])
    batch_id = store.create_batch(source["id"], Path(file.filename or "").name, parsed["collected_at"],
                                  parsed["reels"], site.PLATFORM)
    return store.batch(batch_id)


class LinksRequest(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=500)


@router.post("/links")
def import_links(req: LinksRequest):
    """Videos from pasted links (one or more, all from one site). They go under "Pasted <site> links", with their
    own remembered folder."""
    site, reels, rejected, seen = None, [], [], set()
    for raw in (u.strip() for u in req.urls):
        if not raw:
            continue
        link = platforms.normalize(raw)
        try:
            owner = platforms.for_link(link)
            if site and owner is not site:
                raise BadExport(f"a {owner.NAME} link: paste those on their own")
            found = owner.resolve_link(link)
        except BadExport as e:
            rejected.append({"link": raw[:300], "why": str(e)})
            continue
        site = owner
        if found["media_id"] not in seen:
            seen.add(found["media_id"])
            reels.append({**found, "views": None})
    if not reels:
        why = rejected[0]["why"] if rejected else "no links"
        raise HTTPException(400, f"No {platforms.NAMES_OR} video links to download ({why}).")
    source = store.upsert_source(site.PLATFORM, "links", f"Pasted {site.NAME} links", "", "",
                                 folder_alias=f"{site.NAME} links")
    label = f"{len(reels)} pasted link{'s' if len(reels) != 1 else ''}"
    batch_id = store.create_batch(source["id"], label, datetime.now(UTC).isoformat(), reels, site.PLATFORM)
    return {**store.batch(batch_id), "rejected": rejected}


# ---------- batches ----------

class StartRequest(BaseModel):
    location: str
    folder_name: str = Field(max_length=200)
    location_label: str | None = Field(default=None, max_length=80)
    want_video: bool = True
    want_audio: bool = False
    want_thumbnail: bool = True


class FillRequest(BaseModel):
    want_audio: bool = False
    want_thumbnail: bool = True


@router.get("/batches")
def list_batches(limit: int = 50):
    return {"batches": store.batches(max(1, min(limit, 500)))}


@router.get("/find")
def find(q: str = Query(max_length=300)):
    """Posts of any list by their number or file name."""
    return {"items": store.find(q)}


@router.get("/batches/{batch_id}")
def get_batch(batch_id: int):
    b = _batch_or_404(batch_id)
    b["items"] = store.items(batch_id)
    return b


@router.post("/batches/{batch_id}/start")
def start_batch(batch_id: int, req: StartRequest):
    _batch_or_404(batch_id)
    location = Path(req.location.strip()).expanduser()
    if not location.is_absolute() or not location.is_dir():
        raise HTTPException(400, f"Folder not found: {location} (is the drive connected?)")
    name = _clean_folder_name(req.folder_name)
    folder = location / name
    if folder.exists() and not folder.is_dir():
        raise HTTPException(400, f"There's already a file called “{name}” there.")
    counts = store.start_batch(batch_id, str(location), str(folder), name,
                               {"video": req.want_video, "audio": req.want_audio, "thumbnail": req.want_thumbnail})
    if req.location_label is not None:
        store.touch_location(str(location), req.location_label.strip() or None)
    worker.wake()
    return {**counts, "folder": str(folder)}


@router.post("/batches/{batch_id}/fill")
def fill_in(batch_id: int, req: FillRequest):
    """Go over a started list again: read every post's details and save the sound or thumbnails now asked for."""
    b = _batch_or_404(batch_id)
    if not b["started_at"]:
        raise HTTPException(400, "Start this list first.")
    n = store.fill_in(batch_id, {"audio": req.want_audio, "thumbnail": req.want_thumbnail})
    worker.wake()
    return {"queued": n}


@router.get("/media/{media_ref}")
def media_detail(media_ref: int):
    """Everything stored about one post: details, author, tags, counts over time and saved files."""
    m = store.media_detail(media_ref)
    if not m:
        raise HTTPException(404, "That post isn't in the database.")
    return m


@router.get("/files/{file_id}")
def get_file(file_id: int):
    """A saved thumbnail or image, for showing in the list."""
    f = store.file_by_id(file_id)
    if not f or f["kind"] not in ("thumbnail", "image") or not Path(f["path"]).is_file():
        raise HTTPException(404, "That picture isn't there.")
    return FileResponse(f["path"], headers={"Cache-Control": "max-age=3600"})


@router.post("/batches/{batch_id}/retry")
def retry(batch_id: int):
    _batch_or_404(batch_id)
    n = store.retry_failed(batch_id)
    worker.wake()
    return {"queued": n}


@router.post("/batches/{batch_id}/cancel")
def cancel(batch_id: int):
    _batch_or_404(batch_id)
    return {"cancelled": store.cancel(batch_id)}


@router.delete("/batches/{batch_id}")
def delete(batch_id: int):
    _batch_or_404(batch_id)
    if not store.delete_batch(batch_id):
        raise HTTPException(409, "A video from this list is downloading right now. Try again in a moment.")
    return {"deleted": batch_id}


@router.post("/batches/{batch_id}/reveal")
def reveal(batch_id: int):
    b = _batch_or_404(batch_id)
    folder = Path(b["folder"] or "")
    if not b["folder"] or not folder.is_dir():
        raise HTTPException(404, "The folder isn't there (not started yet, or the drive isn't connected).")
    subprocess.run(["open", str(folder)], check=False)
    return {"opened": str(folder)}


# ---------- locations ----------

class LabelRequest(BaseModel):
    label: str = Field(default="", max_length=80)


@router.get("/locations")
def list_locations():
    return {"locations": store.locations()}


@router.patch("/locations/{location_id}")
def label_location(location_id: int, req: LabelRequest):
    if not store.set_location_label(location_id, req.label.strip()):
        raise HTTPException(404, "That location isn't saved.")
    return {"ok": True}


@router.delete("/locations/{location_id}")
def forget_location(location_id: int):
    if not store.forget_location(location_id):
        raise HTTPException(404, "That location isn't saved.")
    return {"ok": True}


@router.get("/browse")
def browse(path: str = ""):
    """Subfolders of a folder, for picking where downloads go."""
    if not path.strip():
        return {"path": "", "parent": None, "dirs": folders.places()}
    folder = Path(path.strip()).expanduser()
    if not folder.is_dir():
        raise HTTPException(404, f"Folder not found: {folder}")
    try:
        dirs = folders.subfolders(folder)
    except PermissionError as e:
        raise HTTPException(403, "macOS did not allow reading this folder") from e
    return {"path": str(folder), "parent": str(folder.parent) if folder.parent != folder else "", "dirs": dirs}
