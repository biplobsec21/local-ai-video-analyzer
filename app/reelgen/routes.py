"""HTTP API for the Reel Generator, under /api/reel-generator."""

import array
import json
import logging
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .. import analyzer, config, db, folders, media, transcribe
from . import audio as reel_audio
from . import covers, effects, fonts, matcher, store, subtitles, timeline
from . import seo as reel_seo
from . import transcript as tx
from .worker import ReelWorker

log = logging.getLogger("reelgen.routes")
router = APIRouter(prefix="/api/reel-generator", tags=["reel-generator"])
worker = ReelWorker()
MEDIA_EXTENSIONS = config.VIDEO_EXTENSIONS | config.AUDIO_EXTENSIONS
PEAKS_PER_SECOND = 50
BAD_NAME = re.compile(r"[^\w.\-\[\]() ]", re.UNICODE)


def _project_or_404(project_id: int) -> dict:
    p = store.get_project(project_id)
    if not p:
        raise HTTPException(404, "That project isn't there any more.")
    return p


def _audio_info(path: Path) -> tuple[bool, float]:
    """(has an audio stream, length in seconds) via ffprobe."""
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index:format=duration",
             "-of", "json", str(path)], capture_output=True, text=True, timeout=60, check=False)
        data = json.loads(res.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return False, 0.0
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return bool(data.get("streams")), duration


def _picture(path: Path) -> tuple[int, int]:
    """The width and height of a media file's own picture, (0, 0) when it is only sound."""
    try:
        info = media.probe(path)
        return int(info.get("width") or 0), int(info.get("height") or 0)
    except (media.MediaError, OSError, ValueError):
        return 0, 0


def source_picture(p: dict) -> tuple[int, int]:
    """The reel's narration file's picture, looked up once and kept (reels made before it was kept: on first use)."""
    if p.get("source_width") is None:
        w, h = _picture(Path(p.get("audio_path") or ""))
        store.set_source_size(p["id"], w, h)
        p["source_width"], p["source_height"] = w, h
    return int(p["source_width"] or 0), int(p["source_height"] or 0)


def original_card(p: dict) -> dict:
    """The footage panel's card for the reel's own video (clip video_id 0)."""
    w, h = source_picture(p)
    return {"id": timeline.ORIGINAL, "file_name": "Original video", "duration": p.get("duration"), "width": w,
            "height": h, "category": None, "subcategory": "the reel's own video", "scene": None, "tags": [],
            "text": False, "original": True, "exists": Path(p.get("audio_path") or "").is_file()}


def default_settings() -> dict:
    """The settings every new reel starts with. Defaults saved before the vintage finish existed get it on."""
    saved = store.get_setting("default_settings") or {}
    if "finish" not in saved:
        saved = {**saved, "finish": effects.DEFAULT_SETTINGS["finish"]}
    return effects.clean_settings(saved, base=effects.DEFAULT_SETTINGS)


# ---------- status and catalog ----------

STARTED = time.time()  # when this server loaded its code
APP_DIR = Path(__file__).resolve().parent.parent
_stale: dict = {"at": 0.0, "value": False}


def code_changed() -> bool:
    """Has the app's Python code changed on disk since this server started? Then the page (read fresh from disk)
    is newer than the server running it, and new options are ignored until the app is restarted. Looked at every
    30 seconds at most."""
    if time.time() - _stale["at"] > 30:
        newest = 0.0
        for f in APP_DIR.rglob("*.py"):
            try:
                newest = max(newest, f.stat().st_mtime)
            except OSError:
                continue
        _stale.update(at=time.time(), value=newest > STARTED + 1)
    return _stale["value"]


@router.get("/status")
def status():
    ffmpeg = config.ffmpeg_libass()
    ok, reason = transcribe.available()
    cur = worker.current
    return {
        "ffmpeg": ffmpeg,
        "ffmpeg_hint": None if ffmpeg else config.FFMPEG_HINT,
        "transcribe": ok,
        "transcribe_hint": reason,
        "current": {"id": cur["id"], "kind": cur["kind"], "project_id": cur["project_id"]} if cur else None,
        "db_error": store.MIGRATION_ERROR,
        "restart_needed": code_changed(),  # the app was updated while it ran
        "features": ["original", "groups", "audio", "talks"],  # what this server knows, for the page to check
        **({} if store.MIGRATION_ERROR else {
            "export_folder": store.get_setting("export_folder") or str(config.REEL_EXPORT_DIR),
            **store.queue_counts(),
        }),
    }


@router.get("/catalog")
def catalog():
    return {**effects.catalog(), "categories": analyzer.CATEGORIES, "custom_categories": db.custom_categories(),
            "default_settings": default_settings()}


class SettingsBody(BaseModel):
    settings: dict


@router.get("/footage-focus")
def footage_focus():
    """What the footage focus can be: library categories and common topics, with their video counts."""
    return matcher.focus_options()


class FocusBody(BaseModel):
    footage: dict


@router.post("/footage-focus/count")
def footage_focus_count(body: FocusBody):
    """How many analyzed videos a footage focus covers."""
    return {"count": matcher.focus_count(effects.clean_footage(body.footage))}


@router.put("/defaults")
def save_defaults(body: SettingsBody):
    clean = {**effects.clean_settings(body.settings, base=default_settings()),
             "overlays": [], "audio": []}  # these belong to one reel
    store.set_setting("default_settings", clean)
    return clean


# ---------- projects ----------

@router.get("/projects")
def list_projects():
    return {"projects": store.list_projects(), "active": store.active_jobs()}


@router.post("/projects")
def upload(files: list[UploadFile] = File(...)):  # noqa: B008 (FastAPI's way to declare an upload)
    """One project per uploaded audio or video file; its sound is the reel's narration."""
    created, skipped = [], []
    settings = default_settings()
    for f in files:
        name = Path(f.filename or "narration").name
        ext = Path(name).suffix.lower()
        if ext not in MEDIA_EXTENSIONS:
            skipped.append({"file": name, "reason": "Not an audio or video file"})
            continue
        pid = store.create_project(Path(name).stem[:120] or "Reel", name, 0, settings)
        folder = store.project_dir(pid)
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / ("narration" + ext)
        with dest.open("wb") as out:
            shutil.copyfileobj(f.file, out, 1024 * 1024)
        has_audio, duration = _audio_info(dest)
        if not has_audio or duration <= 0:
            store.delete_project(pid)
            skipped.append({"file": name, "reason": "No sound in this file"})
            continue
        store.set_audio(pid, dest, round(duration, 3))
        store.add_job(pid, "transcribe")
        created.append(pid)
    worker.wake()
    return {"created": created, "skipped": skipped}


# ---------- bulk drafts: many narrations at once, from a folder or from Download Any Content ----------

BULK_MAX = 500


def _place_narration(src: Path, dest: Path) -> None:
    """Give the project its own narration file: a hard link when it's on the same disk (no extra space; deleting
    the reel later leaves the original alone), otherwise a copy."""
    try:
        os.link(src, dest)
    except OSError:
        shutil.copy2(src, dest)


@router.get("/sources/folder")
def source_folder(path: str = ""):
    """Subfolders and audio/video files of a folder, each file marked if it already became a reel."""
    if not path.strip():
        return {"path": "", "parent": None, "dirs": folders.places(), "files": []}
    folder = Path(path.strip()).expanduser()
    if not folder.is_dir():
        raise HTTPException(404, f"Folder not found: {folder}")
    dirs, files = [], []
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
            elif Path(entry.name).suffix.lower() in MEDIA_EXTENSIONS:
                st = entry.stat()
                files.append({"name": entry.name, "path": entry.path, "size": st.st_size, "modified": st.st_mtime,
                              "audio_only": Path(entry.name).suffix.lower() in config.AUDIO_EXTENSIONS})
        except OSError:
            continue
    files = files[:2000]
    made = store.made_from([f["path"] for f in files])
    for f in files:
        f["reel_id"] = made.get(f["path"])
    parent = str(folder.parent) if folder.parent != folder else ""
    return {"path": str(folder), "parent": parent, "dirs": dirs[:1000], "files": files}


class MadeBody(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=5000)


@router.post("/sources/made")
def source_made(body: MadeBody):
    """Which of these files already became a reel (by path): {path: reel id}."""
    return {"made": store.made_from(body.paths)}


@router.get("/sources/file")
def source_file(path: str):
    """A narration video, for its preview in the picker."""
    p = Path(path).expanduser()
    if p.suffix.lower() not in config.VIDEO_EXTENSIONS or not p.is_file():
        raise HTTPException(404, "Not a video file here.")
    return FileResponse(p)


class BulkItem(BaseModel):
    path: str
    title: str | None = Field(None, max_length=300)
    download_file_id: int | None = None
    # only these stretches of the file (seconds), played in this order: a talk's hook, then the talk
    parts: list[tuple[float, float]] | None = Field(None, min_length=1, max_length=4)
    language: str | None = Field(None, max_length=8)  # what is spoken, when it is known already


BULK_CUT_MAX = 600  # seconds of a reel cut from a longer file


def _stretches(parts: list[tuple[float, float]], duration: float) -> list[tuple[float, float]] | None:
    """The stretches inside the file, or None when they make no reel."""
    out = [(round(a, 3), round(min(b, duration), 3)) for a, b in parts]
    if any(not (math.isfinite(a) and math.isfinite(b)) or a < 0 or b - a < 0.3 for a, b in out):
        return None
    return out if 1 <= sum(b - a for a, b in out) <= BULK_CUT_MAX else None


class BulkBody(BaseModel):
    name: str = Field("", max_length=120)
    source_kind: str = Field("files", pattern="^(downloads|folder|files|bucket|scholars)$")
    source_ref: str | None = Field(None, max_length=2000)
    items: list[BulkItem] = Field(..., min_length=1, max_length=BULK_MAX)
    skip_made: bool = True
    batch: bool = True  # list these drafts together as a batch
    settings: dict | None = None  # the look of every draft (cleaned over the default); None: the default
    clear_bucket: bool = False  # take the videos that became drafts out of the bucket
    seo: bool = False  # write each draft's YouTube SEO once it is transcribed and has footage
    seo_research: bool = True  # with it, look up YouTube and Google searches
    original: bool = False  # keep each video's own picture: no library footage is matched
    tags: list[str] = Field(default_factory=list, max_length=store.TAGS_MAX)  # groups to put every draft in


@router.post("/bulk")
def bulk(body: BulkBody):
    """Make a draft reel of every file: each is transcribed, then matched with library footage, one after
    another in the background; with `original`, a video keeps its own picture instead (a file with only sound is
    still matched). Every draft goes in the groups `tags`. Files that already became a reel are skipped (unless
    skip_made is off)."""
    settings = effects.clean_settings(body.settings, base=default_settings()) if body.settings else default_settings()
    seen: set[str] = set()
    todo: list[tuple[BulkItem, Path, str | None]] = []
    skipped: list[dict] = []
    for it in body.items:
        src = Path(it.path).expanduser()
        if str(src) in seen:
            continue
        seen.add(str(src))
        if src.suffix.lower() not in MEDIA_EXTENSIONS:
            skipped.append({"file": src.name, "reason": "Not an audio or video file"})
            continue
        if not src.is_file():
            skipped.append({"file": src.name, "reason": "The file isn't there any more"})
            continue
        try:
            fp = media.fingerprint(src)
        except OSError:
            fp = None
        todo.append((it, src, fp))
    if body.skip_made and todo:
        made = store.made_from([str(src) for _, src, _ in todo], [fp for _, _, fp in todo if fp])
        keep = []
        for it, src, fp in todo:
            if str(src) in made or (fp and fp in made):
                skipped.append({"file": src.name, "reason": "Already a reel", "reel_id": made.get(str(src)) or made[fp]})
            else:
                keep.append((it, src, fp))
        todo = keep
    if not todo:
        return {"batch_id": None, "created": [], "skipped": skipped}

    name = " ".join(body.name.split()) or (Path(body.source_ref).name if body.source_kind == "folder" and body.source_ref
                                           else time.strftime("Batch %d %b %H:%M"))
    batch_id = store.create_batch(name[:120], body.source_kind, body.source_ref) if body.batch else None
    created = []
    made_paths: list[str] = []
    matched: list[str] = []  # asked to keep their own picture, but they have none
    tags = store.clean_tags(body.tags)
    for it, src, fp in todo:
        title = " ".join((it.title or "").split())[:120] or src.stem[:120] or "Reel"
        own = _picture(src) if body.original else (0, 0)
        keep_own = body.original and own[0] > 0
        if body.original and not keep_own:
            matched.append(src.name)
        reel_settings = {**settings, "footage": {**settings["footage"], "original": keep_own}}
        pid = store.create_project(title, src.name, 0, reel_settings, batch_id=batch_id, source_path=str(src),
                                   source_fingerprint=fp, source_download_id=it.download_file_id)
        try:  # a file either becomes a whole draft or leaves nothing behind
            folder = store.project_dir(pid)
            folder.mkdir(parents=True, exist_ok=True)
            if it.parts:  # cut by the queue, before it is transcribed
                has_audio, duration = _audio_info(src)
                parts = _stretches(it.parts, duration)
                if not has_audio or not parts:
                    store.delete_project(pid)
                    skipped.append({"file": src.name, "reason": "That part of the video can't be cut" if has_audio else "No sound in this file"})
                    continue
                store.set_audio(pid, "", round(sum(b - a for a, b in parts), 3))
                if tags:
                    store.set_tags(pid, tags)
                store.add_job(pid, "transcribe", {"cut": {"source": str(src), "parts": parts}, "language": it.language or None})
                if body.seo:
                    store.add_job(pid, "seo", {"language": "auto", "research": body.seo_research})
                created.append(pid)
                made_paths.append(str(src))
                continue
            dest = folder / ("narration" + src.suffix.lower())
            _place_narration(src, dest)
            has_audio, duration = _audio_info(dest)
            if not has_audio or duration <= 0:
                store.delete_project(pid)
                skipped.append({"file": src.name, "reason": "No sound in this file"})
                continue
            store.set_audio(pid, dest, round(duration, 3))
            if body.original:
                store.set_source_size(pid, *own)
            if tags:
                store.set_tags(pid, tags)
            store.add_job(pid, "transcribe", {"language": it.language} if it.language else None)
            if body.seo:  # waits behind the transcription and footage suggestions
                store.add_job(pid, "seo", {"language": "auto", "research": body.seo_research})
        except OSError as e:
            store.delete_project(pid)
            skipped.append({"file": src.name, "reason": f"Couldn't read it ({e.strerror or e})"})
            continue
        except Exception as e:  # one bad file must not stop the rest
            log.exception("bulk draft from %s failed", src)
            store.delete_project(pid)
            skipped.append({"file": src.name, "reason": f"Unexpected error: {e}"})
            continue
        created.append(pid)
        made_paths.append(str(src))
    if not created and batch_id:
        store.delete_batch_if_empty(batch_id)
        batch_id = None
    elif body.clear_bucket:
        store.bucket_remove(made_paths)
    worker.wake()
    return {"batch_id": batch_id, "name": name, "created": created, "skipped": skipped,
            "matched": [m for m in matched if m in {Path(p).name for p in made_paths}]}


# ---------- the bucket: videos set aside to make reels of later ----------

class BucketItem(BaseModel):
    path: str = Field(..., max_length=4000)
    title: str | None = Field(None, max_length=300)
    download_file_id: int | None = None
    cover_file_id: int | None = None
    platform: str | None = Field(None, max_length=40)
    username: str | None = Field(None, max_length=200)
    duration: float | None = Field(None, ge=0)
    size_bytes: int | None = Field(None, ge=0)


class BucketAdd(BaseModel):
    items: list[BucketItem] = Field(..., min_length=1, max_length=BULK_MAX)


class BucketRemove(BaseModel):
    paths: list[str] = Field(..., min_length=1, max_length=5000)


@router.get("/bucket")
def bucket():
    """Everything in the bucket, with whether its file is still there and whether it already became a reel."""
    items = store.bucket_list()
    made = store.made_from([b["path"] for b in items])
    for b in items:
        b["found"] = os.path.isfile(b["path"])
        b["reel_id"] = made.get(b["path"])
    return {"items": items, "count": len(items)}


@router.post("/bucket")
def bucket_add(body: BucketAdd):
    """Put videos in the bucket (adding one that is already there just refreshes its details)."""
    items = []
    for it in body.items:
        p = Path(it.path).expanduser()
        if p.suffix.lower() not in MEDIA_EXTENSIONS:
            raise HTTPException(400, f"{p.name} isn't a video or audio file.")
        items.append({**it.model_dump(), "path": str(p)})
    count = store.bucket_add(items)
    return {"count": count, "paths": store.bucket_paths()}


@router.post("/bucket/remove")
def bucket_remove(body: BucketRemove):
    count = store.bucket_remove(body.paths)
    return {"count": count, "paths": store.bucket_paths()}


@router.get("/batches")
def batches():
    return {"batches": store.list_batches()}


@router.get("/projects/{project_id}")
def get_project(project_id: int):
    store.relink_clips(project_id)  # footage re-imported under a new library id is found again
    p = _project_or_404(project_id)
    p["settings"] = effects.clean_settings(p.get("settings"))
    p["jobs"] = {k: store.latest_job(project_id, k) for k in ("transcribe", "suggest", "export")}
    clips = p.get("timeline") or []
    sugg = store.suggestions(project_id)
    ids = [c["video_id"] for c in clips] + [s["video_id"] for items in sugg.values() for s in items]
    p["videos"] = {str(k): v for k, v in matcher.cards(ids).items()}
    w, _ = source_picture(p)
    p["has_picture"] = w > 0  # the narration file has its own picture: the reel can keep it
    if w > 0 or timeline.ORIGINAL in ids:  # its card, for the clip or for "Use the original video"
        p["videos"][str(timeline.ORIGINAL)] = original_card(p)
    p["suggestions"] = {str(k): v for k, v in sugg.items()}
    p.pop("audio_path", None)
    return p


@router.get("/projects/{project_id}/original.jpg")
def original_still(project_id: int):
    """A small picture of the reel's own video (for its clip on the timeline and its card), made once and kept."""
    p = _project_or_404(project_id)
    src = Path(p.get("audio_path") or "")
    cache = store.project_dir(project_id) / "original.jpg"
    if not cache.is_file() and src.is_file():
        at = min(1.0, (p.get("duration") or 0) / 2)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{at:.2f}", "-i", str(src), "-frames:v", "1",
                        "-vf", "scale=360:-2", "-q:v", "4", "-y", str(cache)], capture_output=True, timeout=60, check=False)
    if not cache.is_file():
        raise HTTPException(404, "This reel's file has no picture.")
    return FileResponse(cache, headers={"Cache-Control": "max-age=3600"})


