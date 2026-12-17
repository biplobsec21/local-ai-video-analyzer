"""HTTP API + static UI for the video analyzer."""

import csv
import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (
    analyzer,
    config,
    db,
    downloader,
    exported,
    from_downloads,
    heat,
    imagegen,
    media,
    platforms,
    reelgen,
    scholars,
    screentext,
    similar,
    textcheck,
    topics,
    transcribe,
)
from .exporter import ExportBusy, Exporter, ExportError
from .folders import places as folder_places
from .importer import Importer, ImportBusy
from .worker import Worker, text_check_on

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)

worker = Worker()
importer = Importer(on_added=worker.wake)
exporter = Exporter()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    db.requeue_interrupted()
    worker.start()
    downloader.start()
    reelgen.start()
    scholars.start()
    platforms.start()
    exported.start()
    topics.start()
    imagegen.start()
    watcher = threading.Thread(target=_watch_gone_files, name="gone-files", daemon=True)
    watcher.start()
    yield
    _stop_watch.set()
    downloader.stop()
    reelgen.stop()
    scholars.stop()
    platforms.stop()
    exported.stop()
    topics.stop()
    imagegen.stop()
    worker.stop()
    textcheck.stop()


app = FastAPI(title="Footage Analyzer", lifespan=lifespan)
STATIC_DIR = config.APP_DIR / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(downloader.router)  # Download Any Content: /api/download/...
app.include_router(reelgen.router)  # Reel Generator: /api/reel-generator/...
app.include_router(scholars.router)  # Scholars: /api/scholars/...
app.include_router(platforms.router)  # Platforms: /api/platforms/...
app.include_router(exported.router)  # Exported Items: /api/exported-items/...
app.include_router(topics.router)  # Topic Search: /api/topics/...
app.include_router(imagegen.router)  # Image Generation library: /api/image-generation/...

FRAME_NAME = re.compile(r"^frame_\d+\.jpg$")


@app.middleware("http")
async def revalidate_static(request, call_next):
    """Make the browser check for a newer app.js / styles.css on every load (cheap: ETag 304s)."""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response




# ---------- status ----------

def _speech_status() -> dict:
    ok, reason = transcribe.available()
    with db.connect() as c:
        needs = c.execute("SELECT COUNT(*) FROM videos WHERE status='done' AND audio_status IS NULL").fetchone()[0]
        speech = c.execute("SELECT COUNT(*) FROM videos WHERE audio_status='speech'").fetchone()[0]
    return {"ok": ok, "reason": reason, "model": config.WHISPER_MODEL, "needs_audio": needs, "with_speech": speech}

@app.get("/api/status")
def status():
    return {
        "engine": analyzer.engine_status(),
        "current": worker.current,
        "batch": worker.batch,
        "paused": worker.paused,
        "cooling": worker.cooling,
        "heat": {"level": heat.level(), "label": heat.label(heat.level()),
                 "guard": worker.heat_guard(), "rest_seconds": worker.rest_seconds()},
        "import": importer.status(),
        "export": exporter.status(),
        "auto_captions": db.get_setting("auto_captions") == "1",
        "speech": _speech_status(),
        "settings": {
            "frame_count": config.FRAME_COUNT,
            "frame_max_side": config.FRAME_MAX_SIDE,
            "frame_layout": config.FRAME_LAYOUT,
        },
        **db.summary(),
    }


# ---------- folder browser ----------

@app.get("/api/browse")
def browse(path: str = ""):
    """List the subfolders of a folder and how many videos it holds, for the folder picker."""
    if not path.strip():
        return {"path": "", "parent": None, "dirs": folder_places(), "video_count": 0, "in_library": 0}
    folder = Path(path.strip()).expanduser()
    if not folder.is_dir():
        raise HTTPException(404, f"Folder not found: {folder}")
    dirs, videos = [], 0
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
    except PermissionError as e:
        raise HTTPException(403, "macOS did not allow reading this folder") from e
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                dirs.append({"name": entry.name, "path": entry.path, "kind": "folder"})
            elif Path(entry.name).suffix.lower() in config.VIDEO_EXTENSIONS:
                videos += 1
        except OSError:
            continue
    parent = str(folder.parent) if folder.parent != folder else ""
    return {
        "path": str(folder),
        "parent": parent,
        "dirs": dirs[:1000],
        "video_count": videos,
        "in_library": db.count_in_folder(str(folder)),
    }


