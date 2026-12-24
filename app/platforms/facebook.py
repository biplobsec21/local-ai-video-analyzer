"""Facebook Pages through Meta's Graph API: connect your own Meta app, sign in, and keep a lasting token per Page.

Sign-in is Facebook Login's manual flow. The user makes (or already has) an app at developers.facebook.com and adds its
App ID and App Secret on the Settings page; they go to the Keychain (keychain.py), never to a database, a log or the
page. "Add Pages" opens Facebook's login dialog in the system browser, and Facebook sends the browser back to this app
on localhost with a one-time code, checked against a random state. The code becomes a short user token, that becomes
a long-lived (60-day) user token, and /me/accounts turns it into one Page token per Page the person shared. Page
tokens made from a long-lived user token don't expire on a date (Meta ends them when the password changes, the person
loses their role on the Page, or the app's access is removed), so each Page stays connected without signing in again.

A sync (sync.py) reads each Page's details and its videos and reels (videos_page, reel_ids); it only reads.

Posting a reel (upload_reel, run by worker.py) is Meta's three steps: start (Facebook gives the reel an id), send the
file to rupload.facebook.com, then finish, which publishes it now, at a time (10 minutes to 29 days ahead) or keeps it
as a draft. The id is kept with the upload, so one cut off carries on from the bytes Facebook already has.
A wide video (16:9) isn't a reel: upload_video sends it in the pieces Facebook asks for to the Page's /videos.

Every call sends its token in the Authorization header and the App Secret in a POST body, so neither is in an address
that could be logged; addresses to graph.facebook.com are logged without their query (see __init__.py).
"""

import hashlib
import hmac
import json
import logging
import re
import secrets
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import httpx

from . import keychain, store

log = logging.getLogger("platforms.facebook")

PLATFORM = "facebook"
VERSION = "v27.0"
DIALOG_URL = f"https://www.facebook.com/{VERSION}/dialog/oauth"
GRAPH = f"https://graph.facebook.com/{VERSION}"
APP_KEY = "facebook-app"
CALLBACK_PATH = "/api/platforms/facebook/callback"
# Pages the person manages (pages_show_list), their numbers and picture (pages_read_engagement), and posting to them
# (pages_manage_posts: posts, videos and reels)
SCOPES = ("pages_show_list", "pages_read_engagement", "pages_manage_posts")
# the Instagram account linked to a Page, and posting reels to it (instagram.py). Not required to connect Pages; asked for
# only when Settings' Instagram button starts the sign-in (an app without the Instagram permissions would refuse the
# whole sign-in otherwise). A Login for Business configuration sets its own permissions.
INSTAGRAM_SCOPES = ("instagram_basic", "instagram_content_publish")
INSTAGRAM_INSIGHTS = "instagram_manage_insights"  # each post's views (a sync); not needed to post, so asked for alongside
PAGE_FIELDS = "id,name,username,link,picture.type(large){url},followers_count,fan_count,tasks,access_token"
DETAIL_FIELDS = "id,name,username,link,picture.type(large){url},followers_count,fan_count,category,cover{source}"
VIDEO_FIELDS = ("id,title,description,created_time,length,permalink_url,picture,thumbnails{uri,is_preferred},published,"
                "scheduled_publish_time,status,views,likes.summary(true).limit(0),comments.summary(true).limit(0)")
PAGE_SIZE = 100
VIDEOS_PAGE = 25   # videos with their views, likes and comments: Meta refuses 100 at once ("reduce the amount of data")
BY_ID = 25         # videos read by id in one batch request (the scheduled ones)
# a scheduled video has no views yet; asked for one by one (the Page's videos list leaves out the scheduled ones)
SCHEDULED_FIELDS = ("id,title,description,created_time,length,permalink_url,picture,thumbnails{uri,is_preferred},published,"
                    "scheduled_publish_time,status")
RATE_LIMIT = (4, 17, 32, 613, 80001)  # Meta's "too many calls" codes
MAIN_KEY = "facebook_main"  # settings: the id of the Page that Platforms lists and opens first
SIGN_IN_TTL = 15 * 60
RUPLOAD = f"https://rupload.facebook.com/video-upload/{VERSION}"
REEL_MIN, REEL_MAX = 3, 90                  # seconds: what Meta takes as a reel through the API
STORY_MIN, STORY_MAX = 3, 60                # seconds: a video story (a Page's, and Instagram's)
SCHEDULE_MIN, SCHEDULE_MAX = 15 * 60, 29 * 86400  # Meta: more than 10 minutes ahead, within 29 days
POSTS_A_DAY = 30                            # Meta: reels published through the API per Page in 24 hours
CHUNK = 1024 * 1024
APP_ID = re.compile(r"^\d{5,20}$")
CONFIG_ID = re.compile(r"^\d{5,20}$")
APP_SECRET = re.compile(r"^[0-9a-f]{32}$")

# Tests swap this for an httpx.MockTransport so nothing reaches Meta.
transport: httpx.BaseTransport | None = None

_lock = threading.Lock()
_pending: dict[str, dict] = {}  # state -> {redirect, at}


