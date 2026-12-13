"""HTTP API for Platforms, under /api/platforms. Secrets never appear in a response."""

import logging
import os
import subprocess
from html import escape
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from .. import config, media
from ..folders import places
from ..reelgen import store as reel_store
from . import store, youtube
from .worker import UploadWorker

log = logging.getLogger("platforms.routes")

router = APIRouter(prefix="/api/platforms", tags=["platforms"])
worker = UploadWorker()

COMING = [
    {"id": "facebook", "name": "Facebook", "soon": True},
    {"id": "tiktok", "name": "TikTok", "soon": True},
    {"id": "instagram", "name": "Instagram", "soon": True},
]
MAX_FILE = 256 * 1024**3  # YouTube's limit
# pages the Platforms page may open in the system browser (the desktop app's window can't open web links itself)
OPEN_HOSTS = {"console.cloud.google.com", "support.google.com", "www.youtube.com", "studio.youtube.com",
              "myaccount.google.com", "developers.google.com"}


def _fail(e: youtube.YouTubeError) -> NoReturn:
    code = 401 if isinstance(e, youtube.NeedsSignIn) else 429 if e.reason in ("quotaExceeded", "rateLimitExceeded") \
        else 400 if e.status in (0, 400, 403) else 502
    raise HTTPException(code, e.message) from e


def _account(account_pk: int) -> dict:
    a = store.get_account(account_pk)
    if not a or a["platform"] != youtube.PLATFORM:
        raise HTTPException(404, "That account isn't connected here.")
    return a


def _public(a: dict) -> dict:
    return {**a, "matches": youtube.matches(a, youtube.expected()),
            "url": f"https://www.youtube.com/{a['handle'] or 'channel/' + a['account_id']}"}


def _with_progress(up: dict) -> dict:
    cur = worker.current
    if cur and cur["id"] == up["id"]:
        up["bytes_sent"] = max(up["bytes_sent"], cur.get("bytes_sent", 0))
    up["url"] = f"https://www.youtube.com/watch?v={up['video_id']}" if up.get("video_id") else None
    up["studio_url"] = f"https://studio.youtube.com/video/{up['video_id']}/edit" if up.get("video_id") else None
    up.pop("session_url", None)
    return up


# ---------- overview ----------

@router.get("")
def overview():
    # every connected channel; the main one (the address set on the page) first, then the newest
    accounts = [_public(a) for a in store.accounts(youtube.PLATFORM) if a["status"] != "disconnected"]
    accounts.sort(key=lambda a: not a["matches"])
    return {
        "platforms": [
            {"id": "youtube", "name": "YouTube", "client": youtube.client_info(), "expected": youtube.expected(),
             "accounts": accounts},
            *COMING,
        ],
        "uploading": worker.current["id"] if worker.current else None,
    }


# ---------- set up ----------

class ClientBody(BaseModel):
    text: str = Field(max_length=20_000)


@router.post("/youtube/client")
def save_client(body: ClientBody):
    try:
        return {"client": youtube.save_client(body.text)}
    except youtube.YouTubeError as e:
        _fail(e)
    except OSError as e:
        raise HTTPException(500, str(e)) from e


@router.delete("/youtube/client")
def delete_client():
    youtube.delete_client()
    return {"client": None}


class ExpectedBody(BaseModel):
    address: str = Field(default="", max_length=300)


@router.put("/youtube/expected")
def set_expected(body: ExpectedBody):
    if not body.address.strip():
        store.set_setting(youtube.EXPECTED_KEY, None)
        return {"expected": None}
    try:
        want = youtube.parse_channel_address(body.address)
    except youtube.YouTubeError as e:
        _fail(e)
    store.set_setting(youtube.EXPECTED_KEY, want)
    return {"expected": want}


class OpenBody(BaseModel):
    url: str = Field(max_length=2000)


@router.post("/open")
def open_link(body: OpenBody):
    """Open a Google or YouTube page in the system browser."""
    u = urlsplit(body.url)
    if u.scheme != "https" or u.hostname not in OPEN_HOSTS:
        raise HTTPException(400, "Only Google Cloud and YouTube pages open from here.")
    if os.environ.get("PLATFORMS_OPEN_BROWSER", "1") != "0":
        subprocess.run(["open", body.url], check=False, timeout=15)
    return {"ok": True}


# ---------- sign in ----------

@router.post("/youtube/connect")
def connect(request: Request):
    """Open Google's sign-in in the system browser; Google sends it back to /youtube/callback on this server."""
    port = (request.scope.get("server") or ("127.0.0.1", 8765))[1]
    redirect = f"http://127.0.0.1:{port}{youtube.CALLBACK_PATH}"
    try:
        url = youtube.start_sign_in(redirect)
    except youtube.YouTubeError as e:
        _fail(e)
    opened = False
    if os.environ.get("PLATFORMS_OPEN_BROWSER", "1") != "0":
        opened = subprocess.run(["open", url], check=False, timeout=15).returncode == 0
    return {"url": url, "opened": opened}