# ---------- adding videos ----------

def _probe_or_empty(path: Path) -> tuple[dict, str | None]:
    try:
        return media.probe(path), None
    except media.MediaError as e:
        return {}, str(e)


class ScanRequest(BaseModel):
    folder: str
    limit: int = Field(5, ge=1, le=1_000_000)
    recursive: bool = False
    analyze: bool = True


@app.post("/api/videos/scan")
def scan_folder(req: ScanRequest):
    """Start importing videos from a folder in the background. Files are not copied or changed."""
    folder = Path(req.folder.strip()).expanduser()
    if not folder.is_dir():
        raise HTTPException(404, f"Folder not found: {folder}")
    try:
        return importer.start(folder, req.recursive, req.limit, req.analyze)
    except ImportBusy as e:
        raise HTTPException(409, str(e)) from e


@app.post("/api/import/cancel")
def cancel_import():
    importer.cancel()
    return {"ok": True}


@app.post("/api/videos/upload")
def upload_videos(files: list[UploadFile] = File(...), analyze: bool = Form(True)):
    """Add videos by uploading them. Copies are kept in data/uploads."""
    added_ids, skipped = [], []
    for upload in files:
        name = Path(upload.filename or "video").name
        if Path(name).suffix.lower() not in config.VIDEO_EXTENSIONS:
            skipped.append({"file": name, "reason": "Not a supported video type"})
            continue
        safe = re.sub(r"[^\w.\-\[\]() ]", "_", name)
        dest = config.UPLOADS_DIR / f"{uuid.uuid4().hex[:8]}_{safe}"
        with dest.open("wb") as out:
            shutil.copyfileobj(upload.file, out, 1024 * 1024)
        info, error = _probe_or_empty(dest)
        if error:
            dest.unlink(missing_ok=True)
            skipped.append({"file": name, "reason": error})
            continue
        # Already in the library (same file contents)? No need to add or analyze it again.
        fp = media.fingerprint(dest)
        known = db.find_by_fingerprint(fp)
        if known:
            dest.unlink(missing_ok=True)
            skipped.append({"file": name, "reason": f"Already in the library (video #{known['id']})",
                            "duplicate_of": known["id"]})
            continue
        video_id = db.add_video(str(dest), name, "upload", dest.stat().st_size, info)
        if video_id:
            db.set_fingerprint(video_id, fp)
            added_ids.append(video_id)

    queued = db.queue(ids=added_ids) if analyze and added_ids else 0
    if queued:
        worker.wake()
    duplicates = sum(1 for s in skipped if s.get("duplicate_of"))
    return {"added": len(added_ids), "skipped": skipped, "duplicates": duplicates, "queued": queued}


# ---------- library ----------

@app.get("/api/videos")
def list_videos(status: str = "all", category: str = "", folder: str = "", q: str = "",
                sort: str = "newest", limit: int = 120, offset: int = 0):
    videos, total = db.list_videos(status=status, category=category, folder=folder, q=q, sort=sort,
                                   limit=max(1, min(limit, 1000)), offset=max(0, offset))
    _attach_origins(videos)
    return {"videos": videos, "total": total, "offset": offset}


def _attach_origins(videos: list[dict]) -> None:
    """Mark the videos that came from Download Any Content with their platform and post title."""
    try:
        found = from_downloads.origins([v["file_path"] for v in videos])
    except Exception:  # never let the downloads database break the library
        log.exception("reading downloads.db failed")
        return
    for v in videos:
        v["origin"] = found.get(v["file_path"])


@app.get("/api/videos/ids")
def list_video_ids(status: str = "all", category: str = "", folder: str = "", q: str = ""):
    """Every id that matches the filters, for "Select all"."""
    return {"ids": db.list_ids(status=status, category=category, folder=folder, q=q)}


@app.get("/api/videos/similar")
def similar_videos(q: str = "", status: str = "all", category: str = "", folder: str = ""):
    """What the search means, in videos that don't have its words. Apart from /api/videos: that list, its count and
    everything done to "all that match" stay exact."""
    videos = db.videos_by_id(similar.find(q, status, category, folder))
    _attach_origins(videos)
    return {"videos": videos}


# ---------- favourites: the heart on a video ----------

class FavouriteRequest(BaseModel):
    ids: list[int] = Field(min_length=1)
    on: bool = True