class TagsBody(BaseModel):
    tags: list[str] = Field(default_factory=list, max_length=50)


@router.get("/tags")
def tags_list():
    """The groups reels are in, with how many reels each has."""
    return {"tags": store.list_tags()}


@router.put("/projects/{project_id}/tags")
def tags_set(project_id: int, body: TagsBody):
    """Put a reel in these groups (replaces the ones it was in)."""
    _project_or_404(project_id)
    return {"tags": store.set_tags(project_id, body.tags)}


class ProjectBody(BaseModel):
    version: int
    name: str | None = Field(None, max_length=120)
    transcript: dict | None = None
    timeline: list[dict] | None = None
    settings: dict | None = None


@router.put("/projects/{project_id}")
def save_project(project_id: int, body: ProjectBody):
    """Save editor changes. Refused with 409 when the project changed since `version` was loaded."""
    p = _project_or_404(project_id)
    fields: dict = {}
    if body.name is not None:
        name = " ".join(body.name.split())
        if not name:
            raise HTTPException(400, "Give the project a name.")
        fields["name"] = name
    if body.transcript is not None:
        fields["transcript"] = tx.mark_edits(p.get("transcript"), tx.normalize(body.transcript, p["duration"]))
    if body.timeline is not None:
        fields["timeline"] = timeline.normalize(body.timeline, p["duration"])
        if fields["timeline"] and (p.get("note") or "").startswith("No speech found"):
            fields["note"] = None  # footage was added by hand: the hint has done its job
    if body.settings is not None:
        # a page from before the vintage finish leaves it out: the reel keeps its own
        fields["settings"] = effects.clean_settings(body.settings, base=effects.clean_settings(p.get("settings")))
    try:
        version = store.update_project(project_id, fields, version=body.version)
    except store.StaleVersion as e:
        raise HTTPException(409, "This project was changed elsewhere (new footage suggestions?). "
                                 "Reload to see the latest version.") from e
    out = {"version": version}
    if "transcript" in fields:
        out["transcript"] = fields["transcript"]
    if "timeline" in fields:
        out["timeline"] = fields["timeline"]
    return out