def _page(title: str, text: str, ok: bool) -> HTMLResponse:
    color = "#2f7d5b" if ok else "#b3261e"
    mark = "✓" if ok else "!"
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(title)}</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f5f3;color:#1a1f1c;
font:15px/1.5 -apple-system,BlinkMacSystemFont,system-ui,sans-serif}}
@media (prefers-color-scheme:dark){{body{{background:#101312;color:#e8ece9}}}}
main{{max-width:440px;padding:32px;text-align:center}}
.m{{width:56px;height:56px;margin:0 auto 14px;border-radius:50%;display:grid;place-items:center;
background:{color};color:#fff;font-size:28px;font-weight:700}}h1{{font-size:21px;margin:0 0 6px}}p{{margin:0;opacity:.75}}</style>
</head><body><main><div class="m">{mark}</div><h1>{escape(title)}</h1><p>{escape(text)}</p></main></body></html>""",
                        status_code=200 if ok else 400, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/youtube/callback", include_in_schema=False)
def callback(state: str = "", code: str = "", error: str = ""):
    if error:
        why = "You cancelled on Google's page." if error == "access_denied" else f"Google said: {error}."
        return _page("Not connected", f"{why} Go back to the app and press Connect to try again.", False)
    try:
        a = youtube.finish_sign_in(state, code)
    except youtube.YouTubeError as e:
        return _page("Not connected", e.message, False)
    except OSError as e:
        return _page("Not connected", str(e), False)
    who = a.get("handle") or a.get("title") or "your channel"
    return _page(f"Connected {who}", "You can close this tab and go back to the app. To add another channel, press "
                 "Add channel there and choose it in Google's list.", True)


# ---------- the channel ----------

@router.get("/youtube/find")
def find_channel(address: str = ""):
    """The channel the user wants to connect (the main channel by default), looked up publicly so the page can show
    what to look for in Google's account list. Needs any channel connected, because the API needs a sign-in."""
    try:
        want = youtube.parse_channel_address(address) if address.strip() else youtube.expected()
    except youtube.YouTubeError as e:
        _fail(e)
    if not want:
        return {"address": None, "channel": None, "connected": False, "can_look_up": False}
    accounts = [a for a in store.accounts(youtube.PLATFORM) if a["status"] == "connected"]
    connected = any(youtube.matches(a, want) for a in accounts)
    if connected or not accounts:
        return {"address": want, "channel": None, "connected": connected, "can_look_up": bool(accounts)}
    try:
        found = youtube.lookup_channel(accounts[0], want)
    except youtube.YouTubeError as e:
        _fail(e)
    return {"address": want, "channel": found, "connected": False, "can_look_up": True}


@router.get("/youtube/accounts/{account_pk}")
def channel(account_pk: int, refresh: bool = False):
    a = _account(account_pk)
    if refresh and a["status"] == "connected":
        try:
            a = youtube.refresh_channel(a)
        except youtube.YouTubeError as e:
            _fail(e)
    return _public(a)


@router.get("/youtube/accounts/{account_pk}/videos")
def videos(account_pk: int, limit: int = 12):
    a = _account(account_pk)
    try:
        return {"items": youtube.recent_videos(a, limit)}
    except youtube.YouTubeError as e:
        _fail(e)


@router.post("/youtube/accounts/{account_pk}/disconnect")
def disconnect(account_pk: int):
    a = _account(account_pk)
    if worker.current and worker.current["account_id"] == account_pk:
        worker.cancel(worker.current["id"])
    youtube.disconnect(a)
    return {"ok": True}


# ---------- uploads ----------

class UploadBody(BaseModel):
    file_path: str = Field(max_length=4096)
    title: str = Field(max_length=500)
    description: str = Field(default="", max_length=20_000)
    tags: list[str] = Field(default_factory=list, max_length=200)
    privacy: str = "private"
    category_id: str = Field(default="22", max_length=4)
    made_for_kids: bool | None = None
    reel_export_id: int | None = None


@router.post("/youtube/accounts/{account_pk}/uploads")
def add_upload(account_pk: int, body: UploadBody):
    a = _account(account_pk)
    if a["status"] != "connected":
        raise HTTPException(409, a.get("status_note") or "Connect the channel again first.")
    path = Path(body.file_path).expanduser()
    if not path.is_file() or path.suffix.lower() not in config.VIDEO_EXTENSIONS:
        raise HTTPException(400, "Choose a video file (.mp4, .mov, …) that is still there.")
    size = path.stat().st_size
    if not 0 < size <= MAX_FILE:
        raise HTTPException(400, "The file is empty or bigger than YouTube allows.")
    try:
        details = youtube.clean_details(body.model_dump())
    except youtube.YouTubeError as e:
        _fail(e)
    try:
        fp = media.fingerprint(path)
    except OSError:
        fp = None
    up_id = store.add_upload(a["id"], {**details, "file_path": str(path), "file_name": path.name, "file_size": size,
                                       "fingerprint": fp, "reel_export_id": body.reel_export_id})
    worker.wake()
    return _with_progress(store.get_upload(up_id))


@router.get("/uploads")
def list_uploads(account_id: int | None = None, limit: int = 50):
    return {"items": [_with_progress(u) for u in store.uploads(account_id, max(1, min(limit, 200)))],
            "uploading": worker.current["id"] if worker.current else None}


@router.post("/uploads/{upload_id}/retry")
def retry_upload(upload_id: int):
    if not store.requeue_upload(upload_id):
        raise HTTPException(409, "Only a failed or canceled upload can be tried again.")
    worker.wake()
    return _with_progress(store.get_upload(upload_id))


@router.post("/uploads/{upload_id}/cancel")
def cancel_upload(upload_id: int):
    if not worker.cancel(upload_id):
        raise HTTPException(409, "That upload already finished.")
    return {"ok": True}


@router.delete("/uploads/{upload_id}")
def delete_upload(upload_id: int):
    """Remove a finished, failed or canceled upload from the list (the video on YouTube stays)."""
    if not store.delete_upload(upload_id):
        raise HTTPException(409, "Cancel the upload first.")
    return {"ok": True}


# ---------- picking a file ----------

@router.get("/files")
def files(path: str = ""):
    """Folders and video files in a folder, for choosing what to upload."""
    if not path.strip():
        return {"path": "", "parent": None, "dirs": places(), "files": []}
    folder = Path(path.strip()).expanduser()
    if not folder.is_dir():
        raise HTTPException(404, f"Folder not found: {folder}")
    dirs, vids = [], []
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
                st = entry.stat()
                vids.append({"name": entry.name, "path": entry.path, "size": st.st_size, "modified": st.st_mtime})
        except OSError:
            continue
    parent = str(folder.parent) if folder.parent != folder else ""
    return {"path": str(folder), "parent": parent, "dirs": dirs[:1000], "files": vids[:1000]}


@router.get("/reels")
def reels(limit: int = 30):
    """Recent Reel Generator exports whose file is still there, to upload in one click."""
    if reel_store.MIGRATION_ERROR:
        return {"items": []}
    try:
        items, _ = reel_store.list_exports(None, max(1, min(limit * 2, 200)), 0)
    except Exception:  # the Reel Generator's database may not exist yet
        log.exception("could not read Reel Generator exports")
        return {"items": []}
    keep = ("id", "project_id", "project_name", "file_path", "file_name", "size_bytes", "duration", "width", "height",
            "text", "created_at")
    out = [{k: e.get(k) for k in keep} for e in items if e.get("file_exists")][:limit]
    for e in out:  # the reel's YouTube SEO (Reel Generator → SEO), to fill in the upload form
        if seo := _upload_seo(e.get("project_id")):
            e["seo"] = seo
    return {"items": out}


def _upload_seo(project_id: int | None) -> dict | None:
    """A reel's SEO as the upload form wants it: the hashtags go at the end of the description."""
    seo = reel_store.seo_get(project_id) if project_id else None
    if not (seo and seo.get("title")):
        return None
    hashtags = " ".join(f"#{h}" for h in seo.get("hashtags") or [])
    return {"title": seo["title"], "tags": seo.get("tags") or [],
            "description": "\n\n".join(x for x in (seo.get("description") or "", hashtags) if x)}


@router.get("/reel-seo")
def reel_seo(path: str):
    """The SEO of the reel a picked file belongs to, wherever the file is: the export path, the same bytes, or the
    [number] in its name. -> {match: {project_id, name, how, file_id} | None, seo | None}."""
    if reel_store.MIGRATION_ERROR:
        return {"match": None, "seo": None}
    p = Path(path).expanduser()
    try:
        fp = media.fingerprint(p) if p.is_file() else None
    except OSError:
        fp = None
    try:
        match = reel_store.reel_for_file(str(p), fp)
    except Exception:  # the Reel Generator's database may not exist yet
        log.exception("could not look up the reel of %s", p.name)
        return {"match": None, "seo": None}
    return {"match": match, "seo": _upload_seo(match and match["project_id"])}


@router.get("/preview")
def preview(path: str):
    """Play a chosen video in the page (video files only)."""
    p = Path(path).expanduser()
    if p.suffix.lower() not in config.VIDEO_EXTENSIONS or not p.is_file():
        raise HTTPException(404, "That file isn't there.")
    return FileResponse(p)
