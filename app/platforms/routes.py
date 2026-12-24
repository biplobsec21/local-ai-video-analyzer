"""HTTP API for Platforms, under /api/platforms. Secrets never appear in a response."""

import logging
import os
import shutil
import subprocess
import time
from html import escape
from pathlib import Path
from typing import NoReturn
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from .. import config, media
from ..folders import places
from ..reelgen import covers
from ..reelgen import store as reel_store
from . import details, facebook, instagram, match, schedule, store, timesheet, youtube
from . import sync as yt_sync
from .worker import UploadWorker

log = logging.getLogger("platforms.routes")

router = APIRouter(prefix="/api/platforms", tags=["platforms"])
worker = UploadWorker()
syncer = yt_sync.SyncRunner()

COMING = [
    {"id": "tiktok", "name": "TikTok", "soon": True},
]
MAX_FILE = 256 * 1024**3  # YouTube's limit
# pages the Platforms page may open in the system browser (the desktop app's window can't open web links itself)
OPEN_HOSTS = {"console.cloud.google.com", "support.google.com", "www.youtube.com", "studio.youtube.com",
              "myaccount.google.com", "developers.google.com",
              "developers.facebook.com", "www.facebook.com", "business.facebook.com"}
# and the pages the upload planner's trend notes cite
OPEN_HOSTS |= {urlsplit(s["url"]).hostname for s in schedule.TRENDS["sources"] + schedule.TRENDS["west"]["sources"]}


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
    return {**a, "matches": youtube.matches(a, youtube.expected()), "synced_at": store.synced_at(a["id"]),
            "url": f"https://www.youtube.com/{a['handle'] or 'channel/' + a['account_id']}"}


def _with_progress(up: dict) -> dict:
    cur = worker.current
    if cur and cur["id"] == up["id"]:
        up["bytes_sent"] = max(up["bytes_sent"], cur.get("bytes_sent", 0))
    up["url"], up["studio_url"] = _links(up)
    up.pop("session_url", None)
    return up


def _links(up: dict) -> tuple[str | None, str | None]:
    """Where an upload is on its platform: (watch, manage)."""
    vid = up.get("video_id")
    if not vid:
        return None, None
    a = store.get_account(up["account_id"]) or {}
    if a.get("platform") == instagram.PLATFORM:
        return instagram.links(a, vid)
    if a.get("platform") == facebook.PLATFORM:
        page = a["account_id"]
        if up.get("post_as") == "story":  # a story is on the Page for a day
            return a.get("uploads_list") or f"https://www.facebook.com/{page}", None
        if up.get("post_as") == "post":
            later = (up.get("publish_at") or 0) > time.time()
            return (f"https://www.facebook.com/{vid}", "https://business.facebook.com/latest/posts/"
                    f"{'scheduled' if later else 'published'}_posts?asset_id={page}")
        watch = f"{page}/videos/{vid}" if up.get("post_as") == "video" else f"reel/{vid}"
        return f"https://www.facebook.com/{watch}", f"https://business.facebook.com/latest/posts/published_posts?asset_id={page}"
    return f"https://www.youtube.com/watch?v={vid}", f"https://studio.youtube.com/video/{vid}/edit"


# ---------- overview ----------