@router.delete("/projects/{project_id}")
def delete_project(project_id: int):
    batch = _project_or_404(project_id).get("batch_id")
    for job in store.active_jobs():
        if job["project_id"] == project_id:
            worker.cancel(job["id"])
    store.delete_project(project_id)
    if batch:
        store.delete_batch_if_empty(batch)
    return {"deleted": project_id}


class RetranscribeBody(BaseModel):
    replace: bool = False


@router.post("/projects/{project_id}/transcribe")
def transcribe_again(project_id: int, body: RetranscribeBody):
    """Transcribe again (after a failure, or replacing hand corrections when `replace` is set)."""
    p = _project_or_404(project_id)
    edited = any(s.get("edited") for s in (p.get("transcript") or {}).get("segments") or [])
    if edited and not body.replace:
        raise HTTPException(409, "This transcript has corrections that would be lost. Confirm to replace them.")
    if store.has_job(project_id, "transcribe"):
        return {"queued": False}
    # a draft whose video was not cut yet still has to be
    cut = ((store.latest_job(project_id, "transcribe") or {}).get("params") or {}).get("cut")
    store.add_job(project_id, "transcribe", {"cut": cut} if cut else None)
    store.set_stage(project_id, "waiting")
    worker.wake()
    return {"queued": True}