@app.post("/api/videos/favourite")
def favourite_videos(req: FavouriteRequest):
    """Mark videos as favourites, or with on=false take the mark off."""
    return {"changed": db.set_favourite(req.ids, req.on), "on": req.on}


# ---------- my categories: made by hand, filled with the videos you select ----------

CATEGORY_NAME_MAX = 40


class CategoryName(BaseModel):
    name: str


class NewCategory(CategoryName):
    ids: list[int] = Field(default_factory=list)  # videos to put in it right away


class CategoryVideos(BaseModel):
    ids: list[int] = Field(min_length=1)


def _category_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name:
        raise HTTPException(400, "Give the category a name.")
    if len(name) > CATEGORY_NAME_MAX:
        raise HTTPException(400, f"Keep the name to {CATEGORY_NAME_MAX} characters.")
    return name


def _require_category(category_id: int) -> dict:
    category = db.custom_category(category_id)
    if not category:
        raise HTTPException(404, "That category isn't there any more.")
    return category


@app.get("/api/categories")
def list_categories():
    return {"categories": db.custom_categories()}


@app.post("/api/categories")
def create_category(req: NewCategory):
    name = _category_name(req.name)
    category_id = db.create_custom_category(name)
    if category_id is None:
        raise HTTPException(409, f"You already have a category called “{name}”.")
    added = db.add_to_custom_category(category_id, req.ids)
    return {**_require_category(category_id), "added": added}


@app.patch("/api/categories/{category_id}")
def rename_category(category_id: int, req: CategoryName):
    _require_category(category_id)
    name = _category_name(req.name)
    if not db.rename_custom_category(category_id, name):
        raise HTTPException(409, f"You already have a category called “{name}”.")
    return _require_category(category_id)


@app.delete("/api/categories/{category_id}")
def delete_category(category_id: int):
    """Delete a category made by hand. Its videos stay in the library."""
    _require_category(category_id)
    db.delete_custom_category(category_id)
    return {"deleted": category_id}


@app.post("/api/categories/{category_id}/videos")
def add_category_videos(category_id: int, req: CategoryVideos):
    _require_category(category_id)
    added = db.add_to_custom_category(category_id, req.ids)
    return {**_require_category(category_id), "added": added}


@app.post("/api/categories/{category_id}/videos/remove")
def remove_category_videos(category_id: int, req: CategoryVideos):
    _require_category(category_id)
    removed = db.remove_from_custom_category(category_id, req.ids)
    return {**_require_category(category_id), "removed": removed}


@app.get("/api/folders")
def folders():
    """Per-folder progress: how many videos are done, waiting, failed or copies."""
    return {"folders": db.folder_stats()}


