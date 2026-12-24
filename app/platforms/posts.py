"""Posts on a Facebook Page that aren't videos: words, with photos or with a link ("Write a post" on Platforms).

A post waits in the same queue as the reels (store.uploads, post_as "post"; what it holds is in post_json), and worker.py
hands it to send(): its photos go to the Page unpublished, then one call makes the post out of them, now or at a time
that Facebook keeps itself. The words and the photos picked are kept on this Mac (DIR) until then.

That last call is never repeated by itself. When its answer is lost (the internet dropped, the app quit), Facebook may
have made the post, so the upload fails saying so, and only Try again sends it once more.
"""

import json
import logging
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import config
from . import facebook, routes, store

log = logging.getLogger("platforms.posts")
router = APIRouter(prefix="/facebook", tags=["platforms"])  # inside routes.router: /api/platforms/facebook

DIR = config.DATA_DIR / "platform-posts"
PHOTO_ID = re.compile(r"^[0-9a-f]{32}\.(jpg|png)$")
MOST_PHOTOS = 10
TEXT_MAX = 63_206                # Facebook's own limit for a post's words
PICK_MAX = 60 * 1024 * 1024      # a photo as picked
SEND_MAX = 9 * 1024 * 1024       # Meta takes 10 MB: a bigger one is made into a smaller JPEG
SIDE_MAX = 2048                  # its longest side then, in pixels
KEEP_UNPOSTED = 20 * 3600        # Meta forgets photos that weren't posted after about a day: send them again before that
KEEP_UNUSED = 2 * 86400          # photos picked for a post that was never sent
SOONEST = 10 * 60                # Meta: a scheduled post is at least 10 minutes ahead
UNSURE = ("Facebook didn't answer, so this may or may not be on the Page. Look at the Page first; if it isn't there, "
          "press Try again.")


# ---------- the photos ----------

def _kind(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"hevc", b"mif1", b"msf1"):
        return "heic"
    return None