@router.get("")
def overview(request: Request):
    # every connected channel; the main one (the address set on the page) first, then the newest
    accounts = [_public(a) for a in store.accounts(youtube.PLATFORM) if a["status"] != "disconnected"]
    accounts.sort(key=lambda a: not a["matches"])
    return {
        "platforms": [
            {"id": "youtube", "name": "YouTube", "client": youtube.client_info(), "expected": youtube.expected(),
             "accounts": accounts},
            # Pages are connected in Settings and shown here; posting to them comes next ("posting": False)
            {"id": "facebook", "name": "Facebook", "posting": False, "app": facebook.app_info(),
             "redirect_uri": _fb_redirect(request), "accounts": _fb_pages()},
            # Instagram accounts linked to the connected Pages: they post through the Page's sign-in
            {"id": "instagram", "name": "Instagram", "accounts": _ig_accounts()},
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


# ---------- Facebook ----------

def _fb_redirect(request: Request) -> str:
    """Where Facebook sends the browser back. localhost, not 127.0.0.1: Meta lets an app in Development mode use
    localhost addresses, and it is the address to add to the app's Valid OAuth Redirect URIs."""
    port = (request.scope.get("server") or ("127.0.0.1", 8765))[1]
    return f"http://localhost:{port}{facebook.CALLBACK_PATH}"


def _fb_public(a: dict, main: str | None = None) -> dict:
    main = facebook.main_page() if main is None else main
    ig = instagram.linked(a["id"])
    return {**a, "main": a["account_id"] == main, "synced_at": store.synced_at(a["id"]),
            "url": a.get("uploads_list") or f"https://www.facebook.com/{a['account_id']}",
            "instagram": _ig_public(ig) if ig else None}


def _ig_public(a: dict) -> dict:
    """An Instagram account as the pages show it: can_post says the Page's sign-in lets the app post to it."""
    return {k: a.get(k) for k in ("id", "account_id", "handle", "title", "thumbnail", "followers", "video_count", "status",
                                  "link_id", "signed_in_at")} | {"can_post": bool(a.get("can_edit")),
                                                                 "url": a.get("uploads_list"),
                                                                 "synced_at": store.synced_at(a["id"]),
                                                                 "views": _ig_views(a)}


def _ig_views(a: dict) -> bool | str | None:
    """Whether the last good sync read the posts' views (True), why not (Meta's words), or None (not synced yet)."""
    last = next((s for s in store.syncs(a["id"], 5) if not s["error"]), None)
    return last["result"].get("views") if last else None


def _ig_accounts() -> list[dict]:
    pages = {a["id"]: a for a in store.accounts(facebook.PLATFORM) if a["status"] != "disconnected"}
    return [{**_ig_public(a), "page": (pages.get(a["link_id"]) or {}).get("title")}
            for a in store.accounts(instagram.PLATFORM) if a["status"] != "disconnected" and a.get("link_id") in pages]


def _fb_pages() -> list[dict]:
    """The connected Pages: the main one first, then the most followed."""
    main = facebook.main_page() or ""
    pages = [_fb_public(a, main) for a in store.accounts(facebook.PLATFORM) if a["status"] != "disconnected"]
    return sorted(pages, key=lambda a: (not a["main"], -(a["followers"] or 0)))


def _fb_account(account_pk: int) -> dict:
    a = store.get_account(account_pk)
    if not a or a["platform"] != facebook.PLATFORM or a["status"] == "disconnected":
        raise HTTPException(404, "That Page isn't connected here.")
    return a


def _fb_fail(e: facebook.FacebookError) -> NoReturn:
    raise HTTPException(401 if isinstance(e, facebook.NeedsSignIn) else 400, e.message) from e


class FacebookAppBody(BaseModel):
    app_id: str = Field(max_length=40)
    app_secret: str = Field(max_length=80)
    config_id: str = Field(default="", max_length=40)


@router.post("/facebook/app")
def facebook_app(body: FacebookAppBody):
    try:
        return {"app": facebook.save_app(body.app_id, body.app_secret, body.config_id)}
    except facebook.FacebookError as e:
        _fb_fail(e)
    except OSError as e:
        raise HTTPException(500, str(e)) from e


@router.delete("/facebook/app")
def facebook_app_delete():
    facebook.delete_app()
    return {"app": None}


@router.post("/facebook/connect")
def facebook_connect(request: Request, instagram: bool = False):
    """Open Facebook's login dialog in the system browser; Facebook sends it back to /facebook/callback.
    instagram: ask for the Instagram permissions too (Settings' Instagram button)."""
    try:
        url = facebook.start_sign_in(_fb_redirect(request), instagram)
    except facebook.FacebookError as e:
        _fb_fail(e)
    opened = False
    if os.environ.get("PLATFORMS_OPEN_BROWSER", "1") != "0":
        opened = subprocess.run(["open", url], check=False, timeout=15).returncode == 0
    return {"url": url, "opened": opened}


@router.get("/facebook/callback", include_in_schema=False)
def facebook_callback(state: str = "", code: str = "", error: str = "", error_reason: str = ""):
    if error:
        why = "You cancelled on Facebook's page." if error_reason == "user_denied" or error == "access_denied" \
            else f"Facebook said: {error_reason or error}."
        return _page("Not connected", f"{why} Go back to the app and press Add Pages to try again.", False)
    try:
        pages = facebook.finish_sign_in(state, code)
    except facebook.FacebookError as e:
        return _page("Not connected", e.message, False)
    except OSError as e:
        return _page("Not connected", str(e), False)
    names = [p.get("title") or "a Page" for p in pages]
    who = names[0] if len(names) == 1 else f"{len(names)} Pages"
    igs = []
    for p in pages:  # the Instagram account linked to each Page, if the sign-in may see it
        try:
            if ig := instagram.link_page(p, p.get("instagram_ok")):
                igs.append(ig["handle"] or ig["title"] or "Instagram")
        except facebook.FacebookError as e:
            log.warning("Instagram not read for Page %s: %s", p["id"], e.message)
    also = f" Instagram: {', '.join(igs)}." if igs else ""
    return _page(f"Connected {who}", "You can close this tab and go back to the app." + also + " To add or remove Pages "
                 "later, press Add Pages in Settings and choose Edit access on Facebook's page.", True)


@router.post("/facebook/accounts/{account_pk}/refresh")
def facebook_refresh(account_pk: int):
    a = _fb_account(account_pk)
    try:
        page = facebook.refresh_page(a)
        instagram.link_page(page)  # and its Instagram account, if one was linked since
        return {"account": page}
    except facebook.FacebookError as e:
        _fb_fail(e)


@router.post("/facebook/accounts/{account_pk}/disconnect")
def facebook_disconnect(account_pk: int):
    facebook.disconnect(_fb_account(account_pk))
    store.forget_videos(account_pk)
    return {"ok": True}


class FacebookMainBody(BaseModel):
    account_pk: int | None = None  # None: no main Page (the most followed opens first)


@router.put("/facebook/main")
def facebook_main(body: FacebookMainBody):
    """Which Page Platforms lists and opens first. Kept by its Facebook id, so it stays main after signing in again."""
    page = _fb_account(body.account_pk)["account_id"] if body.account_pk is not None else None
    facebook.set_main(page)
    return {"main": page, "accounts": _fb_pages()}


@router.post("/facebook/accounts/{account_pk}/sync")
def facebook_sync(account_pk: int):
    """Read this Page's details and videos from Facebook again, in the background. Nothing on Facebook changes."""
    a = _fb_account(account_pk)
    if a["status"] != "connected":
        raise HTTPException(409, a.get("status_note") or "Sign in to this Page again first.")
    syncer.start([account_pk, *_ig_of([account_pk])])
    return {"running": syncer.progress(account_pk)}


def _ig_of(page_pks: list[int]) -> list[int]:
    """The connected Instagram accounts of these Pages: synced with them."""
    return [ig["id"] for pk in page_pks if (ig := instagram.linked(pk)) and ig["status"] == "connected"]


@router.post("/facebook/sync")
def facebook_sync_all():
    pks = [a["id"] for a in store.accounts(facebook.PLATFORM) if a["status"] == "connected"]
    if not pks:
        raise HTTPException(409, "No Page is connected. Add Pages in Settings first.")
    syncer.start([*pks, *_ig_of(pks)])
    return {"accounts": pks}


def _ig_account(account_pk: int) -> dict:
    a = store.get_account(account_pk)
    if not a or a["platform"] != instagram.PLATFORM:
        raise HTTPException(404, "That Instagram account isn't connected here.")
    return a


@router.get("/instagram/accounts/{account_pk}/library")
def instagram_library(account_pk: int):
    """The account's posts (newest first) as the last sync read them, for its Page's Performance. No call to Meta."""
    _ig_account(account_pk)
    return {"synced_at": store.synced_at(account_pk), "items": [{**v, "state": "public"} for v in store.videos(account_pk)]}


@router.post("/instagram/accounts/{account_pk}/sync")
def instagram_sync(account_pk: int):
    """Read this Instagram account and its posts again (through its Page), in the background. Nothing on Instagram
    changes."""
    a = _ig_account(account_pk)
    if a["status"] != "connected":
        raise HTTPException(409, a.get("status_note") or "Sign in to its Facebook Page again first.")
    syncer.start([account_pk])
    return {"running": syncer.progress(account_pk)}


@router.get("/instagram/accounts/{account_pk}/sync")
def instagram_sync_status(account_pk: int):
    a = _ig_account(account_pk)
    running = syncer.progress(account_pk)
    return {"running": running, "synced_at": store.synced_at(account_pk), "account": _ig_public(a),
            "history": store.syncs(account_pk, 6)}


@router.get("/facebook/accounts/{account_pk}/sync")
def facebook_sync_status(account_pk: int):
    a = _fb_account(account_pk)
    running = syncer.progress(account_pk)  # asked first: once it is gone, its result is saved
    return {"running": running, "synced_at": store.synced_at(account_pk), "account": _fb_public(a),
            "history": store.syncs(account_pk, 6)}


@router.get("/facebook/accounts/{account_pk}/library")
def facebook_library(account_pk: int):
    """The Page's videos and reels (newest first) as Facebook had them at the last sync. No call to Facebook."""
    a = _fb_account(account_pk)
    page = f"https://business.facebook.com/latest/posts/published_posts?asset_id={a['account_id']}"
    def suite(v: dict) -> str:
        return facebook.suite_edit_url(a["account_id"], v["id"]) if yt_sync.state_of(v) == "scheduled" else page

    links = store.video_files(account_pk)
    pool = {f.checksum: f for f in match.files()} if links else {}
    return {"synced_at": store.synced_at(account_pk),
            "items": [{**v, "state": yt_sync.state_of(v), "file": _file_of(links.get((account_pk, v["id"])), pool),
                       "url": v["url"] or f"https://www.facebook.com/{v['id']}", "studio_url": suite(v)}
                      for v in store.videos(account_pk)]}


def _file_of(link: dict | None, pool: dict) -> dict | None:
    """The file on this Mac a video is, as the page shows it: None when not looked for or not found yet."""
    if not link:
        return None
    if link["how"] == "none":
        return {"how": "none"}
    f = pool.get(link["checksum"])
    return {"how": link["how"], "checksum": link["checksum"], "project_id": link["project_id"] or (f and f.project_id),
            "name": f.name if f else None, "path": f.path if f else None, "reel": f.reel if f else None,
            "gone": f is None}


class PublishAtBody(BaseModel):
    publish_at: str  # ISO time with offset, 15 minutes ahead at least; at most 6 months (YouTube) or 29 days (Facebook)


@router.put("/facebook/accounts/{account_pk}/videos/{video_id}/publish-at")
def change_facebook_time(account_pk: int, video_id: str, body: PublishAtBody):
    """Move a scheduled reel to a new time, on Facebook itself. confirmed: false when Facebook took the new time but
    doesn't show it yet; the kept copy then stays as it is until a sync."""
    a = _fb_account(account_pk)
    if not video_id.isalnum():
        raise HTTPException(404, "There is no such reel.")
    at = _publish_time(body.publish_at, facebook.SCHEDULE_MAX, "29 days: Facebook doesn't take later ones")
    try:
        iso, confirmed = facebook.reschedule(a, video_id, at)
    except facebook.NotScheduled as e:
        raise HTTPException(409, e.message) from e
    except facebook.FacebookError as e:
        _fb_fail(e)
    if confirmed:
        store.set_publish_at(a["id"], video_id, iso, yt_sync.timestamp(iso) or at)
    log.info("Page %s: reel %s now posts at %s%s", a["id"], video_id, iso, "" if confirmed else " (not shown yet)")
    return {"video_id": video_id, "publish_at": iso, "at": yt_sync.timestamp(iso) or at, "confirmed": confirmed}


@router.get("/facebook/accounts/{account_pk}/videos/{video_id}/files")
def facebook_video_files(account_pk: int, video_id: str):
    """The files on this Mac that could be this video (about as long; the likeliest first), and the one it is now."""
    _fb_account(account_pk)
    v = next((x for x in store.videos(account_pk) if x["id"] == video_id), None)
    if not v:
        raise HTTPException(404, "That video isn't on this Page (sync it first).")
    pool = match.files()
    cands = match.candidates(v, pool, gap=2.0)[:8]
    now = _file_of(store.video_files(account_pk).get((account_pk, video_id)), {f.checksum: f for f in pool})
    return {"file": now, "items": [{"checksum": f.checksum, "name": f.name, "path": f.path, "duration": f.duration,
                                    "reel": f.reel, "project_id": f.project_id, "words": n, "gap": round(gap, 2)}
                                   for n, gap, f in cands]}


class VideoFileBody(BaseModel):
    checksum: str | None = Field(default=None, max_length=128)  # None: none of these files is this video


@router.put("/facebook/accounts/{account_pk}/videos/{video_id}/file")
def facebook_video_file(account_pk: int, video_id: str, body: VideoFileBody):
    """Say by hand which file on this Mac a video is (or that it is none of them). A later match won't change it."""
    _fb_account(account_pk)
    if not any(x["id"] == video_id for x in store.videos(account_pk)):
        raise HTTPException(404, "That video isn't on this Page (sync it first).")
    if body.checksum is None:
        store.link_video(account_pk, video_id, None, None, "none")
    else:
        f = next((x for x in match.files() if x.checksum == body.checksum), None)
        if not f:
            raise HTTPException(404, "That file isn't on this Mac any more (Exported Items lists the ones it knows).")
        store.link_video(account_pk, video_id, f.checksum, f.project_id, "hand")
    return facebook_video_files(account_pk, video_id)


@router.post("/facebook/accounts/{account_pk}/match")
def facebook_match(account_pk: int):
    """Look again for the files of this Page's videos that have none yet (after adding a folder in Exported Items)."""
    _fb_account(account_pk)
    return match.link_account(account_pk)


class FacebookUploadBody(BaseModel):
    file_path: str = Field(max_length=4096)
    description: str = Field(default="", max_length=10_000)  # the caption: hashtags go here
    title: str = Field(default="", max_length=255)
    when: str = "now"                # now | scheduled | draft
    publish_at: str | None = None    # with "scheduled": ISO time with offset, 15 minutes to 29 days ahead
    reel_export_id: int | None = None
    project_id: int | None = None
    cover: bool = False              # send the reel's own cover: to Facebook once it has processed the video, to Instagram with it
    ai_label: bool = False           # made or changed with AI: Facebook and Instagram show their label (not on stories)
    facebook_story: bool = False     # also share it to the Page's story (at the reel's time)
    instagram: bool = False          # also post it to the Instagram account linked to the Page
    instagram_caption: str | None = Field(default=None, max_length=10_000)  # None: the same caption as Facebook
    instagram_when: str = "same"     # same (as Facebook) | now | scheduled
    instagram_publish_at: str | None = None
    instagram_story: bool = False    # also share it to the Instagram story (at Instagram's time)


@router.post("/facebook/accounts/{account_pk}/uploads")
def facebook_upload(account_pk: int, body: FacebookUploadBody):
    """Queue a reel for a Page: it is sent, then published now, at publish_at, or kept as a draft (worker.py). A wide
    video (16:9) goes up as a Facebook video instead, of any length, and to Facebook only. With
    instagram, the reel is queued for the Page's Instagram account too, with the same caption and time or its own
    (returned as "instagram_upload"); facebook_story and instagram_story share it to the stories as well, each at its
    side's time (returned in "stories"). Instagram and stories can't be scheduled through Meta's API: this Mac posts
    those at their time (store.claim_next_upload)."""
    a = _fb_account(account_pk)
    if a["status"] != "connected":
        raise HTTPException(409, a.get("status_note") or "Sign in to this Page again first.")
    if body.when not in ("now", "scheduled", "draft"):
        raise HTTPException(400, "Choose when it goes up: now, at a time, or as a draft.")
    if body.instagram_when not in ("same", "now", "scheduled"):
        raise HTTPException(400, "Choose when it goes up on Instagram: with Facebook, now, or at a time.")
    if body.instagram_story and not body.instagram:
        raise HTTPException(400, "Turn on Instagram to share it to the Instagram story.")
    if body.facebook_story and body.when == "draft":
        raise HTTPException(400, "A story can't wait as a draft. Post the reel now or schedule it, or leave the story off.")
    ig = instagram.linked(a["id"]) if body.instagram else None
    ig_text = (body.description if body.instagram_caption is None else body.instagram_caption).strip()
    if body.instagram:
        if not ig:
            raise HTTPException(400, "This Page has no Instagram account linked here. Link one to the Page on Facebook, "
                                     "then press Refresh next to the Page in Settings.")
        if ig["status"] != "connected" or not ig.get("can_edit"):
            raise HTTPException(403, "The Page's sign-in doesn't let this app post to Instagram yet. In Settings → "
                                     "Instagram, follow the steps and sign in again.")
        if body.when == "draft" and body.instagram_when == "same":
            raise HTTPException(400, "Instagram doesn't keep drafts from apps. Give Instagram its own time, or turn "
                                     "Instagram off for this draft.")
        if not ig_text:
            raise HTTPException(400, "Write the caption for Instagram.")
        if why := instagram.check_caption(ig_text):
            raise HTTPException(400, why)
        if instagram.posted_today(ig["id"]) + 1 + body.instagram_story > instagram.POSTS_A_DAY:
            raise HTTPException(429, f"Instagram lets an app publish {instagram.POSTS_A_DAY} posts a day to an account, "
                                     "and this one has had that many in the last 24 hours.")
    path = Path(body.file_path).expanduser()
    if not path.is_file() or path.suffix.lower() not in config.VIDEO_EXTENSIONS:
        raise HTTPException(400, "Choose a video file (.mp4, .mov, …) that is still there.")
    size = path.stat().st_size
    if not 0 < size <= MAX_FILE:
        raise HTTPException(400, "The file is empty or too big.")
    try:
        info = media.probe(path)
    except Exception:
        info = {}
    length, wide = float(info.get("duration_sec") or 0), (info.get("width") or 0) > (info.get("height") or 0)
    if wide and (body.instagram or body.facebook_story or body.instagram_story):
        raise HTTPException(400, "A wide video goes to the Facebook Page only from here: Instagram and stories are for vertical ones.")
    if wide and body.ai_label:
        raise HTTPException(400, "Facebook lets apps put the AI label on reels only. Post the video without it, then add the "
                                 "label in Meta Business Suite.")
    if not wide and length and not facebook.REEL_MIN <= length <= facebook.REEL_MAX + 0.5:
        raise HTTPException(400, f"Facebook takes reels of {facebook.REEL_MIN} to {facebook.REEL_MAX} seconds through "
                                 f"the API; this video is {round(length)} seconds. Post a longer one in Meta Business Suite.")
    if (body.facebook_story or body.instagram_story) and length and not facebook.STORY_MIN <= length <= facebook.STORY_MAX + 0.5:
        raise HTTPException(400, f"A story takes a video of {facebook.STORY_MIN} to {facebook.STORY_MAX} seconds; this one "
                                 f"is {round(length)} seconds. Leave the story off for it.")
    if body.instagram_story and size > instagram.STORY_BYTES:
        raise HTTPException(400, f"Instagram takes story videos of up to 100 MB; this one is {size / 1024 / 1024:.0f} MB. "
                                 "Leave the Instagram story off for it.")
    publish_at = _publish_time(body.publish_at, facebook.SCHEDULE_MAX, "29 days") if body.when == "scheduled" else None
    if body.when == "scheduled" and not publish_at:
        raise HTTPException(400, "Pick the time it goes up.")
    ig_at = publish_at
    if body.instagram_when == "now":
        ig_at = None
    elif body.instagram_when == "scheduled":
        ig_at = _publish_time(body.instagram_publish_at, facebook.SCHEDULE_MAX, "29 days")
        if not ig_at:
            raise HTTPException(400, "Pick the time it goes up on Instagram.")
    if not wide and facebook.posted_today(account_pk) >= facebook.POSTS_A_DAY:
        raise HTTPException(429, f"Facebook lets an app post {facebook.POSTS_A_DAY} reels a day to a Page, and this Page "
                                 "has had that many in the last 24 hours. Schedule this one for tomorrow instead.")
    try:
        fp = media.fingerprint(path)
    except OSError:
        fp = None
    text = body.description.strip()
    title = body.title.strip() or (text.splitlines()[0][:100] if text else path.stem)
    up_id = store.add_upload(a["id"], {
        "file_path": str(path), "file_name": path.name, "file_size": size, "fingerprint": fp, "title": title,
        "description": text, "privacy": "draft" if body.when == "draft" else "private" if publish_at else "public",
        "reel_export_id": body.reel_export_id, "project_id": _reel_of(path, fp, body.project_id),
        "publish_at": publish_at, "ai_label": body.ai_label, "post_as": "video" if wide else None})
    if body.cover:
        _queue_thumbnail(up_id, store.get_upload(up_id)["project_id"])
    same = {"file_path": str(path), "file_name": path.name, "file_size": size, "fingerprint": fp, "title": title,
            "reel_export_id": body.reel_export_id, "project_id": store.get_upload(up_id)["project_id"]}
    ig_id, stories = None, []
    if ig:
        ig_id = store.add_upload(ig["id"], {**same, "description": ig_text, "privacy": "private" if ig_at else "public",
                                            "publish_at": ig_at, "ai_label": body.ai_label})
        if body.cover:
            _queue_thumbnail(ig_id, same["project_id"])
    if body.facebook_story:  # a story has no caption
        stories.append(store.add_upload(a["id"], {**same, "privacy": "private" if publish_at else "public",
                                                  "publish_at": publish_at, "post_as": "story"}))
    if ig and body.instagram_story:
        stories.append(store.add_upload(ig["id"], {**same, "privacy": "private" if ig_at else "public",
                                                   "publish_at": ig_at, "post_as": "story"}))
    worker.wake()
    return {**_with_progress(store.get_upload(up_id)),
            "instagram_upload": _with_progress(store.get_upload(ig_id)) if ig_id else None,
            "stories": [_with_progress(store.get_upload(i)) for i in stories]}


@router.get("/accounts/{account_pk}/stats")
def account_stats(account_pk: int, days: int = 90, window: int = 7):
    """Daily followers, videos and views of a channel or Page, and what each video gained lately (store.stats)."""
    a = store.get_account(account_pk)
    if not a or a["status"] == "disconnected":
        raise HTTPException(404, "That account isn't connected here.")
    return store.stats(account_pk, max(7, min(days, 365)), max(1, min(window, 60)))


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
    store.forget_videos(account_pk)
    return {"ok": True}


# ---------- sync with YouTube ----------

@router.post("/youtube/accounts/{account_pk}/sync")
def start_sync(account_pk: int):
    """Read this channel from YouTube again, in the background. Nothing on YouTube changes."""
    a = _account(account_pk)
    if a["status"] != "connected":
        raise HTTPException(409, a.get("status_note") or "Connect the channel again first.")
    syncer.start([account_pk])
    return {"running": syncer.progress(account_pk)}


@router.post("/youtube/sync")
def start_sync_all():
    """The same for every connected channel, one after another."""
    pks = [a["id"] for a in store.accounts(youtube.PLATFORM) if a["status"] == "connected"]
    if not pks:
        raise HTTPException(409, "No channel is connected. Connect one first.")
    syncer.start(pks)
    return {"accounts": pks}


@router.get("/youtube/accounts/{account_pk}/sync")
def sync_status(account_pk: int):
    """How far a running sync is, when the last good one finished, and what the last ones changed (newest first)."""
    a = _account(account_pk)
    running = syncer.progress(account_pk)  # asked first: once it is gone, its result is saved
    return {"running": running, "synced_at": store.synced_at(account_pk), "account": _public(a),
            "history": store.syncs(account_pk, 6)}


@router.get("/youtube/accounts/{account_pk}/library")
def library(account_pk: int):
    """The channel's videos (newest first) and playlists as YouTube had them at the last sync. No call to YouTube.
    playlists is null until a sync has read them."""
    _account(account_pk)
    sent = store.sent_videos(account_pk)
    lists = store.playlists(account_pk)
    return {"synced_at": store.synced_at(account_pk),
            "playlists": lists and [{**p, "url": f"https://www.youtube.com/playlist?list={p['id']}",
                                     "studio_url": f"https://studio.youtube.com/playlist/{p['id']}/videos"}
                                    for p in lists],
            "items": [{**v, "state": yt_sync.state_of(v), "late": yt_sync.is_late(v, sent.get(v["id"])),
                       "due": (sent.get(v["id"]) or {}).get("publish_at"),  # when it was scheduled for from here
                       "url": f"https://www.youtube.com/watch?v={v['id']}",
                       "studio_url": f"https://studio.youtube.com/video/{v['id']}/edit"}
                      for v in store.videos(account_pk)]}


# ---------- uploads ----------

class UploadBody(BaseModel):
    file_path: str = Field(max_length=4096)
    title: str = Field(max_length=500)
    description: str = Field(default="", max_length=20_000)
    tags: list[str] = Field(default_factory=list, max_length=200)
    privacy: str = "private"
    category_id: str = Field(default="22", max_length=4)
    made_for_kids: bool | None = None
    ai_label: bool = False          # made or changed with AI: the platform shows its label
    reel_export_id: int | None = None
    project_id: int | None = None   # the reel (Reel Generator project); looked up from the file when not given
    thumbnail: bool = False         # send the reel's custom thumbnail once the video is processed
    publish_at: str | None = None   # ISO time with offset: upload now, YouTube publishes it then


SCHEDULE_MIN = 15 * 60       # YouTube wants a scheduled time in the future; leave time to upload and process
SCHEDULE_MAX = 180 * 86400   # and not too far ahead


def _publish_time(text: str | None, most: float = SCHEDULE_MAX, most_text: str = "6 months") -> float | None:
    if not text:
        return None
    from datetime import datetime
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as e:
        raise HTTPException(400, "That isn't a time.") from e
    if when.tzinfo is None:
        raise HTTPException(400, "Give the time with its time zone.")
    t = when.timestamp()
    import time as _time
    if t < _time.time() + SCHEDULE_MIN:
        raise HTTPException(400, "Pick a time at least 15 minutes from now, so the video can upload and process first.")
    if t > _time.time() + most:
        raise HTTPException(400, f"Pick a time within the next {most_text}.")
    return t


def _reel_of(path: Path, fp: str | None, project_id: int | None) -> int | None:
    if reel_store.MIGRATION_ERROR:
        return None
    try:
        if project_id and reel_store.get_project(project_id):
            return project_id
        match = reel_store.reel_for_file(str(path), fp)
    except Exception:  # the Reel Generator's database may not exist yet
        log.exception("could not look up the reel of %s", path.name)
        return None
    return match and match["project_id"]


THUMB_MAX = 2 * 1024 * 1024  # what YouTube takes


def _queue_thumbnail(upload_id: int, project_id: int | None, now: bool = False) -> bool:
    """Copy the reel's thumbnail, or else the one next to the video, for this upload (later edits don't change what
    was sent). now: the video is already up, send it at the next chance. Facebook and Instagram get the cover
    the reel has for them."""
    up = store.get_upload(upload_id)
    account = store.get_account(up["account_id"])
    t = reel_store.thumbnail_get(project_id) if project_id else None
    source = Path(t["file_path"]) if t and Path(t["file_path"]).is_file() else None
    if source and account and account["platform"] in (facebook.PLATFORM, instagram.PLATFORM):
        source = _cover(project_id, account["platform"]) or source
    if not source:
        source = details.thumbnail(_written(Path(up["file_path"]), up["fingerprint"]))
        if account and account["platform"] in (facebook.PLATFORM, instagram.PLATFORM):
            source = details.cover(Path(up["file_path"]), account["platform"]) or source
    if not source:
        return False
    store.THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    dest = store.THUMBS_DIR / f"{upload_id}.jpg"
    if source.stat().st_size <= THUMB_MAX or not media.grab(source, 0, dest, 1920):  # too big: a smaller JPEG of it
        shutil.copyfile(source, dest)
    fields = {"thumbnail_path": str(dest), "thumbnail_error": None}
    if now:
        fields.update(thumbnail_status="waiting", thumbnail_next=0)
    store.update_upload(upload_id, **fields)
    return True


def _cover(project_id: int | None, platform: str = facebook.PLATFORM) -> Path | None:
    """The Facebook or Instagram cover saved with a reel's thumbnail (its words where they aren't cropped: covers.py)."""
    p = reel_store.project_dir(project_id) / covers.file_name(platform) if project_id else None
    return p if p and p.is_file() else None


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
    publish_at = _publish_time(body.publish_at)
    try:
        details = youtube.clean_details({**body.model_dump(), "privacy": "private" if publish_at else body.privacy})
    except youtube.YouTubeError as e:
        _fail(e)
    try:
        fp = media.fingerprint(path)
    except OSError:
        fp = None
    project_id = _reel_of(path, fp, body.project_id)
    up_id = store.add_upload(a["id"], {**details, "file_path": str(path), "file_name": path.name, "file_size": size,
                                       "fingerprint": fp, "reel_export_id": body.reel_export_id,
                                       "project_id": project_id, "publish_at": publish_at})
    if body.thumbnail:
        _queue_thumbnail(up_id, project_id)
    worker.wake()
    return _with_progress(store.get_upload(up_id))


@router.get("/uploads")
def list_uploads(account_id: int | None = None, limit: int = 50):
    return {"items": [_with_progress(u) for u in store.uploads(account_id, max(1, min(limit, 200)))],
            "uploading": worker.current["id"] if worker.current else None}


@router.put("/youtube/accounts/{account_pk}/videos/{video_id}/publish-at")
def change_publish_at(account_pk: int, video_id: str, body: PublishAtBody):
    """Move a scheduled video to a new time, on YouTube itself (videos.update, its status only). It needs a sign-in
    that lets the app edit videos: one made before that was asked for gets 403, and the page offers to sign in again."""
    a = _account(account_pk)
    if a["status"] != "connected":
        raise HTTPException(401, "Sign in to YouTube again first.")
    if not a.get("can_edit"):
        raise HTTPException(403, youtube.NO_EDIT)
    at = _publish_time(body.publish_at)
    try:
        iso = youtube.reschedule(a, video_id, at)
    except youtube.YouTubeError as e:
        if e.reason == "needsEdit":
            raise HTTPException(403, e.message) from e
        if e.reason in ("notScheduled", "videoNotFound"):
            raise HTTPException(409, e.message) from e
        _fail(e)
    at = yt_sync.timestamp(iso) or at
    store.set_publish_at(a["id"], video_id, iso, at)
    log.info("account %s: video %s now goes public at %s", a["id"], video_id, iso)
    return {"video_id": video_id, "publish_at": iso, "at": at}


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


@router.post("/uploads/{upload_id}/thumbnail")
def resend_thumbnail(upload_id: int):
    """Send the reel's current thumbnail to a video already uploaded (a new one, or one that failed)."""
    up = store.get_upload(upload_id)
    if not up or up["status"] != "done" or not up.get("video_id"):
        raise HTTPException(409, "Only a finished upload can get a thumbnail.")
    account = store.get_account(up["account_id"])
    if up.get("post_as") in ("story", "post") or (account and account["platform"] == instagram.PLATFORM):
        raise HTTPException(400, "Stories, posts and Instagram reels can't get a cover from here.")
    if not _queue_thumbnail(upload_id, up.get("project_id"), now=True):
        raise HTTPException(400, "No thumbnail found. Make one for the reel (Reel Generator → SEO → Thumbnail), or put "
                                 "name-thumbnail.jpg next to the video.")
    worker.wake()
    return _with_progress(store.get_upload(upload_id))


@router.get("/uploads/{upload_id}/thumbnail.jpg")
def upload_thumbnail(upload_id: int):
    up = store.get_upload(upload_id)
    if not up or not up.get("thumbnail_path") or not Path(up["thumbnail_path"]).is_file():
        raise HTTPException(404, "No thumbnail was sent with this upload.")
    return FileResponse(up["thumbnail_path"], media_type="image/jpeg")


# ---------- where each reel is ----------

@router.get("/map")
def reel_map():
    """Every reel and where it is uploaded: per platform and channel, the video, its state and its thumbnail.
    Uploads of files that aren't a reel are listed apart. Coming-soon platforms have no channels yet."""
    ups = store.all_uploads()
    accounts = {a["id"]: a for a in store.accounts()}
    videos = {(v["account_id"], v["id"]): v for v in store.videos()}  # as of the last sync
    real = {k: yt_sync.state_of(v) for k, v in videos.items()}
    reels: dict[int, dict] = {}
    if not reel_store.MIGRATION_ERROR:
        try:
            for p in reel_store.list_projects():
                reels[p["id"]] = {"project_id": p["id"], "name": p["name"], "duration": p.get("duration"),
                                  "updated_at": p.get("updated_at"), "uploads": [], "removed": []}
        except Exception:
            log.exception("could not read Reel Generator projects")
    other = []
    for up in ups:
        if up["status"] == "canceled" or up.get("post_as") == "story":  # (a story is gone after a day)
            continue
        pid = up.get("project_id")
        if pid is None:  # uploaded before reels were recorded: look it up once and keep it
            pid = _reel_of(Path(up["file_path"]), up.get("fingerprint"), None)
            if pid:
                store.update_upload(up["id"], project_id=pid)
        a = accounts.get(up["account_id"]) or {}
        v = videos.get((up["account_id"], up.get("video_id")))
        item = {"upload_id": up["id"], "platform": a.get("platform", "youtube"), "account_id": up["account_id"],
                "account": a.get("title") or a.get("handle"), "handle": a.get("handle"), "status": up["status"],
                "privacy": up["privacy"], "state": real.get((up["account_id"], up.get("video_id"))), "title": up["title"], "video_id": up.get("video_id"),
                "url": _links(up)[0],
                "thumbnail_status": up.get("thumbnail_status"), "thumbnail_error": up.get("thumbnail_error"),
                "error": up.get("error"), "at": up.get("finished_at") or up["created_at"], "file_name": up["file_name"],
                "publish_at": yt_sync.timestamp(v["publish_at"]) if v else up.get("publish_at"), "views": v["views"] if v else None}
        if pid in reels:  # a video deleted on YouTube is listed apart: the reel isn't there any more
            reels[pid]["removed" if item["state"] == "removed" else "uploads"].append(item)
        else:
            other.append(item)
    # reels on a Page that were posted some other way, found by match.py (or picked by hand)
    sent = {(u["account_id"], u.get("video_id")) for u in ups}
    for (pk, vid), link in store.video_files().items():
        a, v = accounts.get(pk), videos.get((pk, vid))
        if link["how"] in ("upload", "none") or (pk, vid) in sent or not a or not v or link["project_id"] not in reels:
            continue
        reels[link["project_id"]]["uploads"].append({
            "upload_id": None, "platform": a["platform"], "account_id": pk, "account": a.get("title") or a.get("handle"),
            "handle": a.get("handle"), "status": "done", "privacy": v["privacy"], "state": yt_sync.state_of(v),
            "title": v["title"], "video_id": vid, "url": v.get("url"), "thumbnail_status": None, "thumbnail_error": None,
            "error": None, "at": yt_sync.timestamp(v["published_at"]) or link["linked_at"], "file_name": None,
            "publish_at": yt_sync.timestamp(v["publish_at"]), "views": v["views"], "found": link["how"]})
    channels = [{"id": a["id"], "platform": a["platform"], "title": a.get("title"), "handle": a.get("handle"),
                 "thumbnail": a.get("thumbnail"), "status": a["status"]} for a in accounts.values()
                if a["platform"] in (youtube.PLATFORM, facebook.PLATFORM)]
    platforms = [{"id": "youtube", "name": "YouTube", "ready": True}, {"id": "facebook", "name": "Facebook", "ready": True},
                 *({"id": c["id"], "name": c["name"], "ready": False} for c in COMING)]
    return {"channels": channels, "platforms": platforms,
            "reels": sorted(reels.values(), key=lambda r: (not r["uploads"], -(r["updated_at"] or 0))), "other": other}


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

    def with_tags(d: str) -> str:
        return "\n\n".join(x for x in (d or "", hashtags) if x)

    t = reel_store.thumbnail_get(project_id)
    return {"title": seo["title"], "tags": seo.get("tags") or [], "project_id": project_id,
            "language": seo.get("language") or "auto",
            "description": with_tags(seo.get("description")),
            "titles": [x for x in seo.get("titles") or [] if x != seo["title"]],  # other titles to pick
            "descriptions": [with_tags(d) for d in seo.get("descriptions") or [] if d],  # earlier descriptions
            "thumbnail": _thumb(project_id, t)}


def _thumb(project_id: int | None, t: dict | None = None) -> dict | None:
    t = t or (reel_store.thumbnail_get(project_id) if project_id else None)
    return {"url": f"/api/reel-generator/projects/{project_id}/thumbnail.jpg?v={int(t['updated_at'])}",
            "width": t["width"], "height": t["height"]} if t else None


@router.get("/reel-seo")
def reel_seo(path: str):
    """The SEO of the reel a picked file belongs to, wherever the file is: the export path, the same bytes, or the
    [number] in its name. A video without a reel's SEO gets what was written by hand next to it (details.py).
    -> {match: {project_id, name, how, file_id} | None, seo | None, thumbnail | None,
        written: {name, check, notes} | None (the text file the seo is from),
        facebook: {caption, name} | None (the caption written for Facebook in a text file, for a reel too),
        cover: like thumbnail | None (the picture a Facebook upload sends as the cover),
        video: {width, height, duration} | None (as shown: a wide one isn't a reel)}."""
    p = Path(path).expanduser()
    try:
        fp = media.fingerprint(p) if p.is_file() else None
    except OSError:
        fp = None
    match = None
    if not reel_store.MIGRATION_ERROR:
        try:
            match = reel_store.reel_for_file(str(p), fp)
        except Exception:  # the Reel Generator's database may not exist yet
            log.exception("could not look up the reel of %s", p.name)
    pid = match and match["project_id"]
    seo = _upload_seo(pid)
    d = _written(p, fp)
    out = {"match": match, "seo": seo, "thumbnail": _thumb(pid) or _file_thumb(d), "written": None,
           "facebook": {"caption": d["facebook_caption"], "name": Path(d["text_path"]).name}
           if d and d["facebook_caption"] and d["text_path"] else None}
    try:
        info = media.probe(p) if fp and p.suffix.lower() in config.VIDEO_EXTENSIONS else None
    except Exception:  # not a video ffprobe can read
        info = None
    out["video"] = info and {"width": info["width"], "height": info["height"], "duration": info["duration_sec"]}
    own = _cover(pid) if _thumb(pid) else None
    out["cover"] = {**out["thumbnail"], "url": f"/api/reel-generator/projects/{pid}/cover/facebook.jpg"
                                               f"?v={int(own.stat().st_mtime)}"} if own else out["thumbnail"]
    beside = None if _thumb(pid) else details.cover(p, facebook.PLATFORM)
    if beside:  # written by hand: name-facebook-cover.jpg next to the video
        w, h = details._size(beside)
        out["cover"] = {"url": f"/api/platforms/file-thumbnail?path={quote(str(p), safe='')}&cover=facebook"
                               f"&v={int(beside.stat().st_mtime)}", "width": w or 1080, "height": h or 1920,
                        "file": beside.name}
    if d and not seo and (d["title"] or d["description"]):
        out["seo"] = {"title": d["title"] or "", "titles": d["titles"], "description": d["description"],
                      "descriptions": [], "tags": d["tags"]}
        out["written"] = {"name": Path(d["text_path"]).name, "check": d["check"], "notes": d["notes"]}
    return out


def _written(video: Path, fp: str | None) -> dict | None:
    """What was written by hand for a video; an unreadable folder or file must not stop an upload."""
    if video.suffix.lower() not in config.VIDEO_EXTENSIONS:
        return None
    try:
        return details.find(video, fp)
    except Exception:
        log.exception("could not read the details next to %s", video.name)
        return None


def _file_thumb(d: dict | None) -> dict | None:
    if not details.thumbnail(d):
        return None
    return {"url": f"/api/platforms/file-thumbnail?path={quote(d['path'], safe='')}&v={int(d['thumb_mtime'] or 0)}",
            "width": d["thumb_width"] or 0, "height": d["thumb_height"] or 0, "file": Path(d["thumb_path"]).name}


@router.get("/file-thumbnail")
def file_thumbnail(path: str, cover: str = ""):
    """The thumbnail found next to a video (path: the video's); cover: its Facebook or Instagram cover instead."""
    if cover in (facebook.PLATFORM, instagram.PLATFORM):
        p = details.cover(Path(path), cover) if Path(path).suffix.lower() in config.VIDEO_EXTENSIONS else None
        if not p:
            raise HTTPException(404, "No cover next to that video.")
        return FileResponse(p)
    p = details.thumbnail(store.get_details(path))
    if not p:
        raise HTTPException(404, "No thumbnail next to that video.")
    return FileResponse(p)


@router.get("/preview")
def preview(path: str):
    """Play a chosen video in the page (video files only)."""
    p = Path(path).expanduser()
    if p.suffix.lower() not in config.VIDEO_EXTENSIONS or not p.is_file():
        raise HTTPException(404, "That file isn't there.")
    return FileResponse(p)


# ---------- upload planner ----------

@router.get("/schedule")
def upload_plan(tz: str = "UTC", audience: str = schedule.DEFAULT_AUDIENCE, days: int = 7, per_day: int = 4,
                same: bool = False, times: str = "", account: int | None = None):
    """The best upload times for the next days in the user's time zone (per_day of them a day), with occasions and
    what to post. With `same`, the same times every day (the best over the days together); with `times` ("HH:MM,..."),
    the user's own times every day; otherwise each day's best around what `account` already has scheduled."""
    try:
        mine = schedule.parse_times(times) if times.strip() else None
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    taken = None
    if account is not None and not same and not mine:
        try:
            taken = [i["publish_at"] for i in _scheduled(account)["items"]]
        except HTTPException:
            taken = None  # not a channel (any more): plan as for an empty day
    return schedule.plan(tz, audience, days, per_day=per_day, same=same, mine=mine, taken=taken)


@router.get("/youtube/accounts/{account_pk}/scheduled")
def scheduled(account_pk: int):
    _account(account_pk)
    return _scheduled(account_pk)


@router.get("/facebook/accounts/{account_pk}/scheduled")
def facebook_scheduled(account_pk: int):
    """What is scheduled on this Page: the reels from here and the ones scheduled in Meta Business Suite."""
    _fb_account(account_pk)
    return _scheduled(account_pk)


def _scheduled(account_pk: int) -> dict:
    """What is scheduled to go public on this channel, to mark the planner's times that are taken: the uploads from
    here, and the videos scheduled in YouTube Studio that the last sync found. `state` says how each stands now:
    scheduled, public (its time came), late (its time came but YouTube kept it private), processing, or queued,
    uploading, failed (an upload from here that isn't on YouTube yet)."""
    import time as _time
    if not store.get_account(account_pk):
        raise HTTPException(404, "That account isn't connected here.")
    since = _time.time() - 86400
    real = {v["id"]: v for v in store.videos(account_pk)}
    items = []
    for u in store.scheduled_uploads(account_pk, since):
        v = real.pop(u["video_id"], None)
        if v and yt_sync.state_of(v) == "removed":
            continue
        # its time may have been changed in YouTube Studio
        when = (yt_sync.timestamp(v["publish_at"]) if v else None) or u["publish_at"]
        if u["status"] != "done":
            state = u["status"]
        elif not v:
            state = "scheduled"  # not synced since: as it was sent
        else:
            state = "late" if yt_sync.is_late(v, u) else yt_sync.state_of(v)
        items.append({"id": u["id"], "video_id": u["video_id"] if v else None, "title": (v or {}).get("title") or u["title"],
                      "publish_at": when, "status": u["status"], "state": state})
    for v in real.values():
        when = yt_sync.timestamp(v["publish_at"])
        if when and when > since and yt_sync.state_of(v) == "scheduled":
            items.append({"id": None, "video_id": v["id"], "title": v["title"], "publish_at": when, "status": "done",
                          "state": "scheduled"})
    return {"items": sorted(items, key=lambda i: i["publish_at"])}


@router.get("/timesheet")
def time_sheet():
    """Every video on every connected channel and Page, and the uploads from here no sync has found yet, by the time
    each went (or goes) public: the Time Sheet page. No call to a platform."""
    return timesheet.sheet()


@router.get("/schedule/slot")
def upload_slot(at: str, audience: str = schedule.DEFAULT_AUDIENCE):
    """One upload time (an ISO time with offset) in full: where it lands in each region."""
    try:
        return schedule.slot_detail(at, audience)
    except ValueError as e:
        raise HTTPException(400, "That isn't a time.") from e


_trend_cache: dict[str, tuple[float, list[dict]]] = {}
TREND_TTL = 6 * 3600  # a YouTube search costs 100 quota units: keep each answer 6 hours
_STOP = set("""a an and are as at be by for from how i in is it its me my of on or our the this to was we what when
who why with you your shorts short video viral status new full ft vs""".split())


def _trend_words(items: list[dict]) -> list[dict]:
    """The words and tags that come up most in the trending titles: a quick read of what the topics are."""
    import re
    from collections import Counter
    seen: Counter[str] = Counter()
    for v in items:
        words = {w.strip("#'") for w in re.findall(r"[#\w']{3,}", (v.get("title") or "").lower())}
        words |= {t.lower().strip("#'") for t in v.get("tags") or [] if len(t) <= 30}
        for w in words:
            if w and w not in _STOP and not w.isdigit():
                seen[w] += 1
    return [{"word": w, "count": n} for w, n in seen.most_common(14) if n >= 2]


@router.get("/youtube/accounts/{account_pk}/trending")
def trending(account_pk: int, occasion: str = "", q: str = "", lang: str = "", region: str = "",
             refresh: bool = False):
    """Most-viewed Islamic Shorts of the last 7 days for an occasion (or a search), cached for 6 hours.
    region: a trend-radar region id (us, gb, en, all, pk, ...), which sets the country and language; else
    lang: a two-letter language to favour (e.g. "en"), or empty for every language."""
    import time as _time
    a = _account(account_pk)
    query = (q.strip()[:80] or schedule.LIVE_QUERIES.get(occasion) or schedule.DEFAULT_QUERY)
    reg = next((r for r in schedule.RADAR_REGIONS if r[0] == region), None)
    code = reg[2] if reg else None
    lang = (reg[3] or "") if reg else (lang.strip().lower()[:2] if lang.strip().isalpha() else "")
    key = f"{code or ''}:{lang}:{query.lower()}"
    hit = _trend_cache.get(key)
    if hit and not refresh and _time.time() - hit[0] < TREND_TTL:
        stamp, items = hit
    else:
        try:
            items = youtube.trending(a, query, lang=lang or None, region=code)
        except youtube.YouTubeError as e:
            _fail(e)
        stamp = _time.time()
        _trend_cache[key] = (stamp, items)
    return {"query": query, "lang": lang, "region": reg[1] if reg else None, "checked_at": stamp, "items": items,
            "words": _trend_words(items)}


_radar_cache: dict[str, tuple[float, dict]] = {}


def _rising(items: list[dict], now: float) -> list[dict]:
    """Shorts from the last 3 days by views per hour since they went up: the ones still climbing fast are the likeliest
    to go viral this week."""
    from datetime import datetime
    out = []
    for v in items:
        try:
            age_h = max(1.0, (now - datetime.fromisoformat(v["published_at"].replace("Z", "+00:00")).timestamp()) / 3600)
        except (KeyError, TypeError, ValueError):
            continue
        out.append({**v, "hours": round(age_h), "per_hour": round((v.get("views") or 0) / age_h)})
    return sorted(out, key=lambda v: -v["per_hour"])


@router.get("/youtube/accounts/{account_pk}/radar")
def trend_radar(account_pk: int, region: str = "us", q: str = "", refresh: bool = False):
    """Trend radar for one region: the most-viewed Islamic Shorts of the last 7 days, the fastest-rising of the last 3
    days (views per hour), the words in their titles, and what is coming up in the next 30 days. Two YouTube searches
    (200 quota units), kept 6 hours."""
    import time as _time
    a = _account(account_pk)
    reg = next((r for r in schedule.RADAR_REGIONS if r[0] == region), schedule.RADAR_REGIONS[0])
    rid, name, code, lang, _aud = reg
    query = q.strip()[:80] or schedule.RADAR_QUERY
    key = f"{rid}:{query.lower()}"
    hit = _radar_cache.get(key)
    if hit and not refresh and _time.time() - hit[0] < TREND_TTL:
        data = hit[1]
    else:
        try:
            viral = youtube.trending(a, query, days=7, limit=24, lang=lang, region=code)
            fresh = youtube.trending(a, query, days=3, limit=40, lang=lang, region=code)
        except youtube.YouTubeError as e:
            _fail(e)
        now = _time.time()
        rising = _rising(fresh, now)[:16]
        data = {"checked_at": now, "viral": viral, "rising": rising,
                "viral_words": _trend_words(viral), "rising_words": _trend_words(rising)}
        _radar_cache[key] = (now, data)
    return {"region": {"id": rid, "name": name, "western": rid in schedule.WESTERN_RADAR}, "query": query, **data,
            "upcoming": schedule.radar_upcoming(rid),
            "notes": schedule.TRENDS["west"] if rid in schedule.WESTERN_RADAR else None,
            "regions": [{"id": r[0], "name": r[1]} for r in schedule.RADAR_REGIONS]}


@router.get("/radar/regions")
def radar_regions():
    """The regions the trend radar can look at, and what is coming up for each (no YouTube call)."""
    return {"regions": [{"id": r[0], "name": r[1]} for r in schedule.RADAR_REGIONS]}