class FacebookError(Exception):
    def __init__(self, message: str, status: int = 0, code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.data: dict = {}  # Meta's whole answer


class NeedsSignIn(FacebookError):
    """Meta ended the Page's token (password changed, role removed, app access removed…)."""


class Canceled(Exception):
    """The upload was stopped from the page (or the app is quitting)."""


def _http(timeout: float = 60) -> httpx.Client:
    return httpx.Client(transport=transport, timeout=httpx.Timeout(timeout, connect=20), follow_redirects=False)


# ---------- the Meta app ----------

def save_app(app_id: str, app_secret: str, config_id: str = "") -> dict:
    """Check the App ID and secret with Meta (an app token is asked for), then keep them. config_id is for apps that
    use "Facebook Login for Business": its configuration ID replaces the list of permissions."""
    app_id, app_secret, config_id = app_id.strip(), app_secret.strip(), config_id.strip()
    if not APP_ID.match(app_id):
        raise FacebookError("The App ID is the number at the top of your app's page on developers.facebook.com.")
    if not APP_SECRET.match(app_secret):
        raise FacebookError("The App Secret is 32 letters and digits: in your app, App settings → Basic → App secret → Show.")
    if config_id and not CONFIG_ID.match(config_id):
        raise FacebookError("The configuration ID is a number: Facebook Login for Business → Configurations.")
    with _http() as h:
        try:
            r = h.post(f"{GRAPH}/oauth/access_token",
                       data={"client_id": app_id, "client_secret": app_secret, "grant_type": "client_credentials"})
        except httpx.TransportError as e:
            raise FacebookError("Couldn't reach Facebook. Check the internet connection, then try again.") from e
        tok = _json(r)
        if r.status_code != 200 or "access_token" not in tok:
            raise FacebookError("Facebook didn't accept this App ID and App Secret. Copy both again from App settings → "
                                "Basic, and check the secret wasn't reset.", r.status_code, _code(tok))
        app_token = tok["access_token"]
        proof = _proof(app_token, {"app_secret": app_secret})
        r = h.get(f"{GRAPH}/{app_id}", params={"fields": "name", "appsecret_proof": proof},
                  headers={"Authorization": f"Bearer {app_token}"})
    name = _json(r).get("name") if r.status_code == 200 else None
    keychain.put(APP_KEY, {"app_id": app_id, "app_secret": app_secret, "config_id": config_id or None, "name": name})
    return app_info()


def _app() -> dict:
    a = keychain.get(APP_KEY)
    if not a:
        raise FacebookError("Add your Meta app first: its App ID and App Secret.")
    return a


def app_info() -> dict | None:
    """What the page may know about the app: never the secret."""
    a = keychain.get(APP_KEY)
    if not a:
        return None
    return {"app_id": a["app_id"], "name": a.get("name") or "", "config_id": a.get("config_id") or None}


def delete_app() -> None:
    keychain.delete(APP_KEY)


def _proof(token: str, app: dict) -> str:
    """appsecret_proof: needed when the app has "Require App Secret" on, harmless when it doesn't."""
    return hmac.new(app["app_secret"].encode(), token.encode(), hashlib.sha256).hexdigest()


# ---------- sign in ----------

def start_sign_in(redirect_uri: str, instagram: bool = False) -> str:
    """The Facebook address to open in the browser. instagram: ask for the Instagram permissions too."""
    app = _app()
    state = secrets.token_urlsafe(24)
    now = time.time()
    with _lock:
        for k in [k for k, v in _pending.items() if now - v["at"] > SIGN_IN_TTL]:
            del _pending[k]
        _pending[state] = {"redirect": redirect_uri, "at": now}
    params = {"client_id": app["app_id"], "redirect_uri": redirect_uri, "state": state, "response_type": "code"}
    if app.get("config_id"):
        params.update(config_id=app["config_id"], override_default_response_type="true")
    else:
        params["scope"] = ",".join(SCOPES + ((*INSTAGRAM_SCOPES, INSTAGRAM_INSIGHTS) if instagram else ()))
    return f"{DIALOG_URL}?{urlencode(params)}"


def finish_sign_in(state: str, code: str) -> list[dict]:
    """Swap the one-time code for a lasting token per Page and keep them. Returns the Pages connected, each with
    "instagram_ok": whether the sign-in allowed posting to Instagram (instagram.link_page)."""
    with _lock:
        pending = _pending.pop(state or "", None)
    if not pending or time.time() - pending["at"] > SIGN_IN_TTL:
        raise FacebookError("This sign-in link is old or wasn't started here. Press Add Pages again in Settings.")
    if not code:
        raise FacebookError("Facebook didn't send a sign-in code. Press Add Pages again.")
    app = _app()
    short = _token_call({"client_id": app["app_id"], "client_secret": app["app_secret"],
                         "redirect_uri": pending["redirect"], "code": code}, "Facebook refused the sign-in")
    user_token = _token_call({"client_id": app["app_id"], "client_secret": app["app_secret"],
                              "grant_type": "fb_exchange_token", "fb_exchange_token": short},
                             "Facebook didn't give a lasting sign-in")
    me = _call("GET", "me", user_token, app, {"fields": "id,name"})
    granted = {p.get("permission") for p in _call("GET", "me/permissions", user_token, app).get("data", [])
               if p.get("status") == "granted"}
    missing = [s for s in SCOPES if s not in granted]
    if missing and not app.get("config_id"):
        raise FacebookError("Facebook wasn't allowed everything this app needs (" + ", ".join(missing) + "). Press "
                            "Add Pages again, choose Edit access on Facebook's page and leave every permission on.")
    pages, after = [], None
    while True:
        params = {"fields": PAGE_FIELDS, "limit": 100, **({"after": after} if after else {})}
        data = _call("GET", "me/accounts", user_token, app, params)
        pages += data.get("data") or []
        after = ((data.get("paging") or {}).get("cursors") or {}).get("after") if (data.get("paging") or {}).get("next") else None
        if not after:
            break
    pages = [p for p in pages if p.get("access_token")]
    if not pages:
        raise FacebookError("No Facebook Page came back. On Facebook's page, choose Edit access and tick the Pages to "
                            "connect. A Page in a Meta business portfolio needs you to have full control of it there.")
    done = []
    for p in pages:
        keychain.put(_token_key(p["id"]), {"page_token": p["access_token"], "user_id": me.get("id")})
        info = _page_info(p)
        info["email"] = me.get("name")  # who signed in for this Page, shown next to it
        pk = store.save_account(PLATFORM, info)
        store.set_sign_in(pk, None)  # a Page token from a long-lived user token has no end date
        done.append({**store.get_account(pk), "instagram_ok": all(s in granted for s in INSTAGRAM_SCOPES)})
    return done


def _token_key(page_id: str) -> str:
    return f"facebook-page-{page_id}"


def _token_call(data: dict, lead: str) -> str:
    try:
        with _http() as h:
            r = h.post(f"{GRAPH}/oauth/access_token", data=data)
    except httpx.TransportError as e:
        raise FacebookError("Couldn't reach Facebook. Check the internet connection, then try again.") from e
    tok = _json(r)
    if r.status_code != 200 or "access_token" not in tok:
        raise FacebookError(_message(tok, lead), r.status_code, _code(tok))
    return tok["access_token"]


def page_token(account: dict) -> str:
    saved = keychain.get(_token_key(account["account_id"]))
    if not saved:
        store.set_account_status(account["id"], "expired", "Sign in again: the saved login is missing.")
        raise NeedsSignIn("Sign in to Facebook again: the saved login is missing.")
    return saved["page_token"]


def _call(method: str, path: str, token: str, app: dict, params: dict | None = None,
          account: dict | None = None, data: dict | None = None, files: dict | None = None, timeout: float = 60) -> dict:
    """One Graph API call; a token Meta ended marks the Page "Sign in again". data: a POST's form body (text that
    shouldn't be in an address, like a reel's description); files: a file sent with it."""
    try:
        with _http(timeout) as h:
            r = h.request(method, f"{GRAPH}/{path}", params={**(params or {}), "appsecret_proof": _proof(token, app)},
                          data=data, files=files, headers={"Authorization": f"Bearer {token}"})
    except httpx.TransportError as e:
        raise FacebookError("Couldn't reach Facebook. Check the internet connection, then try again.") from e
    data = _json(r)
    if r.status_code == 200:
        return data
    code = _code(data)
    if code in (190, 102, 463, 467) or r.status_code == 401:
        note = "Facebook ended this Page's sign-in (a changed password, a removed role or removed app access). Sign in again."
        if account:
            store.set_account_status(account["id"], "expired", note)
        raise NeedsSignIn(note, r.status_code, code)
    e = FacebookError(_message(data, "Facebook said no"), r.status_code, code)
    e.data = data
    raise e


def page_scopes(account: dict) -> set[str] | None:
    """The permissions this Page's saved sign-in has now (Meta's debug_token, asked with the app's own token), or None
    when Meta couldn't say. Read only."""
    token, app = page_token(account), _app()
    try:
        with _http() as h:
            r = h.get(f"{GRAPH}/debug_token", params={"input_token": token, "access_token": f"{app['app_id']}|{app['app_secret']}"})
    except httpx.TransportError:
        return None
    d = (_json(r) or {}).get("data") or {}
    if r.status_code != 200 or not d.get("is_valid"):
        return None
    return set(d.get("scopes") or [])


def _page_info(p: dict) -> dict:
    pic = ((p.get("picture") or {}).get("data") or {}).get("url")
    followers = p.get("followers_count")
    return {
        "account_id": p["id"],
        "handle": f"@{p['username']}" if p.get("username") else None,
        "title": p.get("name"),
        "thumbnail": pic,
        "followers": followers if isinstance(followers, int) else p.get("fan_count"),
        "uploads_list": p.get("link"),  # the Page's address on Facebook
    }


# ---------- the main Page ----------

def main_page() -> str | None:
    return store.get_setting(MAIN_KEY)


def set_main(page_id: str | None) -> None:
    store.set_setting(MAIN_KEY, page_id or None)


# ---------- reading a Page (sync.py) ----------

def page_details(account: dict, token: str) -> dict:
    """The Page as Facebook has it now, in the shape store.save_sync takes."""
    p = _call("GET", account["account_id"], token, _app(), {"fields": DETAIL_FIELDS}, account)
    return {**_page_info(p), "category": p.get("category"), "cover": (p.get("cover") or {}).get("source")}


def reel_ids(account: dict, token: str, after: str | None = None) -> tuple[set[str], str | None]:
    """One page of the Page's reels, ids only (the videos list has them too, but doesn't say which are reels)."""
    d = _call("GET", f"{account['account_id']}/video_reels", token, _app(),
              {"fields": "id", "limit": PAGE_SIZE, **({"after": after} if after else {})}, account)
    return {str(v["id"]) for v in d.get("data", []) if v.get("id")}, _next(d)


_page_sizes: dict[str, int] = {}  # Page id -> the videos page size Meta last took (asked for again next time)


def _too_much(e: FacebookError) -> bool:
    return "reduce the amount of data" in (e.message or "").lower()


def videos_page(account: dict, token: str, reels: set[str], after: str | None = None) -> tuple[list[dict], str | None]:
    """One page of the Page's published videos (reels included), newest first, in the shape store.save_sync takes.
    When Meta says it is too much data at once, the same page is asked for smaller (and the next ones too)."""
    size = min(PAGE_SIZE, VIDEOS_PAGE, _page_sizes.get(account["account_id"], VIDEOS_PAGE))
    while True:
        try:
            d = _call("GET", f"{account['account_id']}/videos", token, _app(),
                      {"fields": VIDEO_FIELDS, "limit": size, **({"after": after} if after else {})}, account)
            break
        except FacebookError as e:
            if isinstance(e, NeedsSignIn) or size <= 5 or not _too_much(e):
                raise
            size = max(5, size // 2)
    _page_sizes[account["account_id"]] = size
    return [video_of(v, reels) for v in d.get("data", []) if v.get("id")], _next(d)


def scheduled_ids(account: dict, token: str, after: str | None = None) -> tuple[list[str], str | None]:
    """One page of the Page's scheduled posts: the ids of their videos and reels (scheduled here or in Meta Business
    Suite). The videos list doesn't have them until they are posted."""
    d = _call("GET", f"{account['account_id']}/scheduled_posts", token, _app(),
              {"fields": "attachments{type,target{id}}", "limit": PAGE_SIZE, **({"after": after} if after else {})}, account)
    ids = []
    for post in d.get("data", []):
        for a in ((post.get("attachments") or {}).get("data") or []):
            vid = str((a.get("target") or {}).get("id") or "")
            if vid and str(a.get("type") or "").startswith("video") and vid not in ids:
                ids.append(vid)
    return ids, _next(d)


def videos_by_id(account: dict, token: str, ids: list[str], reels: set[str]) -> list[dict]:
    """Some videos by their ids (at most BY_ID), in the shape store.save_sync takes, read in one batch request (Meta
    dropped ?ids= in v26); one Meta can't read is left out."""
    app = _app()
    batch = [{"method": "GET", "relative_url": f"{i}?fields={SCHEDULED_FIELDS}"} for i in ids]
    try:
        with _http() as h:
            r = h.post(f"{GRAPH}/", params={"appsecret_proof": _proof(token, app)},
                       data={"batch": json.dumps(batch), "include_headers": "false"}, headers={"Authorization": f"Bearer {token}"})
    except httpx.TransportError as e:
        raise FacebookError("Couldn't reach Facebook. Check the internet connection, then try again.") from e
    try:
        answers = r.json()
    except ValueError:
        answers = None
    if r.status_code != 200 or not isinstance(answers, list):
        data = _json(r)
        if _code(data) in (190, 102, 463, 467) or r.status_code == 401:
            note = "Facebook ended this Page's sign-in (a changed password, a removed role or removed app access). Sign in again."
            store.set_account_status(account["id"], "expired", note)
            raise NeedsSignIn(note, r.status_code, _code(data))
        raise FacebookError(_message(data, "Facebook said no"), r.status_code, _code(data))
    out = []
    for a in answers:
        try:
            v = json.loads((a or {}).get("body") or "{}") if (a or {}).get("code") == 200 else None
        except ValueError:
            v = None
        if isinstance(v, dict) and v.get("id"):
            out.append(video_of(v, reels))
    return out


def _next(d: dict) -> str | None:
    paging = d.get("paging") or {}
    return (paging.get("cursors") or {}).get("after") if paging.get("next") else None


def _iso(value) -> str | None:
    """Facebook's time ("2026-12-17T18:00:04+0000" or seconds) as ISO UTC with Z, like YouTube's."""
    if value in (None, "", 0):
        return None
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            when = datetime.fromtimestamp(int(value), timezone.utc)
        else:
            text = str(value)
            if len(text) > 5 and text[-5] in "+-" and text[-4:].isdigit():
                text = f"{text[:-2]}:{text[-2:]}"
            when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _total(edge) -> int | None:
    n = ((edge or {}).get("summary") or {}).get("total_count")
    return n if isinstance(n, int) else None


def video_of(v: dict, reels: set[str]) -> dict:
    """One video as the videos table keeps it. States map onto YouTube's words so the same comparing works:
    published → public; not published → private; scheduled → private with publish_at; still uploading or processing →
    upload_status "uploaded"; failed → "failed" with Facebook's reason."""
    st = v.get("status") or {}
    phase = st.get("publishing_phase") or {}
    video_status = st.get("video_status")
    published = bool(v.get("published"))  # publish_status says "published" for "Only me" copies too: not on the Page
    scheduled = None if published else (_iso(v.get("scheduled_publish_time"))
                                        or (_iso(phase.get("publish_time")) if phase.get("publish_status") == "scheduled" else None))
    errors = [e.get("message") for k in ("uploading_phase", "processing_phase", "publishing_phase")
              for e in ((st.get(k) or {}).get("errors") or []) if isinstance(e, dict) and e.get("message")]
    if video_status in ("error", "upload_failed", "expired"):
        upload = "failed"
    elif video_status in ("processing", "uploading", "upload_complete"):
        upload = "uploaded"
    else:
        upload = "processed"
    text = (v.get("description") or "").strip()
    title = (v.get("title") or "").strip() or (text.splitlines()[0][:100].strip() if text else "") or None
    link = v.get("permalink_url") or ""
    thumbs = ((v.get("thumbnails") or {}).get("data")) or []
    pic = next((t.get("uri") for t in thumbs if t.get("is_preferred") and t.get("uri")), None) or v.get("picture")
    length = v.get("length")
    return {
        "id": str(v["id"]),
        "title": title,
        "description": text or None,
        "published_at": (_iso(phase.get("publish_time")) if published else None) or _iso(v.get("created_time")),
        "thumbnail": pic,
        "privacy": "public" if published else "private",
        "publish_at": scheduled,
        "upload_status": upload,
        "problem": errors[0] if errors else ("Facebook ended this video." if video_status == "expired" else None),
        "views": v.get("views") if isinstance(v.get("views"), int) else None,
        "likes": _total(v.get("likes")),
        "comments": _total(v.get("comments")),
        "duration": round(length, 2) if isinstance(length, (int, float)) else None,  # exact: finds the file it is
        "kind": "reel" if str(v["id"]) in reels or link.startswith("/reel/") or "/reel/" in link else "video",
        "url": f"https://www.facebook.com{link}" if link.startswith("/") else (link or None),
    }


# ---------- posting a reel ----------

def upload_reel(up: dict, account: dict, progress, cancel: threading.Event) -> str:
    """Send a queued upload to its Page as a reel and publish it: now (privacy "public"), at publish_at, or as a draft
    (privacy "draft"). Returns the reel's video id. An upload cut off before (its video id is in session_url) carries
    on from what Facebook already has. progress(bytes_sent) is called as it goes; cancel stops it (Canceled).
    A story (post_as "story") goes the same way to the Page's stories and is published at once (the queue holds a
    scheduled one until its time); it returns the story's post id."""
    story = up.get("post_as") == "story"
    edge = "video_stories" if story else "video_reels"
    app = _app()
    token = page_token(account)
    path = Path(up["file_path"])
    if not path.is_file():
        raise FacebookError("The video file isn't there any more. Put it back, or choose it again.")
    size = path.stat().st_size
    video_id, offset = up.get("session_url"), 0
    if video_id:
        offset = _sent_so_far(video_id, token, app, account, size)
        if offset is None:  # Facebook dropped it: start again
            video_id, offset = None, 0
    if not video_id:
        d = _call("POST", f"{account['account_id']}/{edge}", token, app, data={"upload_phase": "start"}, account=account)
        video_id = str(d.get("video_id") or "")
        if not video_id:
            raise FacebookError("Facebook didn't start the upload (no video id came back). Try again.")
        store.update_upload(up["id"], session_url=video_id)
    if offset < size:
        _send(video_id, token, path, offset, size, progress, cancel)
    progress(size)
    if cancel.is_set():
        raise Canceled()
    if story:
        d = _call("POST", f"{account['account_id']}/video_stories", token, app,
                  data={"upload_phase": "finish", "video_id": video_id}, account=account)
        if d.get("success") is False:
            raise FacebookError(f"Facebook didn't post the story ({d.get('message') or 'no reason given'}). A story "
                                f"takes a vertical video of {STORY_MIN} to {STORY_MAX} seconds.")
        return str(d.get("post_id") or video_id)
    form = {"upload_phase": "finish", "video_id": video_id, "description": up.get("description") or ""}
    if up.get("title"):
        form["title"] = up["title"]
    if up.get("ai_label"):
        form["is_ai_generated"] = "true"
    if up.get("publish_at"):
        form.update(video_state="SCHEDULED", scheduled_publish_time=str(int(up["publish_at"])))
    else:
        form["video_state"] = "DRAFT" if up.get("privacy") == "draft" else "PUBLISHED"
    d = _call("POST", f"{account['account_id']}/video_reels", token, app, data=form, account=account)
    if d.get("success") is False:
        raise FacebookError(f"Facebook didn't post the reel ({d.get('message') or 'no reason given'}).")
    return video_id


# ---------- posting a wide video ----------

PIECE_TRIES = 3    # a piece that didn't get through is sent again this often before the upload fails
PIECE_WAIT = 4     # seconds before the first of those, longer each time
PIECE_TIMEOUT = 300


def upload_video(up: dict, account: dict, progress, cancel: threading.Event) -> str:
    """Send a queued upload to its Page as a video (post_as "video": a wide one, any length) and publish it: now, at
    publish_at, or as a draft. Returns the video's id.

    Facebook says which piece it wants next (upload_phase start, then transfer until none is left), and "finish"
    publishes it. What is done so far is kept in session_url as JSON {video, session, start, end, size, asked}, so one
    cut off carries on. The video has its id from the start: when the answer to "finish" is lost, that id says whether
    it is up, and it is never sent a second time by itself."""
    app, token, page = _app(), page_token(account), account["account_id"]
    path = Path(up["file_path"])
    if not path.is_file():
        raise FacebookError("The video file isn't there any more. Put it back, or choose it again.")
    size = path.stat().st_size
    try:
        state = json.loads(up.get("session_url") or "{}")
    except ValueError:
        state = {}

    def keep() -> None:
        store.update_upload(up["id"], session_url=json.dumps(state))

    def start() -> None:
        d = _call("POST", f"{page}/videos", token, app, account=account,
                  data={"upload_phase": "start", "file_size": str(size)})
        piece = _piece(d)
        if not d.get("upload_session_id") or not d.get("video_id") or not piece:
            raise FacebookError("Facebook didn't start the upload (no video id came back). Try again.")
        state.clear()
        state.update(video=str(d["video_id"]), session=str(d["upload_session_id"]), start=piece[0], end=piece[1], size=size)
        keep()

    before = bool(state.get("asked"))  # it was asked to publish, and the answer never came
    if before and _is_up(up, account, state["video"]):
        return state["video"]
    again = not before and bool(state.get("session")) and state.get("size") == size
    if not before and not again:
        start()
    tries = 0
    with path.open("rb") as f:
        while state["start"] < state["end"]:
            if cancel.is_set():
                raise Canceled()
            f.seek(state["start"])
            try:
                d = _call("POST", f"{page}/videos", token, app, account=account, timeout=PIECE_TIMEOUT,
                          data={"upload_phase": "transfer", "upload_session_id": state["session"], "start_offset": str(state["start"])},
                          files={"video_file_chunk": (path.name, f.read(state["end"] - state["start"]), "application/octet-stream")})
                piece = _piece(d)
                if not piece:
                    raise FacebookError("Facebook didn't say which part of the video comes next. Try again.", 200)
                tries = 0 if piece[0] > state["start"] else tries + 1
            except NeedsSignIn:
                raise
            except FacebookError as e:
                tries += 1
                piece = _piece((e.data.get("error") or {}).get("error_data"))  # it has another part already: go on from there
                if not piece and passing(e) and e.code not in RATE_LIMIT:
                    if tries > PIECE_TRIES:
                        raise FacebookError("The upload was cut off (the internet dropped?). Try again: it carries on "
                                            "where it stopped.", e.status, e.code) from e
                    cancel.wait(PIECE_WAIT * tries)
                    continue
                if not piece and again and not passing(e):  # Facebook forgot the earlier upload: start over, once
                    again = False
                    start()
                    continue
                if not piece:
                    raise
            if tries > PIECE_TRIES:
                raise FacebookError("Facebook keeps asking for the same part of the video. Try again.")
            state.update(start=piece[0], end=piece[1])
            keep()
            progress(min(state["start"], size))
    progress(size)
    if cancel.is_set():
        raise Canceled()
    form = {"upload_phase": "finish", "upload_session_id": state["session"], "description": up.get("description") or ""}
    if up.get("title"):
        form["title"] = up["title"]
    if up.get("publish_at"):
        form.update(published="false", unpublished_content_type="SCHEDULED", scheduled_publish_time=str(int(up["publish_at"])))
    elif up.get("privacy") == "draft":
        form.update(published="false", unpublished_content_type="DRAFT")
    state["asked"] = True
    keep()
    try:
        d = _call("POST", f"{page}/videos", token, app, data=form, account=account)
        if d.get("success") is False:
            raise FacebookError(f"Facebook didn't post the video ({d.get('message') or 'no reason given'}).", 200)
    except NeedsSignIn:
        raise
    except FacebookError as e:
        if passing(e):
            try:
                if _is_up(up, account, state["video"]):
                    return state["video"]
            except FacebookError:
                pass
            raise FacebookError("The whole video is on Facebook, but Facebook didn't answer when asked to post it. Press Try "
                                "again: it looks for the video first, so it isn't posted twice.", e.status, e.code) from e
        store.update_upload(up["id"], session_url=None)  # Try again starts over
        if before:
            raise FacebookError(f"{e.message} It may be on the Page already. Look there first; if it isn't, press Try again.",
                                e.status, e.code) from e
        raise
    return state["video"]


def _piece(d) -> tuple[int, int] | None:
    """The part of the file Facebook wants next (from, to); the same number twice: it has everything."""
    if isinstance(d, str):
        try:
            d = json.loads(d)
        except ValueError:
            return None
    try:
        return int(d["start_offset"]), int(d["end_offset"])
    except (KeyError, TypeError, ValueError):
        return None


def _is_up(up: dict, account: dict, video_id: str) -> bool:
    """Whether a video whose last answer got lost was published, scheduled or kept as a draft after all."""
    try:
        v = _call("GET", video_id, page_token(account), _app(), {"fields": "published,scheduled_publish_time,status"}, account)
    except NeedsSignIn:
        raise
    except FacebookError as e:
        if passing(e):
            raise
        return False
    if (v.get("status") or {}).get("video_status") not in ("processing", "ready"):
        return False
    return bool(v.get("published") or (v.get("scheduled_publish_time") if up.get("publish_at") else up.get("privacy") == "draft"))


# ---------- changing a scheduled time ----------

READ_BACK = (0, 2, 4)  # seconds before each look at whether the new time is there


class NotScheduled(FacebookError):
    """The reel was posted, canceled or deleted meanwhile."""


def suite_edit_url(page_id: str, video_id: str) -> str:
    """One scheduled reel, open for editing in Meta Business Suite."""
    return ("https://business.facebook.com/latest/edit_composer/?"
            + urlencode({"entry_point": "biz_web_scheduled_posts", "profile_id": page_id, "video_id": video_id}))


def _look(account: dict, video_id: str) -> dict:
    return video_of(_call("GET", video_id, page_token(account), _app(), {"fields": SCHEDULED_FIELDS}, account), set())


def _scheduled_post(account: dict, video_id: str) -> str | None:
    """The id of the scheduled Page post that holds this video."""
    token, after = page_token(account), None
    for _ in range(20):
        d = _call("GET", f"{account['account_id']}/scheduled_posts", token, _app(),
                  {"fields": "id,attachments{type,target{id}}", "limit": PAGE_SIZE, **({"after": after} if after else {})}, account)
        for post in d.get("data", []):
            for a in ((post.get("attachments") or {}).get("data") or []):
                if str((a.get("target") or {}).get("id") or "") == video_id:
                    return post.get("id")
        after = _next(d)
        if not after:
            return None
    return None


def reschedule(account: dict, video_id: str, at: float) -> tuple[str, bool]:
    """Move a scheduled reel to a new time, on Facebook itself. Only the time is sent, so its text, cover and the rest
    stay. The video is asked first, then its Page post: Meta's API takes the time on both, but its guides don't say which
    one it lets an app change for a reel (nor one scheduled in Business Suite). Read back afterwards. -> (the time as
    ISO, whether Facebook shows it already)."""
    try:
        now = _look(account, video_id)
    except FacebookError as e:
        if e.code == 100:
            raise NotScheduled("This reel isn't on Facebook any more. Sync to see the Page as it is now.", e.status, e.code) from e
        raise
    if now["privacy"] == "public" or not now["publish_at"]:
        raise NotScheduled("This reel isn't scheduled any more (it may be posted already). Sync to see it as it is now.")
    iso = _iso(int(at))
    if now["publish_at"] == iso:
        return iso, True
    refused, taken = None, False
    for find in (lambda: video_id, lambda: _scheduled_post(account, video_id)):
        target = find()
        if not target:
            continue
        try:
            d = _call("POST", target, page_token(account), _app(), account=account,
                      data={"scheduled_publish_time": str(int(at))})
        except FacebookError as e:
            if isinstance(e, NeedsSignIn) or passing(e):
                raise
            refused = refused or e
            continue
        if d.get("success") is False:
            continue
        taken = True
        for wait in READ_BACK:
            time.sleep(wait)
            seen = _look(account, video_id)
            if seen["publish_at"] == iso:
                return iso, True
            if seen["privacy"] == "public":
                raise NotScheduled("Facebook posted this reel while its time was being changed. Check it on the Page.")
    if taken:
        return iso, False
    why = refused.message if refused else "Facebook didn't take the new time (no reason given)."
    raise FacebookError(f"{why} Its time hasn't changed.", refused.status if refused else 0, refused.code if refused else None)


# ---------- a reel's cover ----------

def cover_state(account: dict, video_id: str) -> str:
    """Whether a sent reel can take its cover yet: processing | ready | failed."""
    st = _call("GET", video_id, page_token(account), _app(), {"fields": "status"}, account).get("status") or {}
    state = st.get("video_status")
    if state in ("error", "upload_failed", "expired"):
        return "failed"
    return "processing" if state in ("processing", "uploading", "upload_complete") else "ready"


def set_cover(account: dict, video_id: str, path: Path) -> None:
    """Give a reel (posted, scheduled or a draft) its own cover: a JPEG or PNG of up to 10 MB, the video's shape."""
    data = path.read_bytes()
    png = data[:4] == b"\x89PNG"
    try:
        d = _call("POST", f"{video_id}/thumbnails", page_token(account), _app(), account=account,
                  data={"is_preferred": "true"},
                  files={"source": ("cover.png" if png else "cover.jpg", data, "image/png" if png else "image/jpeg")})
    except NeedsSignIn:
        raise
    except FacebookError as e:
        if e.code == 10 or 200 <= (e.code or 0) < 300:  # Meta lists more permissions for covers than for posting
            raise FacebookError(f"{e.message} The reel itself is fine: this sign-in may post reels but not set covers. "
                                "Set the cover in Meta Business Suite.", e.status, e.code) from e
        raise
    if d.get("success") is False:
        raise FacebookError("Facebook didn't take the cover (no reason given).")


ALIKE = 15  # of 255: how far apart two pictures may be, made tiny and grey, and still be the same one


def cover_shown(account: dict, video_id: str, path: Path) -> bool | None:
    """Whether the reel still shows this cover: Facebook can put a frame of the video in its place minutes after taking
    it. None: can't tell."""
    d = _call("GET", video_id, page_token(account), _app(), {"fields": "thumbnails.limit(50){is_preferred,uri}"}, account)
    uri = next((t.get("uri") for t in (d.get("thumbnails") or {}).get("data") or [] if t.get("is_preferred")), None)
    if not uri:
        return None
    try:
        with _http() as h:
            r = h.get(uri)
        a, b = _tiny(r.content if r.status_code == 200 else b""), _tiny(path.read_bytes())
    except (httpx.HTTPError, OSError, subprocess.SubprocessError):
        return None
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a) < ALIKE if a and b else None


def _tiny(data: bytes) -> bytes:
    """A picture as 16 x 16 greys; empty when it isn't one."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-frames:v", "1", "-vf", "scale=16:16:flags=area,format=gray",
                          "-f", "rawvideo", "-"], input=data, capture_output=True, timeout=30).stdout
    return out if len(out) == 256 else b""


def passing(e: FacebookError) -> bool:
    """An error that goes away by itself: offline, Meta's own trouble, or too many calls."""
    return not isinstance(e, NeedsSignIn) and (not e.status or e.status >= 500 or e.code in RATE_LIMIT)


def _sent_so_far(video_id: str, token: str, app: dict, account: dict, size: int) -> int | None:
    """How many bytes of an earlier, cut-off upload Facebook has; None when it no longer has that upload."""
    try:
        st = (_call("GET", video_id, token, app, {"fields": "status"}, account=account).get("status") or {})
    except NeedsSignIn:
        raise
    except FacebookError as e:
        if not e.status:  # offline: let the queue try again later rather than start over
            raise
        return None
    if st.get("video_status") in ("error", "expired", "upload_failed"):
        return None
    phase = st.get("uploading_phase") or {}
    if phase.get("status") in ("complete", "completed"):
        return size
    sent = phase.get("bytes_transferred", phase.get("bytes_transfered"))  # Meta's docs spell it both ways
    return int(sent) if isinstance(sent, (int, float)) and 0 <= sent <= size else 0


OUT_OF_TIME = "Request processing failed"


class OutOfTime(FacebookError):
    """Instagram got the whole file but didn't finish processing it inside the upload request (about half a minute, then
    it answers OUT_OF_TIME). Its container may still finish by itself."""


def _send(video_id: str, token: str, path: Path, offset: int, size: int, progress, cancel: threading.Event,
          url: str | None = None) -> None:
    """Send the file (from offset) to rupload.facebook.com: a Page reel's video id, or an Instagram container's url."""
    def body():
        sent = offset
        with path.open("rb") as f:
            f.seek(offset)
            while chunk := f.read(CHUNK):
                if cancel.is_set():
                    raise Canceled()
                yield chunk
                sent += len(chunk)
                progress(sent)

    try:
        with httpx.Client(transport=transport, timeout=httpx.Timeout(120, connect=20)) as h:
            r = h.post(url or f"{RUPLOAD}/{video_id}", content=body(),
                       headers={"Authorization": f"OAuth {token}", "offset": str(offset), "file_size": str(size),
                                "Content-Type": "application/octet-stream", "Content-Length": str(size - offset)})
    except httpx.TransportError as e:
        raise FacebookError("The upload was cut off (the internet dropped?). Try again: it carries on where it stopped.") from e
    data = _json(r)
    if r.status_code != 200 or data.get("success") is False:
        kind = OutOfTime if url and _upload_reason(data) == OUT_OF_TIME else FacebookError
        raise kind(_message(data, f"{'Instagram' if url else 'Facebook'} didn't take the file"), r.status_code, _code(data))


def posted_today(account_pk: int, now: float | None = None, stories: bool = False) -> int:
    """Reels this app published, or has waiting to publish, on a Page in the last 24 hours (Meta allows 30; wide videos
    aren't reels). With stories, its stories are counted too (Instagram's limit counts every post)."""
    since = (now or time.time()) - 86400
    return sum(1 for u in store.all_uploads() if u["account_id"] == account_pk and u.get("post_as") != "video"
               and (stories or u.get("post_as") != "story")
               and (u["status"] in ("queued", "uploading") or (u["status"] == "done" and (u["finished_at"] or 0) > since)))


def refresh_page(account: dict) -> dict:
    """Read the Page again (name, picture, followers) and save it."""
    data = _call("GET", account["account_id"], page_token(account), _app(),
                 {"fields": PAGE_FIELDS.replace(",tasks,access_token", "")}, account)
    info = _page_info(data)
    store.save_account(PLATFORM, info)
    return store.get_account(account["id"])


def disconnect(account: dict) -> None:
    """Forget the Page's token. When it was the last Page that person connected, also tell Facebook to remove the app's
    access for them (with the app's own token, so it works even after the user token ran out)."""
    saved = keychain.get(_token_key(account["account_id"])) or {}
    keychain.delete(_token_key(account["account_id"]))
    store.set_account_status(account["id"], "disconnected")
    for ig in store.accounts("instagram"):  # it posted through this Page's sign-in
        if ig.get("link_id") == account["id"]:
            store.set_account_status(ig["id"], "disconnected")
    user_id = saved.get("user_id")
    if not user_id:
        return
    others = [a for a in store.accounts(PLATFORM) if a["status"] != "disconnected"
              and (keychain.get(_token_key(a["account_id"])) or {}).get("user_id") == user_id]
    if others:
        return
    try:
        app = _app()
        _call("DELETE", f"{user_id}/permissions", f"{app['app_id']}|{app['app_secret']}", app)
    except FacebookError as e:
        log.warning("could not tell Facebook to remove the app's access (%s); forgotten here anyway", e.message)


# ---------- helpers ----------

def _code(data: dict) -> int | None:
    err = data.get("error")
    return err.get("code") if isinstance(err, dict) and isinstance(err.get("code"), int) else None


def _message(data: dict, lead: str) -> str:
    err = data.get("error") if isinstance(data.get("error"), dict) else {}
    msg = err.get("error_user_msg") or err.get("message") or _upload_reason(data)
    if "redirect_uri" in msg:
        return (f"{lead}: Facebook doesn't allow this app's return address. In your Meta app, Facebook Login → "
                "Settings → Valid OAuth Redirect URIs, add the address shown in Settings here, then try again.")
    return f"{lead} ({msg or 'no reason given'})."


def _upload_reason(data: dict) -> str:
    """Why rupload.facebook.com refused a file: it answers {"debug_info": {"type", "message"}}, and the message is
    often JSON again, with the real one inside."""
    info = data.get("debug_info")
    if not isinstance(info, dict):
        return ""
    msg = str(info.get("message") or "")
    try:
        inner = json.loads(msg)
    except ValueError:
        inner = None
    if isinstance(inner, dict):
        err = inner.get("error")
        msg = str((err.get("error_user_msg") or err.get("message") if isinstance(err, dict) else err) or inner.get("message") or "")
    return (msg or str(info.get("type") or "")).strip().rstrip(".")[:300]


def _json(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
