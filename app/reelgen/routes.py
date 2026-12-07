"""HTTP API for the Reel Generator, under /api/reel-generator."""

import array
import json
import re
import shutil
import subprocess
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .. import analyzer, config, transcribe
from . import effects, matcher, store, subtitles, timeline
from . import transcript as tx
from .worker import ReelWorker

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


def default_settings() -> dict:
    return effects.clean_settings(store.get_setting("default_settings"))


# ---------- status and catalog ----------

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
        **({} if store.MIGRATION_ERROR else {
            "export_folder": store.get_setting("export_folder") or str(config.REEL_EXPORT_DIR),
            **store.queue_counts(),
        }),
    }


@router.get("/catalog")
def catalog():
    return {**effects.catalog(), "categories": analyzer.CATEGORIES, "default_settings": default_settings()}


class SettingsBody(BaseModel):
    settings: dict


@router.put("/defaults")
def save_defaults(body: SettingsBody):
    clean = {**effects.clean_settings(body.settings), "overlays": []}  # text and shapes belong to one reel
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
    p["suggestions"] = {str(k): v for k, v in sugg.items()}
    p.pop("audio_path", None)
    return p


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
        fields["settings"] = effects.clean_settings(body.settings)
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
    _project_or_404(project_id)
    for job in store.active_jobs():
        if job["project_id"] == project_id:
            worker.cancel(job["id"])
    store.delete_project(project_id)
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
    store.add_job(project_id, "transcribe")
    store.set_stage(project_id, "waiting")
    worker.wake()
    return {"queued": True}


class SuggestBody(BaseModel):
    segment: int | None = None
    replace_manual: bool = False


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
    cache = store.project_dir(project_id) / "peaks.json"
    if cache.exists():
        return Response(cache.read_text(), media_type="application/json")
    rate = 8000
    res = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", row["audio_path"], "-vn", "-ac", "1",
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
    name = " ".join((body.name or p["name"]).split()) or p["name"]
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