class SuggestBody(BaseModel):
    segment: int | None = None
    replace_manual: bool = False
    rerank: bool = False  # only the footage focus changed: reuse the keywords the AI already gave
    rebuild: bool = False  # regenerate: a fresh footage timeline, hand-picked and split clips included


@router.post("/projects/{project_id}/suggest")
def suggest(project_id: int, body: SuggestBody):
    p = _project_or_404(project_id)
    if not (p.get("transcript") or {}).get("segments"):
        raise HTTPException(400, "There is no transcript to find footage for yet.")
    store.add_job(project_id, "suggest", body.model_dump())
    worker.wake()
    return {"queued": True}


@router.get("/projects/{project_id}/audio")
def audio(project_id: int):
    with store.connect() as c:
        row = c.execute("SELECT audio_path FROM projects WHERE id=?", (project_id,)).fetchone()
    if not row or not Path(row["audio_path"]).exists():
        raise HTTPException(404, "The narration file is missing.")
    return FileResponse(row["audio_path"])


@router.get("/projects/{project_id}/peaks")
def peaks(project_id: int):
    """Loudness for the waveform: PEAKS_PER_SECOND values from 0 to 1 (worked out once, then kept)."""
    with store.connect() as c:
        row = c.execute("SELECT audio_path FROM projects WHERE id=?", (project_id,)).fetchone()
    if not row:
        raise HTTPException(404, "That project isn't there any more.")
    return _peaks(Path(row["audio_path"]), store.project_dir(project_id) / "peaks.json")