@app.get("/api/export")
def export(format: str = "csv", category: str = "", folder: str = "", q: str = ""):
    """Download every analyzed video that matches the filters, as CSV (spreadsheets) or JSON."""
    rows = db.export_rows(category=category, folder=folder, q=q)
    stamp = time.strftime("%Y%m%d-%H%M")
    if format == "json":
        def as_json():
            yield "[\n"
            for i, row in enumerate(rows):
                yield ("" if i == 0 else ",\n") + json.dumps(row, ensure_ascii=False)
            yield "\n]\n"
        return StreamingResponse(
            as_json(), media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="footage-analysis-{stamp}.json"'},
        )

    def as_csv():
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=db.EXPORT_FIELDS)
        buf.write("﻿")  # lets Excel open UTF-8 (Bengali, emoji…) correctly
        writer.writeheader()
        hashtag_fields = ("suggested_tags", "youtube_hashtags", "instagram_hashtags", "tiktok_hashtags", "facebook_hashtags")
        for row in rows:
            row = dict(row)
            for field in hashtag_fields:
                row[field] = " ".join(f"#{t}" for t in row[field])
            row["objects"] = ", ".join(row["objects"])
            row["atmosphere"] = ", ".join(row["atmosphere"])
            writer.writerow(row)
            if buf.tell() > 64 * 1024:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        yield buf.getvalue()

    return StreamingResponse(
        as_csv(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="footage-analysis-{stamp}.csv"'},
    )


def _require(video_id: int) -> dict:
    video = db.get_video(video_id)
    if not video:
        raise HTTPException(404, "Video not found")
    return video


@app.get("/api/videos/{video_id}")
def get_video(video_id: int):
    video = _require(video_id)
    # A copy shows the frames of the video its results came from.
    frames_of = video_id
    if video.get("duplicate_of") and not (config.FRAMES_DIR / str(video_id)).is_dir():
        frames_of = video["duplicate_of"]
    frame_dir = config.FRAMES_DIR / str(frames_of)
    names = sorted(
        (p.name for p in frame_dir.glob("frame_*.jpg")),
        key=lambda n: int(n.split("_")[1].split(".")[0]),
    ) if frame_dir.is_dir() else []
    video["frames"] = [f"/api/videos/{frames_of}/frames/{n}" for n in names]
    video["file_available"] = Path(video["file_path"]).exists()
    try:
        video["origin"] = from_downloads.origin(video["file_path"], video.get("fingerprint"))
    except Exception:
        log.exception("reading downloads.db failed")
        video["origin"] = None
    return video


# ---------- videos saved by Download Any Content ----------

class FromDownloadsRequest(BaseModel):
    batch_ids: list[int] = Field(default_factory=list)
    file_ids: list[int] = Field(default_factory=list)
    analyze: bool = True


@app.get("/api/from-downloads/play/{file_id}")
def from_downloads_play(file_id: int):
    """Stream one downloaded video (Downloads → a list → ▶). Only files Download Any Content saved as videos."""
    f = downloader.store.file_by_id(file_id)
    if not f or f["kind"] != "video" or not Path(f["path"]).is_file():
        raise HTTPException(404, "That video isn't where it was saved. Is the drive connected?")
    return FileResponse(f["path"])


@app.get("/api/from-downloads")
def from_downloads_lists():
    """Each download list with saved videos, and how many of them are in the library and analyzed."""
    return from_downloads.lists()


@app.get("/api/from-downloads/count")
def from_downloads_count():
    return {"new": from_downloads.new_count()}


@app.get("/api/from-downloads/{batch_id}")
def from_downloads_posts(batch_id: int):
    out = from_downloads.posts(batch_id)
    if not out:
        raise HTTPException(404, "That download list isn't there any more.")
    return out


@app.post("/api/from-downloads/add")
def from_downloads_add(req: FromDownloadsRequest):
    """Add downloaded videos to the library where they are, and analyze them if asked."""
    if not req.batch_ids and not req.file_ids:
        raise HTTPException(400, "Choose a download list or some videos first.")
    out = from_downloads.add(req.batch_ids, req.file_ids, req.analyze)
    if out["queued"]:
        worker.wake()
    return out


class QueueRequest(BaseModel):
    ids: list[int] | None = None
    scope: str = "pending"  # pending | failed | unfinished | all | needs_audio
    folder: str = ""
    category: str = ""
    q: str = ""


@app.post("/api/analyze")
def queue_analysis(req: QueueRequest):
    queued = db.queue(ids=req.ids, scope=req.scope, folder=req.folder, category=req.category, q=req.q)
    if queued:
        worker.wake()
    return {"queued": queued}


@app.post("/api/queue/pause")
def pause_queue():
    """Stop after the current video. Remembered if the app restarts."""
    worker.pause()
    return {"paused": True}


@app.post("/api/queue/resume")
def resume_queue():
    worker.resume()
    return {"paused": False}


@app.post("/api/queue/continue")
def continue_queue():
    """End a cool-down or rest and start the next video now."""
    worker.skip_cooling()
    return {"ok": True}


@app.post("/api/queue/cancel")
def cancel_queue():
    """Take every waiting video out of the queue; they go back to 'Not analyzed'."""
    return {"cancelled": db.cancel_queue()}


class _Busy(Exception):
    pass


def _remove(video: dict, delete_file: bool) -> dict:
    """Remove one video from the library; see remove_video for what happens to the file."""
    from send2trash import send2trash

    if video["status"] == "analyzing" or video.get("audio_job") == "running":
        raise _Busy
    path = Path(video["file_path"])
    trashed = False
    uploaded = video["source"] == "upload" and path.resolve().is_relative_to(config.UPLOADS_DIR.resolve())
    if delete_file and not uploaded and path.exists():
        send2trash(str(path))  # before removing the entry: if this fails, nothing is lost
        trashed = True
    db.delete_video(video["id"])
    shutil.rmtree(config.FRAMES_DIR / str(video["id"]), ignore_errors=True)
    (config.THUMBS_DIR / f"{video['id']}.jpg").unlink(missing_ok=True)
    if uploaded:
        path.unlink(missing_ok=True)
    return {"trashed": trashed, "upload_deleted": uploaded}


@app.delete("/api/videos/{video_id}")
def remove_video(video_id: int, delete_file: bool = False):
    """Remove a video from the library.

    delete_file=false: the video file stays where it is (only the library entry goes).
    delete_file=true: the video file is moved to the macOS Trash (recoverable from there).
    Uploaded copies (in data/uploads) are always deleted, since the app made them.
    """
    video = _require(video_id)
    try:
        r = _remove(video, delete_file)
    except _Busy:
        raise HTTPException(409, "This video is being processed right now. Try again in a moment.") from None
    except Exception as e:
        raise HTTPException(500, f"Could not move the file to the Trash: {e}") from e
    return {"removed": video_id, **r}


GONE_CHECK_SECS = 30
_stop_watch = threading.Event()


def remove_gone_files() -> int:
    """Remove library entries whose video file was moved to the Trash or deleted (in Finder, say).

    Only a file missing from a folder that is still there counts. If the whole folder is gone
    (drive unplugged, folder renamed or moved), its videos stay in the library.
    """
    removed = 0
    for folder, videos in db.files_by_folder().items():
        try:
            names = set(os.listdir(folder))
        except OSError:
            continue  # folder gone or drive not connected: keep its videos
        for v in videos:
            path = v["file_path"]
            if os.path.basename(path) in names or os.path.exists(path):
                continue
            try:
                _remove(v, delete_file=False)
            except _Busy:
                continue  # being analyzed right now: try again next time
            removed += 1
    return removed


def _watch_gone_files() -> None:
    while True:
        try:
            n = remove_gone_files()
            if n:
                log.info("Removed %d video(s) whose file was moved to the Trash or deleted", n)
        except Exception:
            log.exception("Checking for deleted video files failed")
        if _stop_watch.wait(GONE_CHECK_SECS):
            return


class DeleteRequest(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=5000)
    delete_file: bool = False


@app.post("/api/videos/delete")
def remove_videos(req: DeleteRequest):
    """Remove many videos at once (same rules as removing one). Busy videos are skipped."""
    removed = trashed = busy = 0
    errors: list[str] = []
    for video_id in dict.fromkeys(req.ids):
        video = db.get_video(video_id)
        if not video:
            continue
        try:
            r = _remove(video, req.delete_file)
        except _Busy:
            busy += 1
            continue
        except OSError as e:  # send2trash failures
            errors.append(f"{video['file_name']}: {e}")
            continue
        removed += 1
        trashed += r["trashed"]
    return {"removed": removed, "trashed": trashed, "busy": busy, "errors": errors[:5], "failed": len(errors)}


# ---------- captions ----------

class CaptionRequest(BaseModel):
    ids: list[int] | None = None
    rewrite: bool = False
    category: str = ""
    folder: str = ""
    q: str = ""


@app.post("/api/captions")
def queue_captions(req: CaptionRequest):
    """Queue caption writing for analyzed videos: given ids, or every match of the current filters."""
    queued = db.queue_captions(ids=req.ids, rewrite=req.rewrite, category=req.category, folder=req.folder, q=req.q)
    if queued:
        worker.wake()
    return {"queued": queued}


@app.post("/api/captions/cancel")
def cancel_captions():
    return {"cancelled": db.cancel_captions()}


# ---------- speech: transcribe again, edit by hand ----------

@app.post("/api/videos/{video_id}/transcribe")
def transcribe_again(video_id: int):
    """Transcribe the speech again (the analysis is not redone). Replaces the current transcript."""
    video = _require(video_id)
    if video["status"] == "analyzing":
        raise HTTPException(409, "This video is being analyzed right now. Try again in a moment.")
    ok, reason = transcribe.available()
    if not ok:
        raise HTTPException(400, reason)
    if db.queue_transcription(video_id):
        worker.wake()
    return {"queued": True}


class TranscriptSegment(BaseModel):
    start: float = Field(ge=0)
    end: float | None = Field(default=None, ge=0)
    text: str


class TranscriptEdit(BaseModel):
    segments: list[TranscriptSegment]
    language: str | None = None


@app.put("/api/videos/{video_id}/transcript")
def edit_transcript(video_id: int, req: TranscriptEdit):
    """Save a transcript edited by hand (times in seconds). Edited transcripts are kept when the
    video is analyzed again; only "Transcribe again" replaces them."""
    video = _require(video_id)
    if video["status"] == "analyzing" or video.get("audio_job") in ("queued", "running"):
        raise HTTPException(409, "This video is being processed right now. Try again in a moment.")
    segments = []
    for s in sorted(req.segments, key=lambda s: s.start):
        text = " ".join(s.text.split())
        if not text:
            continue
        end = s.end if s.end is not None and s.end >= s.start else s.start
        segments.append({"start": round(s.start, 2), "end": round(end, 2), "text": text})
    old = video.get("speech") or {}
    language = (req.language or old.get("language") or video.get("audio_lang") or "").lower() or None
    has_text = bool(segments)
    result = {
        **old,
        "status": "speech" if has_text else (old.get("status") if old.get("status") == "no_audio" else "no_speech"),
        "language": language if has_text else None,
        "language_name": (transcribe.LANGUAGE_NAMES.get(language or "", (language or "").upper() or None)
                          if has_text else None),
        "text": " ".join(s["text"] for s in segments),
        "segments": segments,
        "edited": True,
        "edited_at": time.time(),
    }
    db.save_transcript(video_id, result)
    return {"ok": True, "segments": len(segments)}


class SettingsRequest(BaseModel):
    auto_captions: bool | None = None
    heat_guard: bool | None = None
    rest_seconds: int | None = None


@app.post("/api/settings")
def update_settings(req: SettingsRequest):
    if req.auto_captions is not None:
        db.set_setting("auto_captions", "1" if req.auto_captions else None)
    if req.heat_guard is not None:
        db.set_setting("heat_guard", None if req.heat_guard else "0")
    if req.rest_seconds is not None:
        db.set_setting("rest_seconds", str(max(0, min(req.rest_seconds, 300))) if req.rest_seconds > 0 else None)
    return {"auto_captions": db.get_setting("auto_captions") == "1",
            "heat_guard": worker.heat_guard(), "rest_seconds": worker.rest_seconds()}


# ---------- discarded copies ----------

class IdsRequest(BaseModel):
    ids: list[int] = Field(default_factory=list)


@app.post("/api/videos/keep")
def keep_discarded(req: IdsRequest):
    """Move discarded videos back: text ones to Analyzed (never discarded for text again), copies analyzed."""
    result = db.keep_discarded(req.ids)
    if result["queued"]:
        worker.wake()
    return result


# ---------- text on screen ----------

def _text_check_info() -> dict:
    return {**screentext.status(), "auto": text_check_on(), "counts": db.text_counts(screentext.RULE),
            "job": textcheck.state()}


@app.get("/api/text-check")
def text_check_info():
    """How many analyzed videos were checked for text, how many have it, and the running check."""
    return _text_check_info()


class TextCheckRequest(BaseModel):
    action: str = Field("start", pattern="^(start|stop)$")


@app.post("/api/text-check")
def text_check_run(req: TextCheckRequest):
    """Check every analyzed video not checked yet (from its saved frames), or stop the check."""
    if req.action == "stop":
        textcheck.stop()
    else:
        if screentext.helper() is None:  # builds the reader the first time (about 10 s)
            raise HTTPException(503, screentext.status()["hint"] or "The text check isn't available on this Mac.")
        textcheck.start()
    return _text_check_info()


class TextCheckSettings(BaseModel):
    auto: bool


@app.post("/api/text-check/settings")
def text_check_settings(req: TextCheckSettings):
    """Check new videos for text before analyzing them (on by default)."""
    db.set_setting("text_check", None if req.auto else "0")
    return _text_check_info()


@app.post("/api/videos/analyze-anyway")
def analyze_anyway(req: IdsRequest):
    """Analyze discarded copies after all."""
    queued = db.analyze_anyway(req.ids)
    if queued:
        worker.wake()
    return {"queued": queued}



# ---------- export copies with metadata ----------

class ExportRequest(BaseModel):
    ids: list[int] | None = None
    category: str = ""
    folder: str = ""
    q: str = ""
    dest: str = ""
    skip_copies: bool = True
    rename: bool = True
    metadata: bool = True
    finder_tags: bool = True
    caption_files: bool = True
    by_category: bool = True


@app.get("/api/export/preview")
def export_preview(category: str = "", folder: str = "", q: str = "", dest: str = "", skip_copies: bool = True):
    """What an export of the current view would contain, for the export dialog."""
    all_rows = db.export_candidates(category=category, folder=folder, q=q, skip_copies=False)
    rows = [r for r in all_rows if not (skip_copies and r["duplicate_of"])]
    target = Path(dest.strip() or config.EXPORT_DIR).expanduser()
    probe_dir = target
    while not probe_dir.exists() and probe_dir != probe_dir.parent:
        probe_dir = probe_dir.parent
    return {
        "count": len(rows),
        "copies": len(all_rows) - len(rows) if skip_copies else sum(1 for r in all_rows if r["duplicate_of"]),
        "with_captions": sum(1 for r in rows if r["seo_status"] == "done"),
        "already_exported": sum(1 for r in rows if r["exported_path"] and Path(r["exported_path"]).exists()),
        "bytes": sum(r["size_bytes"] or 0 for r in rows),
        "dest": str(target),
        "free_bytes": shutil.disk_usage(probe_dir).free,
    }


@app.post("/api/export/start")
def export_start(req: ExportRequest):
    dest = Path(req.dest.strip() or config.EXPORT_DIR).expanduser()
    if not dest.is_absolute():
        raise HTTPException(400, "Please give a full folder path, like /Users/you/Movies/Export")
    rows = db.export_candidates(ids=req.ids, category=req.category, folder=req.folder, q=req.q,
                                skip_copies=req.skip_copies)
    options = {k: getattr(req, k) for k in ("rename", "metadata", "finder_tags", "caption_files", "by_category")}
    try:
        return exporter.start(rows, dest, options)
    except ExportBusy as e:
        raise HTTPException(409, str(e)) from e
    except (ExportError, OSError) as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/export/cancel")
def export_cancel():
    exporter.cancel()
    return {"ok": True}


@app.post("/api/export/reveal")
def export_reveal():
    """Open the last export folder in Finder."""
    job = exporter.status()
    if not job or not Path(job["dest"]).exists():
        raise HTTPException(404, "No export folder yet")
    subprocess.run(["open", job["dest"]], check=False, timeout=10)
    return {"ok": True}


@app.post("/api/videos/{video_id}/reveal")
def reveal(video_id: int, target: str = "original"):
    """Show the video file (or its exported copy) selected in a Finder window."""
    video = _require(video_id)
    path = Path(video["exported_path"] if target == "export" and video.get("exported_path") else video["file_path"])
    if not path.exists():
        raise HTTPException(404, "File not found. Is the drive connected?")
    subprocess.run(["open", "-R", str(path)], check=False, timeout=10)
    return {"ok": True}


# ---------- media ----------

@app.get("/api/videos/{video_id}/thumb")
def thumb(video_id: int):
    out = config.THUMBS_DIR / f"{video_id}.jpg"
    if not out.exists():
        video = _require(video_id)
        path = Path(video["file_path"])
        if not path.exists() or not media.thumbnail(path, out, video["duration_sec"]):
            raise HTTPException(404, "No thumbnail")
    return FileResponse(out, headers={"Cache-Control": "max-age=86400"})


@app.get("/api/videos/{video_id}/frames/{name}")
def frame(video_id: int, name: str):
    if not FRAME_NAME.match(name):
        raise HTTPException(400, "Bad frame name")
    path = config.FRAMES_DIR / str(video_id) / name
    if not path.exists():
        raise HTTPException(404, "Frame not found")
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.get("/api/videos/{video_id}/stream")
def stream(video_id: int):
    video = _require(video_id)
    path = Path(video["file_path"])
    if not path.exists():
        raise HTTPException(404, "File not found. Is the drive connected?")
    return FileResponse(path)


# ---------- pages ----------
# Home is /, and each tool's page is /<id>, from static/tools/<id>/index.html (see static/tools/registry.js).
# Registered last so it never shadows an API route.

TOOLS_DIR = STATIC_DIR / "tools"
TOOL_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def _page(path: Path) -> FileResponse:
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.get("/", include_in_schema=False)
def home():
    return _page(STATIC_DIR / "home" / "index.html")


@app.get("/{tool_id}", include_in_schema=False)
def tool_page(tool_id: str):
    page = TOOLS_DIR / tool_id / "index.html"
    if not TOOL_ID.match(tool_id) or not page.is_file():
        raise HTTPException(404, "There is no tool at this address.")
    return _page(page)