def _sips(*args: str) -> str:
    """macOS's own picture tool: it reads iPhone photos (HEIC) too."""
    try:
        r = subprocess.run(["sips", *args], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout if r.returncode == 0 else ""


def _size(path: Path) -> tuple[int, int] | None:
    out = _sips("-g", "pixelWidth", "-g", "pixelHeight", str(path))
    w, h = re.search(r"pixelWidth: (\d+)", out), re.search(r"pixelHeight: (\d+)", out)
    return (int(w[1]), int(h[1])) if w and h else None


def keep_photo(data: bytes) -> dict | None:
    """Keep a picked photo as Facebook takes it (a JPEG or PNG under 10 MB). None when it isn't a picture."""
    kind = _kind(data)
    if not kind:
        return None
    DIR.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / f"photo.{kind}"
        raw.write_bytes(data)
        size = _size(raw)
        if not size:
            return None
        if kind in ("jpg", "png") and len(data) <= SEND_MAX:
            path = DIR / f"{name}.{kind}"
            path.write_bytes(data)
        else:
            path = DIR / f"{name}.jpg"
            smaller = ["-Z", str(SIDE_MAX)] if max(size) > SIDE_MAX else []
            _sips("-s", "format", "jpeg", "-s", "formatOptions", "88", *smaller, str(raw), "--out", str(path))
            size = _size(path) if path.is_file() else None
            if not size or path.stat().st_size > SEND_MAX:
                path.unlink(missing_ok=True)
                return None
    return {"id": path.name, "size": path.stat().st_size, "width": size[0], "height": size[1]}


def photo_path(photo_id: str) -> Path | None:
    p = DIR / photo_id if PHOTO_ID.match(photo_id or "") else None
    return p if p and p.is_file() else None


def _clean() -> None:
    """Remove photos picked for a post that was never sent (this folder only holds the app's own copies)."""
    if not DIR.is_dir():
        return
    used = {i for u in store.page_posts(limit=100_000, hidden=True) for i in u["post"].get("photos") or []}
    for p in DIR.iterdir():
        if PHOTO_ID.match(p.name) and p.name not in used and time.time() - p.stat().st_mtime > KEEP_UNUSED:
            p.unlink(missing_ok=True)


# ---------- sending ----------

def _unsure(e: facebook.FacebookError) -> bool:
    """Facebook may have made the post although no good answer came back."""
    if isinstance(e.__cause__, (httpx.ConnectError, httpx.ConnectTimeout)):
        return False  # it never got there
    return not isinstance(e, facebook.NeedsSignIn) and (not e.status or e.status >= 500)


def send(up: dict, account: dict, progress, cancel) -> str:
    """Send a queued post to its Page and publish or schedule it. Returns the post's id. What is done so far is kept in
    session_url: {"photos": [Facebook's ids], "at": when, "asked": true once the post itself was asked for}."""
    post, at = up["post"], up.get("publish_at")
    try:
        state = json.loads(up.get("session_url") or "{}")
    except ValueError:
        state = {}
    if state.get("asked"):  # the app quit while waiting for the answer
        store.update_upload(up["id"], session_url=None)
        raise facebook.FacebookError(UNSURE)
    if at and at < time.time() + SOONEST:
        raise facebook.FacebookError("Its time is over, or less than 10 minutes away, so Facebook can't schedule it any "
                                     "more. Write the post again with a new time.")
    app, token, page = facebook._app(), facebook.page_token(account), account["account_id"]
    ids = state.get("photos") or []
    if time.time() - (state.get("at") or 0) > KEEP_UNPOSTED:
        ids = []
    started, sent = (state.get("at") if ids else None) or time.time(), 0
    for n, photo in enumerate(post.get("photos") or []):
        if cancel.is_set():
            raise facebook.Canceled()
        path = photo_path(photo)
        if not path:
            raise facebook.FacebookError("A photo of this post isn't there any more. Write the post again.")
        if n >= len(ids):
            mime = "image/png" if path.suffix == ".png" else "image/jpeg"
            d = facebook._call("POST", f"{page}/photos", token, app, account=account,
                               data={"published": "false", **({"temporary": "true"} if at else {})},
                               files={"source": (path.name, path.read_bytes(), mime)})
            if not d.get("id"):
                raise facebook.FacebookError("Facebook didn't take a photo (no id came back). Try again.")
            ids.append(str(d["id"]))
            store.update_upload(up["id"], session_url=json.dumps({"photos": ids, "at": started}))
        sent += path.stat().st_size
        progress(sent)
    form = {f"attached_media[{n}]": json.dumps({"media_fbid": i}) for n, i in enumerate(ids)}
    if up["description"]:
        form["message"] = up["description"]
    if post.get("link"):
        form["link"] = post["link"]
    if at:
        form.update(published="false", scheduled_publish_time=str(int(at)))
        if ids:
            form["unpublished_content_type"] = "SCHEDULED"
    if cancel.is_set():
        raise facebook.Canceled()
    store.update_upload(up["id"], session_url=json.dumps({"asked": True}))
    try:
        d = facebook._call("POST", f"{page}/feed", token, app, account=account, data=form)
    except facebook.FacebookError as e:
        store.update_upload(up["id"], session_url=None)  # Try again starts over
        if _unsure(e):
            raise facebook.FacebookError(UNSURE, e.status, e.code) from e
        raise
    if not d.get("id"):
        store.update_upload(up["id"], session_url=None)
        raise facebook.FacebookError(UNSURE)
    return str(d["id"])


# ---------- the page's calls ----------

@router.post("/posts/photos")
def add_photos(files: list[UploadFile] = File(...)):  # noqa: B008
    """Photos for a post being written. -> {photos: [{id, name, size, width, height}], skipped: [{name, reason}]}"""
    _clean()
    out, skipped = [], []
    for f in files[:MOST_PHOTOS]:
        data = f.file.read(PICK_MAX + 1)
        kept = keep_photo(data) if len(data) <= PICK_MAX else None
        if kept:
            out.append({**kept, "name": f.filename or "Photo"})
        else:
            skipped.append({"name": f.filename or "Photo", "reason": "bigger than 60 MB" if len(data) > PICK_MAX
                            else "not a JPEG, PNG, WebP or HEIC photo"})
    skipped += [{"name": f.filename or "Photo", "reason": f"a post takes up to {MOST_PHOTOS} photos"} for f in files[MOST_PHOTOS:]]
    return {"photos": out, "skipped": skipped}


@router.get("/posts/photos/{photo_id}")
def photo(photo_id: str):
    p = photo_path(photo_id)
    if not p:
        raise HTTPException(404, "That photo isn't there.")
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


class PostBody(BaseModel):
    text: str = Field(default="", max_length=TEXT_MAX)
    photos: list[str] = Field(default_factory=list, max_length=MOST_PHOTOS)  # ids from add_photos
    link: str = Field(default="", max_length=2000)                           # not with photos: Facebook shows one or the other
    when: Literal["now", "scheduled"] = "now"
    publish_at: str | None = None    # with "scheduled": ISO time with offset, 15 minutes to 29 days ahead


@router.post("/accounts/{account_pk}/posts")
def add_post(account_pk: int, body: PostBody):
    """Queue a post for a Page: words, with photos or a link, published now or at publish_at (Facebook keeps the time)."""
    a = routes._fb_account(account_pk)
    if a["status"] != "connected":
        raise HTTPException(409, a.get("status_note") or "Sign in to this Page again first.")
    text, link = body.text.strip(), body.link.strip()
    if not (text or link or body.photos):
        raise HTTPException(400, "Write something, or add a photo or a link.")
    if link and body.photos:
        raise HTTPException(400, "Facebook shows either photos or a link's preview. Put the link in the text instead.")
    if link:
        try:
            u = urlsplit(link)
            good = u.scheme in ("http", "https") and "." in (u.hostname or "") and not re.search(r"\s", link)
        except ValueError:
            good = False
        if not good:
            raise HTTPException(400, "That isn't a web address. It starts with https://")
    paths = [photo_path(i) for i in body.photos]
    if not all(paths):
        raise HTTPException(400, "A photo isn't there any more. Add it again.")
    at = routes._publish_time(body.publish_at, facebook.SCHEDULE_MAX, "29 days") if body.when == "scheduled" else None
    if body.when == "scheduled" and not at:
        raise HTTPException(400, "Pick the time it goes up.")
    title = (text.splitlines()[0][:100] if text else link[:100]) or ("Photo" if len(paths) == 1 else f"{len(paths)} photos")
    up_id = store.add_upload(a["id"], {
        "file_path": "", "file_name": "", "file_size": sum(p.stat().st_size for p in paths), "title": title,
        "description": text, "privacy": "private" if at else "public", "publish_at": at, "post_as": "post",
        "post": {"photos": body.photos, "link": link or None}})
    routes.worker.wake()
    return routes._with_progress(store.get_upload(up_id))


@router.get("/accounts/{account_pk}/posts")
def list_posts(account_pk: int, limit: int = 50):
    """The posts sent to this Page from here, newest first (Facebook isn't asked)."""
    a = routes._fb_account(account_pk)
    return {"items": [routes._with_progress(u) for u in store.page_posts(a["id"], max(1, min(limit, 200)))]}


@router.delete("/posts/{upload_id}/scheduled")
def cancel_scheduled(upload_id: int):
    """Delete a post that waits on Facebook for its time. One that is already public is never deleted from here."""
    up = store.get_upload(upload_id)
    if not up or up.get("post_as") != "post" or up["status"] != "done" or not up.get("publish_at") or not up.get("video_id"):
        raise HTTPException(409, "Only a scheduled post can be canceled here.")
    a = routes._fb_account(up["account_id"])
    try:
        token, app = facebook.page_token(a), facebook._app()
        d = facebook._call("GET", up["video_id"], token, app, {"fields": "is_published"}, a)
        if d.get("is_published") is not False:
            raise HTTPException(409, "This post is already on the Page. To remove it, delete it on Facebook.")
        d = facebook._call("DELETE", up["video_id"], token, app, account=a)
    except facebook.NeedsSignIn as e:
        raise HTTPException(401, e.message) from e
    except facebook.FacebookError as e:
        raise HTTPException(502, f"{e.message} If you already deleted it on Facebook, take it off this list with ×.") from e
    if d.get("success") is False:
        raise HTTPException(502, "Facebook didn't delete the post. Delete it in Meta Business Suite.")
    store.update_upload(upload_id, status="canceled", video_id=None, finished_at=None)
    log.info("upload %s: the scheduled post was deleted on Facebook", upload_id)
    return {"ok": True}