def _peaks(source: Path, cache: Path) -> Response:
    if cache.exists():
        return Response(cache.read_text(), media_type="application/json")
    rate = 8000
    res = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-vn", "-ac", "1",
                          "-ar", str(rate), "-f", "s16le", "-"], capture_output=True, timeout=300, check=False)
    samples = array.array("h")
    samples.frombytes(res.stdout[: len(res.stdout) // 2 * 2])
    step = rate // PEAKS_PER_SECOND
    values = [max((abs(x) for x in samples[i:i + step]), default=0) for i in range(0, len(samples), step)]
    top = max(values, default=0) or 1
    data = json.dumps({"per_second": PEAKS_PER_SECOND, "peaks": [round(v / top, 3) for v in values]})
    cache.write_text(data)
    return Response(data, media_type="application/json")


@router.get("/projects/{project_id}/transcript.{kind}")
def download_transcript(project_id: int, kind: str):
    p = _project_or_404(project_id)
    t = p.get("transcript") or {"segments": []}
    makers = {"srt": (tx.to_srt, ".srt"), "words.srt": (tx.to_word_srt, ".words.srt"), "txt": (tx.to_txt, ".txt")}
    if kind not in makers:
        raise HTTPException(404, "Use .srt, .words.srt or .txt")
    make, suffix = makers[kind]
    filename = BAD_NAME.sub("_", p["name"]) + suffix
    return Response(make(t), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_quote(filename)}"})


def _quote(name: str) -> str:
    from urllib.parse import quote

    return quote(name)


class LayoutBody(BaseModel):
    transcript: dict | None = None
    settings: dict | None = None
    duration: float | None = None


@router.post("/subtitle-layout")
def subtitle_layout(body: LayoutBody):
    """Subtitle groups and style for the editor's preview: the same layout the export burns in."""
    settings = effects.clean_settings(body.settings)
    t = tx.normalize(body.transcript, body.duration)
    return {"layout": subtitles.layout(t, settings), "transcript": t}


# ---------- library ----------

@router.get("/library")
def library(q: str = "", category: str = "", limit: int = 40, offset: int = 0):
    return matcher.search(q.strip(), category, max(1, min(limit, 100)), max(0, offset))


@router.get("/projects/{project_id}/suggestions/{segment}")
def segment_suggestions(project_id: int, segment: int):
    _project_or_404(project_id)
    items = store.suggestions(project_id, segment).get(segment, [])
    cards = matcher.cards([s["video_id"] for s in items])
    return {"items": [{**s, "video": cards.get(s["video_id"])} for s in items if cards.get(s["video_id"])]}


# ---------- export ----------

class ExportBody(BaseModel):
    folder: str = ""
    name: str = Field("", max_length=150)


@router.post("/projects/{project_id}/export")
def export(project_id: int, body: ExportBody):
    from . import render

    p = _project_or_404(project_id)
    try:
        render.preflight(p)
    except render.RenderError as e:
        raise HTTPException(400, str(e)) from e
    folder = Path(body.folder.strip() or store.get_setting("export_folder") or config.REEL_EXPORT_DIR).expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise HTTPException(400, f"Can't use that folder: {e}") from e
    store.set_setting("export_folder", str(folder))
    default = p["name"]  # with the [number] of the download it came from, as the page suggests
    if (ids := store.file_ids(p.get("source_name") or "")) and f"[{ids[0]}]" not in default:
        default = f"{default} [{ids[0]}]"
    name = " ".join((body.name or default).split()) or default
    job = store.add_job(project_id, "export", {"folder": str(folder), "name": name})
    worker.wake()
    return {"job": job, "folder": str(folder)}


# ---------- export records (read only) ----------

@router.get("/exports")
def list_exports(project_id: int | None = None, limit: int = 50, offset: int = 0):
    """Exported files, newest first (optionally of one reel), each saying whether the file is still there."""
    items, total = store.list_exports(project_id, max(1, min(limit, 500)), max(0, offset))
    return {"items": items, "total": total}


@router.get("/exports/{export_id}")
def get_export(export_id: int):
    """One export with the sentences and clips that went into it, as they were then."""
    e = store.get_export(export_id)
    if not e:
        raise HTTPException(404, "There is no such export.")
    return e


@router.get("/jobs")
def jobs():
    return {"active": store.active_jobs()}


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: int):
    if not worker.cancel(job_id):
        raise HTTPException(404, "That job already finished.")
    return {"canceled": job_id}


class RevealBody(BaseModel):
    path: str


@router.post("/reveal")
def reveal(body: RevealBody):
    """Show an exported reel in Finder (only files this tool exported)."""
    with store.connect() as c:
        known = c.execute("SELECT 1 FROM jobs WHERE output_path=? UNION SELECT 1 FROM projects WHERE last_export_path=? "
                          "UNION SELECT 1 FROM exports WHERE file_path=?", (body.path, body.path, body.path)).fetchone()
    if not known or not Path(body.path).exists():
        raise HTTPException(404, "That file isn't there any more.")
    subprocess.run(["open", "-R", body.path], check=False)
    return {"ok": True}


# ---------- YouTube SEO, from what is said ----------

BUSY_STAGES = ("waiting", "transcribing", "transcribed", "suggesting")


def _seo_out(seo: dict | None, p: dict) -> dict:
    has_text = bool((p.get("transcript") or {}).get("segments"))
    job = store.latest_job(p["id"], "seo")
    pending = job if job and job["status"] in ("queued", "running") else None
    t = store.thumbnail_get(p["id"])
    b = reel_seo.brief(p)
    checks = reel_seo.checks(seo, p.get("duration"), store.seo_titles(p["id"]), b=b) if seo else None
    out = {"seo": {**seo, "checks": checks, "score": reel_seo.score(checks)} if seo else None, "has_text": has_text,
           "about": b["about"], "on_screen": reel_seo.shown_lines(b["shown"], b["text"]),
           "thumbnail": {"url": f"{API}/projects/{p['id']}/thumbnail.jpg?v={int(t['updated_at'])}",
                         "width": t["width"], "height": t["height"],
                         "covers": _covers_out(p["id"], int(t["updated_at"]), t)} if t else None,
           "languages": reel_seo.LANGUAGES,
           "pending": {"status": pending["status"], "note": pending.get("error")} if pending else None}
    return out


@router.get("/projects/{project_id}/seo")
def seo_get(project_id: int):
    p = _project_or_404(project_id)
    return _seo_out(store.seo_get(project_id), p)


class AboutBody(BaseModel):
    about: str = Field("", max_length=2000)


@router.put("/projects/{project_id}/seo/about")
def seo_about(project_id: int, body: AboutBody):
    """Save the creator's note on what the video is about: the SEO is planned with it, and checked against it."""
    _project_or_404(project_id)
    store.update_project(project_id, {"about": reel_seo.clean_about(body.about) or None})
    return _seo_out(store.seo_get(project_id), _project_or_404(project_id))


@router.post("/projects/{project_id}/seo/about/draft")
def seo_about_draft(project_id: int):
    """Write the note for "What is this video about?" from what is said: the best draft and the others. Not saved:
    the page puts it in the box, where it is saved like a typed note."""
    p = _project_or_404(project_id)
    try:
        return reel_seo.draft_about(p)
    except reel_seo.NoTranscript as e:
        raise HTTPException(400, str(e)) from e
    except analyzer.EngineUnavailable as e:
        raise HTTPException(503, str(e)) from e
    except analyzer.AnalysisError as e:
        raise HTTPException(502, f"The AI could not write it: {e}") from e


class SeoBody(BaseModel):
    part: str = Field("all", pattern="^(all|title|description|tags)$")
    instruction: str = Field("", max_length=300)
    language: str = Field("auto", max_length=8)
    research: bool = True  # look up YouTube and Google search suggestions (only short search phrases are sent)


@router.post("/projects/{project_id}/seo")
def seo_write(project_id: int, body: SeoBody):
    """Write the reel's SEO ("all": plan, research, then title, description and tags), or one part again."""
    p = _project_or_404(project_id)
    try:
        saved = reel_seo.run(p, body.part, body.instruction, body.language, body.research)
    except reel_seo.NoTranscript as e:
        raise HTTPException(400, str(e)) from e
    except analyzer.EngineUnavailable as e:
        raise HTTPException(503, str(e)) from e
    except analyzer.AnalysisError as e:
        raise HTTPException(502, f"The AI could not write it: {e}") from e
    return _seo_out(saved, p)


class SeoBulkBody(BaseModel):
    project_ids: list[int] = Field(..., min_length=1, max_length=1000)
    overwrite: bool = False  # also replace SEO already written (hand edits included)
    outdated: bool = False  # also replace SEO written with older rules, unless it was edited by hand
    language: str = Field("auto", max_length=8)
    research: bool = True


@router.post("/seo/bulk")
def seo_bulk(body: SeoBulkBody):
    """Write the YouTube SEO of many reels in the background, one after another (reels still being transcribed
    wait for it). Reels without speech are left out; so are reels that have SEO, unless overwrite, or outdated
    and the SEO was written with older rules (store.SEO_RULES) and never edited by hand."""
    queued = had = no_text = 0
    params = {"language": body.language, "research": body.research, "overwrite": body.overwrite}
    for pid in dict.fromkeys(body.project_ids):
        p = store.get_project(pid)
        if not p:
            continue
        has_text = bool((p.get("transcript") or {}).get("segments"))
        if not has_text and p["stage"] not in BUSY_STAGES:
            no_text += 1
            continue
        current = store.seo_get(pid)
        again = body.outdated and reel_seo.outdated(current) and not (current or {}).get("edited")
        if current and current.get("title") and not body.overwrite and not again:
            had += 1
            continue
        store.add_job(pid, "seo", {**params, "overwrite": True} if again else params)
        queued += 1
    worker.wake()
    return {"queued": queued, "had_seo": had, "no_text": no_text}


@router.post("/seo/stop")
def seo_stop():
    """Stop writing SEO in the background: the waiting reels are left; the one being written finishes."""
    return {"canceled": store.cancel_queued_kind("seo")}


class SeoEdit(BaseModel):
    title: str = Field("", max_length=300)
    description: str = Field("", max_length=6000)
    tags: list[str] = Field(default_factory=list, max_length=60)
    hashtags: list[str] = Field(default_factory=list, max_length=20)


@router.put("/projects/{project_id}/seo")
def seo_edit(project_id: int, body: SeoEdit):
    """Save changes made by hand."""
    p = _project_or_404(project_id)
    current = store.seo_get(project_id) or {}
    seo = {**current, "title": reel_seo.clean_title(body.title),
           "description": reel_seo.clean_description(body.description),
           "tags": reel_seo.clean_tags(body.tags), "hashtags": reel_seo.clean_hashtags(body.hashtags), "edited": True}
    seo.setdefault("titles", [seo["title"]] if seo["title"] else [])
    earlier, old = current.get("descriptions") or [], current.get("description")
    if seo["description"] in earlier and old and old != seo["description"]:  # an earlier one picked: swap them
        seo["descriptions"] = [old, *[d for d in earlier if d not in (old, seo["description"])]][:5]
    return _seo_out(store.seo_save(project_id, seo), p)


# ---------- thumbnail (built in the SEO panel's editor, sent with the YouTube upload) ----------

API = "/api/reel-generator"
THUMB_MAX = 2 * 1024 * 1024  # YouTube's API has long allowed 2 MB; the page makes JPEGs well under it
THUMB_SOURCE_MAX = 25 * 1024 * 1024
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
LAYER_IMAGE_MAX = 20 * 1024 * 1024
SOUND_MAX = 200 * 1024 * 1024


def image_kind(data: bytes) -> str | None:
    """The file ending of a PNG, JPEG or WebP picture, from its first bytes (not its name), or None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def layer_image_path(project_id: int, src: str) -> Path | None:
    """The file of an image layer (in the reel's folder, overlays/), or None for a name that isn't one."""
    if not effects.IMAGE_NAME.match(src or ""):
        return None
    return store.project_dir(project_id) / "overlays" / src


@router.post("/projects/{project_id}/images")
async def layer_image_add(project_id: int, image: UploadFile = File(...)):  # noqa: B008
    """Keep a picture for an image layer (Text & shapes → Add image): PNG (transparency kept), JPEG or WebP, up to
    20 MB. -> {src, width, height, name}; the layer itself is saved with the reel's settings."""
    _project_or_404(project_id)
    data = await image.read(LAYER_IMAGE_MAX + 1)
    ext = image_kind(data)
    if len(data) > LAYER_IMAGE_MAX:
        raise HTTPException(400, "Use a picture under 20 MB.")
    if not ext:
        raise HTTPException(400, "Use a PNG, JPEG or WebP picture.")
    folder = store.project_dir(project_id) / "overlays"
    folder.mkdir(parents=True, exist_ok=True)
    src = os.urandom(8).hex() + ext
    path = folder / src
    path.write_bytes(data)
    w, h = _picture(path)
    if not w or not h:
        path.unlink(missing_ok=True)
        raise HTTPException(400, "That picture could not be read.")
    return {"src": src, "width": w, "height": h, "name": Path(image.filename or "").stem[:80]}


@router.get("/projects/{project_id}/images/{src}")
def layer_image(project_id: int, src: str):
    path = layer_image_path(project_id, src)
    if not path or not path.is_file():
        raise HTTPException(404, "That picture isn't there any more.")
    return FileResponse(path, headers={"Cache-Control": "max-age=86400"})


@router.post("/projects/{project_id}/sounds")
def sound_add(project_id: int, sound: UploadFile = File(...)):  # noqa: B008
    """Keep a file for the reel's background audio (Audio lane): any audio file, or a video for its sound, up to
    200 MB. -> {src, length, name}; where it plays is saved with the reel's settings."""
    _project_or_404(project_id)
    name = Path(sound.filename or "")
    if name.suffix.lower() not in MEDIA_EXTENSIONS:
        raise HTTPException(400, "Use an audio file (MP3, M4A, WAV, AAC, FLAC, OGG, Opus) or a video with sound.")
    if sound.size is not None and sound.size > SOUND_MAX:
        raise HTTPException(400, "Use a file under 200 MB.")
    folder = reel_audio.folder(project_id)
    folder.mkdir(parents=True, exist_ok=True)
    raw = folder / f"{os.urandom(8).hex()}.upload"
    try:
        with raw.open("wb") as f:
            shutil.copyfileobj(sound.file, f)
        src, length = reel_audio.convert(raw, folder)
    except reel_audio.AudioError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        raw.unlink(missing_ok=True)
    return {"src": src, "length": length, "name": name.stem[:80]}


def _sound_or_404(project_id: int, src: str) -> Path:
    path = reel_audio.path_of(project_id, src)
    if not path or not path.is_file():
        raise HTTPException(404, "That audio isn't there any more.")
    return path


@router.get("/projects/{project_id}/sounds/{src}")
def sound_file(project_id: int, src: str):
    return FileResponse(_sound_or_404(project_id, src), media_type="audio/mp4", headers={"Cache-Control": "max-age=86400"})


@router.get("/projects/{project_id}/sounds/{src}/peaks")
def sound_peaks(project_id: int, src: str):
    path = _sound_or_404(project_id, src)
    return _peaks(path, path.with_suffix(".peaks.json"))


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) of a JPEG from its frame header, or None when it isn't one."""
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return None


def _thumb_out(p: dict) -> dict:
    t = store.thumbnail_get(p["id"])
    clips = [{"video_id": c["video_id"], "start": c["start"], "end": c["end"], "in_point": c.get("in_point") or 0}
             for c in p.get("timeline") or [] if c.get("video_id") is not None]  # 0: the reel's own video
    seo = store.seo_get(p["id"]) or {}
    if t:
        v = int(t["updated_at"])
        t = {"url": f"{API}/projects/{p['id']}/thumbnail.jpg?v={v}", "width": t["width"], "height": t["height"],
             "size_bytes": t["size_bytes"], "spec": t["spec"], "updated_at": t["updated_at"],
             "source_url": f"{API}/projects/{p['id']}/thumbnail/source?v={v}" if t.get("source_path") else None,
             "covers": _covers_out(p["id"], v, t)}
    aspect = effects.clean_settings(p.get("settings")).get("aspect", "9:16")
    last = p.get("last_export_path")
    return {"thumbnail": t, "clips": clips, "duration": p.get("duration") or 0, "aspect": aspect,
            "has_export": bool(last and Path(last).is_file()),
            "title": seo.get("title") or p["name"], "language": p.get("language") or ""}


def _covers_out(project_id: int, v: int, thumb: dict) -> list[dict]:
    """The Facebook and Instagram covers saved with the thumbnail (covers.py), with their size. A thumbnail saved before
    there were covers gets them made here, the first time it is looked at."""
    folder = store.project_dir(project_id)
    path = Path(thumb.get("file_path") or folder / "thumbnail.jpg")
    if path.is_file() and not all((folder / covers.file_name(n)).is_file() for n in covers.PLATFORMS):
        _save_covers(project_id, path, (thumb["width"], thumb["height"]), {})
    out = []
    for name in covers.PLATFORMS:
        f = folder / covers.file_name(name)
        size = jpeg_size(f.read_bytes()) if f.is_file() else None
        if size:
            url = f"{API}/projects/{project_id}/cover/{name}.jpg?v={v}"
            out.append({"platform": name, "name": covers.NAMES[name], "url": url, "download_url": url + "&download=1",
                        "width": size[0], "height": size[1]})
    return out


def _save_covers(project_id: int, thumb: Path, size: tuple[int, int], drawn: dict[str, bytes]) -> None:
    """Keep the covers the editor drew; make the others from the thumbnail. A cover that fails is left out."""
    folder = store.project_dir(project_id)
    for name in covers.PLATFORMS:
        dest = folder / covers.file_name(name)
        data = drawn.get(name)
        try:
            if data:
                tmp = dest.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(dest)
            else:
                covers.build(thumb, dest, name, *size)
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            dest.unlink(missing_ok=True)
            log.warning("reel %s: no %s cover: %s", project_id, name, e)


@router.get("/projects/{project_id}/cover/{platform}.jpg")
def cover_file(project_id: int, platform: str, download: bool = False):
    """The Facebook or Instagram cover (to set by hand when posting there); download=1 saves it with the reel's name."""
    p = _project_or_404(project_id)
    if platform not in covers.PLATFORMS:
        raise HTTPException(404, "Covers are for facebook or instagram.")
    f = store.project_dir(project_id) / covers.file_name(platform)
    if not f.is_file():
        raise HTTPException(404, "This reel has no such cover: save its thumbnail again.")
    if not download:
        return FileResponse(f, media_type="image/jpeg")
    seo = store.seo_get(project_id) or {}
    base = re.sub(r'[\\/:*?"<>|]+', " ", seo.get("title") or p["name"] or "reel").strip()[:80] or "reel"
    return FileResponse(f, media_type="image/jpeg", filename=f"{base} - {covers.NAMES[platform]} cover.jpg")


@router.get("/projects/{project_id}/thumbnail")
def thumbnail_info(project_id: int):
    return _thumb_out(_project_or_404(project_id))


@router.get("/projects/{project_id}/thumbnail.jpg")
def thumbnail_file(project_id: int):
    t = store.thumbnail_get(project_id)
    if not t or not Path(t["file_path"]).is_file():
        raise HTTPException(404, "This reel has no thumbnail.")
    return FileResponse(t["file_path"], media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


@router.get("/projects/{project_id}/thumbnail/source")
def thumbnail_source(project_id: int):
    t = store.thumbnail_get(project_id)
    if not t or not t.get("source_path") or not Path(t["source_path"]).is_file():
        raise HTTPException(404, "No own image was used.")
    return FileResponse(t["source_path"], headers={"Cache-Control": "no-cache"})


@router.post("/projects/{project_id}/thumbnail")
async def thumbnail_save(project_id: int, image: UploadFile = File(...), spec: str = Form(""),  # noqa: B008
                         source: UploadFile | None = File(None), keep_source: bool = Form(False),  # noqa: B008
                         image_facebook: UploadFile | None = File(None),  # noqa: B008
                         image_instagram: UploadFile | None = File(None)):  # noqa: B008
    """Save the thumbnail the editor drew (a JPEG), how it was built, and the own image it was built on (if any);
    with it the Facebook and Instagram covers, as drawn by the editor or made from the thumbnail (covers.py)."""
    p = _project_or_404(project_id)
    data = await image.read(THUMB_MAX + 1)
    if len(data) > THUMB_MAX:
        raise HTTPException(400, "The thumbnail is over 2 MB: make it simpler or smaller.")
    size = jpeg_size(data)
    if not size or min(size) < 320:
        raise HTTPException(400, "That isn't a JPEG picture of at least 640 × 360.")
    try:
        spec_obj = json.loads(spec) if spec else None
    except ValueError:
        spec_obj = None
    folder = store.project_dir(project_id)
    folder.mkdir(parents=True, exist_ok=True)
    old = store.thumbnail_get(project_id) or {}
    source_path = old.get("source_path") if keep_source else None
    if source is not None and source.filename:
        ext = IMAGE_TYPES.get(source.content_type or "")
        raw = await source.read(THUMB_SOURCE_MAX + 1)
        if not ext or len(raw) > THUMB_SOURCE_MAX:
            raise HTTPException(400, "Use a JPEG, PNG or WebP picture under 25 MB.")
        for f in folder.glob("thumbnail-source.*"):
            f.unlink(missing_ok=True)
        dest = folder / f"thumbnail-source{ext}"
        dest.write_bytes(raw)
        source_path = str(dest)
    elif not keep_source:
        for f in folder.glob("thumbnail-source.*"):
            f.unlink(missing_ok=True)
    path = folder / "thumbnail.jpg"
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    drawn = {}
    for name, up in (("facebook", image_facebook), ("instagram", image_instagram)):
        if up is not None and up.filename:
            cover = await up.read(THUMB_MAX + 1)
            if len(cover) <= THUMB_MAX and (jpeg_size(cover) or (0, 0))[0] >= 320:
                drawn[name] = cover
    _save_covers(project_id, path, size, drawn)
    store.thumbnail_save(project_id, str(path), size[0], size[1], len(data), spec_obj, source_path)
    return _thumb_out(p)


@router.delete("/projects/{project_id}/thumbnail")
def thumbnail_remove(project_id: int):
    p = _project_or_404(project_id)
    folder = store.project_dir(project_id)
    for f in [*folder.glob("thumbnail.jpg"), *folder.glob("thumbnail-source.*"),
              *(folder / covers.file_name(n) for n in covers.PLATFORMS)]:
        f.unlink(missing_ok=True)
    store.thumbnail_delete(project_id)
    return _thumb_out(p)


@router.get("/fonts")
def fonts_list():
    """The font families on this Mac, for the thumbnail editor: yours and the styled ones first."""
    return {"fonts": fonts.catalog()}


@router.post("/projects/{project_id}/thumbnail/text")
def thumbnail_text(project_id: int):
    """A few short texts for the thumbnail, written from what is said (the local AI, a few seconds)."""
    p = _project_or_404(project_id)
    try:
        return {"texts": reel_seo.thumbnail_texts(p)}
    except reel_seo.NoTranscript as e:
        raise HTTPException(400, str(e)) from e
    except analyzer.EngineUnavailable as e:
        raise HTTPException(503, str(e)) from e
    except analyzer.AnalysisError as e:
        raise HTTPException(502, f"The AI could not write it: {e}") from e


@router.get("/projects/{project_id}/thumbnail/frame")
def thumbnail_frame(project_id: int, t: float = 0.0, source: str = "footage"):
    """One full-size frame of the reel at t seconds, to build the thumbnail on: from the footage playing then
    (source=footage, no captions), or from the last export (source=export, as viewers see it)."""
    p = _project_or_404(project_id)
    t = max(0.0, float(t))
    path, seek = None, t
    if source == "export":
        last = p.get("last_export_path")
        if last and Path(last).is_file():
            path = Path(last)
    else:
        clips = [c for c in p.get("timeline") or [] if c.get("video_id") is not None]
        clip = next((c for c in clips if c["start"] <= t < c["end"]), None) or (clips[-1] if clips else None)
        if clip and clip["video_id"] == timeline.ORIGINAL:  # the reel's own video
            file = p.get("audio_path") or ""
        else:
            video = db.get_video(clip["video_id"]) if clip else None
            file = video["file_path"] if video else ""
        if file and Path(file).is_file():
            path = Path(file)
            seek = float(clip.get("in_point") or 0) + max(0.0, min(t, clip["end"] - 0.05) - clip["start"])
    if path is None:
        raise HTTPException(404, "No footage to take a frame from (is the drive connected, or the reel exported?).")
    res = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{seek:.3f}", "-i", str(path), "-frames:v", "1",
         "-vf", "scale='min(2160,iw)':-2", "-q:v", "2", "-f", "image2", "-c:v", "mjpeg", "pipe:1"],
        capture_output=True, timeout=60, check=False)
    if res.returncode != 0 or not res.stdout:
        raise HTTPException(500, "Couldn't take a frame from the video.")
    return Response(res.stdout, media_type="image/jpeg", headers={"Cache-Control": "max-age=600"})
