"""YouTube through the official YouTube Data API v3: sign in, read the channel, upload videos.

Sign-in is Google's flow for desktop apps: the user makes an OAuth client of type "Desktop app" in their own Google
Cloud project and drops its JSON file in the page; "Connect" opens Google in the system browser (Google refuses
sign-in inside embedded web views), and Google sends the browser back to this app on 127.0.0.1 with a one-time
code, checked with PKCE and a random state. The refresh token is kept in the Keychain (keychain.py); access tokens
live in memory only. No secret is ever logged, stored in a database or returned to the page.

Uploads use YouTube's resumable upload: the platform's address for the unfinished upload is saved, the file goes up
in 8 MiB pieces, and after a lost connection or a restart the upload carries on from what YouTube says it has.

Google's rules (worth knowing, shown on the page too):
- uploads through an API project that has not passed Google's audit are locked to private;
- a consent screen left in "Testing" makes the sign-in expire after 7 days ("In production" doesn't);
- the default quota allows about 100 uploads a day.
"""

import base64
import hashlib
import json
import logging
import mimetypes
import re
import secrets
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import httpx

from . import keychain, store

log = logging.getLogger("platforms.youtube")

PLATFORM = "youtube"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
THUMBNAIL_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
SCOPES = ("https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly")
# also asked for, not required: changing a video (only its scheduled time, from Platforms). Without it the app can
# still upload and read; a scheduled time is then changed in YouTube Studio.
EDIT_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
EDIT_SCOPES = {EDIT_SCOPE, "https://www.googleapis.com/auth/youtube"}
# also asked for, not required: the email of the Google account that signs in, shown next to its channel
IDENTITY_SCOPES = ("openid", "email")
CLIENT_KEY = "youtube-client"
CALLBACK_PATH = "/api/platforms/youtube/callback"
EXPECTED_KEY = "youtube_expected"

CHUNK = 8 * 1024 * 1024  # a multiple of 256 KiB, as YouTube requires
SIGN_IN_TTL = 15 * 60
RETRY_DELAYS = (2, 5, 15, 30, 60)
TITLE_MAX = 100
DESCRIPTION_MAX = 5000
TAGS_MAX = 500
PRIVACY = ("private", "unlisted", "public")

# Tests swap this for an httpx.MockTransport so nothing reaches Google.
transport: httpx.BaseTransport | None = None

_lock = threading.Lock()
_pending: dict[str, dict] = {}  # state -> {verifier, redirect, at}
_tokens: dict[str, tuple[str, float]] = {}  # channel id -> (access token, expires at)


class YouTubeError(Exception):
    def __init__(self, message: str, status: int = 0, reason: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.reason = reason


class NeedsSignIn(YouTubeError):
    """The saved sign-in no longer works (revoked, expired after 7 days in Testing, …)."""


class Canceled(Exception):
    pass


def _http() -> httpx.Client:
    return httpx.Client(transport=transport, timeout=httpx.Timeout(120, connect=20), follow_redirects=False)


# ---------- the OAuth client ----------

def save_client(raw: str | bytes) -> dict:
    """Check and keep the client JSON downloaded from Google Cloud (Credentials → OAuth client → Desktop app)."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as e:
        raise YouTubeError("That isn't the JSON file Google gives you for an OAuth client.") from e
    if not isinstance(data, dict):
        raise YouTubeError("That isn't the JSON file Google gives you for an OAuth client.")
    if "web" in data and "installed" not in data:
        raise YouTubeError("This client is a \"Web application\". Make one of type \"Desktop app\" instead: "
                           "Google lets only that type sign in to an app on this Mac.")
    inst = data.get("installed")
    if not isinstance(inst, dict) or not inst.get("client_id") or not inst.get("client_secret"):
        raise YouTubeError("The file has no Desktop app client in it. Download it again from Google Cloud: "
                           "Credentials → your OAuth client → Download JSON.")
    if not str(inst["client_id"]).endswith(".apps.googleusercontent.com"):
        raise YouTubeError("The client id in that file doesn't look like a Google one.")
    keychain.put(CLIENT_KEY, {"client_id": inst["client_id"], "client_secret": inst["client_secret"],
                              "project_id": inst.get("project_id") or ""})
    return client_info()


def _client() -> dict:
    c = keychain.get(CLIENT_KEY)
    if not c:
        raise YouTubeError("Add your Google OAuth client first (step 1 on this page).")
    return c


def client_info() -> dict | None:
    """What the page may know about the client: never the secret, only which project it is."""
    c = keychain.get(CLIENT_KEY)
    if not c:
        return None
    return {"project_id": c.get("project_id") or "", "client_hint": c["client_id"].split("-")[0]}


def delete_client() -> None:
    keychain.delete(CLIENT_KEY)


# ---------- which channel the user means ----------

HANDLE = re.compile(r"^@[\w.\-·]{3,100}$", re.UNICODE)
CHANNEL_ID = re.compile(r"^UC[\w-]{22}$")


def parse_channel_address(text: str) -> str:
    """'https://www.youtube.com/@name', '@name', 'youtube.com/channel/UC…' or 'UC…' -> '@name' or 'UC…'."""
    s = (text or "").strip()
    m = re.search(r"youtube\.com/(@[^/?#\s]+)", s, re.IGNORECASE) or re.search(r"youtube\.com/channel/(UC[\w-]{22})", s)
    if m:
        s = m.group(1)
    if not s.startswith("@") and not CHANNEL_ID.match(s) and re.fullmatch(r"[\w.\-·]{3,100}", s, re.UNICODE):
        s = "@" + s
    if HANDLE.match(s) or CHANNEL_ID.match(s):
        return s
    raise YouTubeError("Paste the channel's address, like https://www.youtube.com/@yourchannel")


def expected() -> str | None:
    return store.get_setting(EXPECTED_KEY)


def matches(account: dict, want: str | None) -> bool | None:
    """True/False when the user said which channel they mean, None when they didn't."""
    if not want:
        return None
    if want.startswith("UC"):
        return account.get("account_id") == want
    return (account.get("handle") or "").lower() == want.lower()


# ---------- sign in ----------

def start_sign_in(redirect_uri: str) -> str:
    """The Google address to open in the browser."""
    c = _client()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    now = time.time()
    with _lock:
        for k in [k for k, v in _pending.items() if now - v["at"] > SIGN_IN_TTL]:
            del _pending[k]
        _pending[state] = {"verifier": verifier, "redirect": redirect_uri, "at": now}
    params = {
        "client_id": c["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES + (EDIT_SCOPE,) + IDENTITY_SCOPES),
        "access_type": "offline",
        "prompt": "consent select_account",
        "include_granted_scopes": "true",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def finish_sign_in(state: str, code: str) -> dict:
    """Swap the one-time code for tokens, find the channel and keep its refresh token. Returns the account."""
    with _lock:
        pending = _pending.pop(state or "", None)
    if not pending or time.time() - pending["at"] > SIGN_IN_TTL:
        raise YouTubeError("This sign-in link is old or wasn't started here. Press Connect again on the Platforms page.")
    if not code:
        raise YouTubeError("Google didn't send a sign-in code. Press Connect again.")
    c = _client()
    with _http() as h:
        r = h.post(TOKEN_URL, data={
            "code": code, "client_id": c["client_id"], "client_secret": c["client_secret"],
            "redirect_uri": pending["redirect"], "grant_type": "authorization_code", "code_verifier": pending["verifier"],
        })
    tok = _json(r)
    if r.status_code != 200 or "access_token" not in tok:
        raise YouTubeError(_oauth_message(tok, "Google refused the sign-in"), r.status_code, str(tok.get("error", "")))
    granted = set((tok.get("scope") or "").split())
    if not set(SCOPES) <= granted:
        raise YouTubeError("Google wasn't allowed to let this app upload and read your channel. Press Connect again "
                           "and tick both boxes on Google's page.")
    if not tok.get("refresh_token"):
        raise YouTubeError("Google didn't give a lasting sign-in. Remove this app's access at "
                           "myaccount.google.com/permissions, then press Connect again.")
    info = fetch_channel(tok["access_token"])
    info["email"] = _signed_in_email(tok.get("id_token"))
    keychain.put(_token_key(info["account_id"]), {"refresh_token": tok["refresh_token"]})
    with _lock:
        _tokens[info["account_id"]] = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)) - 60)
    pk = store.save_account(PLATFORM, info)
    # Google sends refresh_token_expires_in only for sign-ins that end on a date (apps in "Testing": 7 days)
    lasts = tok.get("refresh_token_expires_in")
    store.set_sign_in(pk, time.time() + float(lasts) if isinstance(lasts, (int, float)) and lasts > 0 else None,
                      can_edit=bool(EDIT_SCOPES & granted))
    return store.get_account(pk)


def _signed_in_email(id_token: str | None) -> str | None:
    """The Google account's email from the ID token. It came straight from Google's token endpoint over HTTPS, so
    (as Google's docs say) its signature doesn't need checking here."""
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (AttributeError, IndexError, ValueError):
        return None
    email = claims.get("email")
    return email if isinstance(email, str) and "@" in email else None


def _token_key(channel_id: str) -> str:
    return f"youtube-token-{channel_id}"


def access_token(account: dict, force: bool = False) -> str:
    cid = account["account_id"]
    with _lock:
        cached = _tokens.get(cid)
    if cached and not force and cached[1] > time.time():
        return cached[0]
    saved = keychain.get(_token_key(cid))
    if not saved:
        store.set_account_status(account["id"], "expired", "Sign in again: the saved login is missing.")
        raise NeedsSignIn("Sign in to YouTube again: the saved login is missing.")
    c = _client()
    with _http() as h:
        r = h.post(TOKEN_URL, data={"client_id": c["client_id"], "client_secret": c["client_secret"],
                                    "refresh_token": saved["refresh_token"], "grant_type": "refresh_token"})
    tok = _json(r)
    if r.status_code != 200 or "access_token" not in tok:
        if tok.get("error") in ("invalid_grant", "unauthorized_client", "invalid_client"):
            note = ("Google ended the sign-in. If the consent screen is still in \"Testing\", sign-ins last only 7 days: "
                    "set it to \"In production\", then connect again.")
            store.set_account_status(account["id"], "expired", note)
            raise NeedsSignIn(note, r.status_code, str(tok.get("error")))
        raise YouTubeError(_oauth_message(tok, "Google didn't renew the sign-in"), r.status_code)
    with _lock:
        _tokens[cid] = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)) - 60)
    return tok["access_token"]


def disconnect(account: dict) -> None:
    """Tell Google to end this app's access, forget the login, keep the upload history."""
    saved = keychain.get(_token_key(account["account_id"]))
    if saved:
        try:
            with _http() as h:
                h.post(REVOKE_URL, data={"token": saved["refresh_token"]})
        except httpx.HTTPError:
            log.warning("could not reach Google to end the YouTube access; forgetting it here anyway")
    keychain.delete(_token_key(account["account_id"]))
    with _lock:
        _tokens.pop(account["account_id"], None)
    store.set_account_status(account["id"], "disconnected")


# ---------- reading ----------

def _get(account: dict, path: str, params: dict) -> dict:
    for attempt in (0, 1):
        try:
            token = access_token(account, force=attempt == 1)
            with _http() as h:
                r = h.get(f"{API}/{path}", params=params, headers={"Authorization": f"Bearer {token}"})
        except httpx.TransportError as e:
            raise YouTubeError("Couldn't reach YouTube. Check the internet connection, then try again.", 0,
                               "offline") from e
        if r.status_code == 401 and attempt == 0:
            continue
        data = _json(r)
        if r.status_code != 200:
            raise _api_error(r.status_code, data)
        return data
    raise YouTubeError("YouTube didn't accept the sign-in.", 401)


def _channel_info(item: dict) -> dict:
    sn, st, cd = item.get("snippet", {}), item.get("statistics", {}), item.get("contentDetails", {})
    thumbs = sn.get("thumbnails") or {}
    thumb = (thumbs.get("medium") or thumbs.get("high") or thumbs.get("default") or {}).get("url")
    handle = sn.get("customUrl") or ""
    if handle and not handle.startswith("@"):
        handle = "@" + handle
    return {
        "account_id": item["id"],
        "handle": handle or None,
        "title": sn.get("title"),
        "thumbnail": thumb,
        "followers": None if st.get("hiddenSubscriberCount") else _int(st.get("subscriberCount")),
        "video_count": _int(st.get("videoCount")),
        "views": _int(st.get("viewCount")),
        "uploads_list": (cd.get("relatedPlaylists") or {}).get("uploads"),
    }


def fetch_channel(token: str) -> dict:
    with _http() as h:
        r = h.get(f"{API}/channels", params={"part": "snippet,statistics,contentDetails", "mine": "true"},
                  headers={"Authorization": f"Bearer {token}"})
    data = _json(r)
    if r.status_code != 200:
        raise _api_error(r.status_code, data)
    items = data.get("items") or []
    if not items:
        raise YouTubeError("This Google account has no YouTube channel. Press Connect again and choose the account "
                           "(or brand account) that owns the channel.")
    return _channel_info(items[0])


def channel_info(account: dict) -> dict | None:
    """The channel as it is on YouTube now, or None when YouTube doesn't have it (closed or suspended)."""
    data = _get(account, "channels", {"part": "snippet,statistics,contentDetails", "id": account["account_id"]})
    items = data.get("items") or []
    return _channel_info(items[0]) if items else None


def refresh_channel(account: dict) -> dict:
    if info := channel_info(account):
        store.save_account(PLATFORM, info)
    return store.get_account(account["id"])


def lookup_channel(account: dict, address: str) -> dict | None:
    """A channel's public details (@handle or UC… id), read with any connected channel's sign-in. None if not found."""
    params = {"part": "snippet,statistics"}
    if address.startswith("UC"):
        params["id"] = address
    else:
        params["forHandle"] = address
    items = _get(account, "channels", params).get("items") or []
    if not items:
        return None
    info = _channel_info(items[0])
    info.pop("uploads_list", None)
    info["url"] = f"https://www.youtube.com/{info['handle'] or 'channel/' + info['account_id']}"
    return info


def recent_videos(account: dict, limit: int = 12) -> list[dict]:
    if not account.get("uploads_list"):
        return []
    pl = _get(account, "playlistItems", {"part": "contentDetails", "playlistId": account["uploads_list"],
                                         "maxResults": max(1, min(limit, 50))})
    ids = [it["contentDetails"]["videoId"] for it in pl.get("items") or [] if it.get("contentDetails", {}).get("videoId")]
    if not ids:
        return []
    order = {vid: i for i, vid in enumerate(ids)}
    return sorted(videos(account, ids), key=lambda v: order.get(v["id"], 0))


PAGE = 50  # the most YouTube returns (and takes) at once


def uploads_page(account: dict, uploads_list: str, page: str | None = None) -> tuple[list[str], str | None, int | None]:
    """One page of the channel's uploads, newest first: (video ids, the next page's token, how many there are).
    A channel that never had a video has no such playlist (404): no videos."""
    params = {"part": "contentDetails", "playlistId": uploads_list, "maxResults": PAGE}
    if page:
        params["pageToken"] = page
    try:
        data = _get(account, "playlistItems", params)
    except YouTubeError as e:
        if e.status == 404:
            return [], None, 0
        raise
    ids = [vid for it in data.get("items") or [] if (vid := (it.get("contentDetails") or {}).get("videoId"))]
    return ids, data.get("nextPageToken"), _int((data.get("pageInfo") or {}).get("totalResults"))


def videos(account: dict, ids: list[str]) -> list[dict]:
    """Up to 50 videos as they are on YouTube now. The channel's own private videos are included; ones that were
    deleted are simply missing from the answer."""
    data = _get(account, "videos", {"part": "snippet,status,statistics,contentDetails", "id": ",".join(ids[:PAGE])})
    return [_video_info(v) for v in data.get("items") or []]


def _picture(sn: dict) -> str | None:
    thumbs = sn.get("thumbnails") or {}
    return (thumbs.get("medium") or thumbs.get("high") or thumbs.get("default") or {}).get("url")


def playlists_page(account: dict, page: str | None = None) -> tuple[list[dict], str | None]:
    """One page of the playlists made on this channel, private ones too: (playlists, the next page's token)."""
    params = {"part": "snippet,status,contentDetails", "mine": "true", "maxResults": PAGE}
    if page:
        params["pageToken"] = page
    data = _get(account, "playlists", params)
    out = []
    for p in data.get("items") or []:
        sn = p.get("snippet") or {}
        out.append({"id": p["id"], "title": sn.get("title"), "description": sn.get("description"),
                    "thumbnail": _picture(sn), "published_at": sn.get("publishedAt"),
                    "privacy": (p.get("status") or {}).get("privacyStatus"),
                    "count": _int((p.get("contentDetails") or {}).get("itemCount"))})
    return out, data.get("nextPageToken")


def playlist_items(account: dict, playlist_id: str, page: str | None = None) -> tuple[list[dict], str | None]:
    """One page of a playlist's videos in its order: (videos, the next page's token). They may be other channels'."""
    params = {"part": "snippet,contentDetails", "playlistId": playlist_id, "maxResults": PAGE}
    if page:
        params["pageToken"] = page
    try:
        data = _get(account, "playlistItems", params)
    except YouTubeError as e:
        if e.status == 404:  # deleted since the list of playlists was read
            return [], None
        raise
    out = []
    for it in data.get("items") or []:
        sn = it.get("snippet") or {}
        if vid := (it.get("contentDetails") or {}).get("videoId"):
            out.append({"id": vid, "title": sn.get("title"), "thumbnail": _picture(sn),
                        "channel": sn.get("videoOwnerChannelTitle")})
    return out, data.get("nextPageToken")


def _video_info(v: dict) -> dict:
    sn, st, stats = v.get("snippet", {}), v.get("status", {}), v.get("statistics", {})
    return {
        "id": v["id"],
        "title": sn.get("title"),
        "published_at": sn.get("publishedAt"),
        "thumbnail": _picture(sn),
        "privacy": st.get("privacyStatus"),
        "publish_at": st.get("publishAt"),  # only while a private video is scheduled to go public
        "upload_status": st.get("uploadStatus"),  # uploaded (still processing) | processed | failed | rejected | deleted
        "problem": st.get("rejectionReason") or st.get("failureReason"),
        "views": _int(stats.get("viewCount")),
        "likes": _int(stats.get("likeCount")),
        "comments": _int(stats.get("commentCount")),
        "duration": _seconds(v.get("contentDetails", {}).get("duration")),
        "url": f"https://www.youtube.com/watch?v={v['id']}",
    }


def _seconds(iso: str | None) -> int | None:
    """'PT1M5S' -> 65. None while YouTube doesn't know the length yet ('P0D')."""
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", iso or "")
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s or None


def trending(account: dict, query: str, days: float = 7, limit: int = 12, lang: str | None = None,
             region: str | None = None) -> list[dict]:
    """The most-viewed short videos (under 4 minutes) matching `query` published in the last `days` days, read with
    this channel's sign-in; `lang` (e.g. "en") favours videos in that language and `region` (e.g. "US") results for
    viewers in that country. A search costs 100 of the project's 10,000 daily quota units, so callers cache it."""
    after = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))
    params = {"part": "snippet", "q": query, "type": "video", "videoDuration": "short", "order": "viewCount",
              "publishedAfter": after, "maxResults": max(1, min(limit, 50)), "safeSearch": "strict"}
    if lang:
        params["relevanceLanguage"] = lang
    if region:
        params["regionCode"] = region
    found = _get(account, "search", params)
    ids = [it["id"]["videoId"] for it in found.get("items") or [] if it.get("id", {}).get("videoId")]
    if not ids:
        return []
    data = _get(account, "videos", {"part": "snippet,statistics", "id": ",".join(ids)})
    out = []
    for v in data.get("items") or []:
        sn, stats = v.get("snippet", {}), v.get("statistics", {})
        thumbs = sn.get("thumbnails") or {}
        out.append({
            "id": v["id"],
            "title": sn.get("title"),
            "channel": sn.get("channelTitle"),
            "published_at": sn.get("publishedAt"),
            "thumbnail": (thumbs.get("medium") or thumbs.get("high") or thumbs.get("default") or {}).get("url"),
            "views": _int(stats.get("viewCount")),
            "likes": _int(stats.get("likeCount")),
            "tags": (sn.get("tags") or [])[:12],
            "url": f"https://www.youtube.com/shorts/{v['id']}",
        })
    return sorted(out, key=lambda v: -(v["views"] or 0))


# ---------- uploading ----------

def clean_details(body: dict) -> dict:
    """Check a video's title, description, tags and privacy the way YouTube will."""
    title = re.sub(r"\s+", " ", str(body.get("title") or "")).strip()
    if not title:
        raise YouTubeError("Give the video a title.")
    if len(title) > TITLE_MAX:
        raise YouTubeError(f"The title is {len(title)} characters; YouTube allows {TITLE_MAX}.")
    description = str(body.get("description") or "").strip()
    if len(description.encode()) > DESCRIPTION_MAX:
        raise YouTubeError(f"The description is too long; YouTube allows {DESCRIPTION_MAX} bytes.")
    for label, text in (("title", title), ("description", description)):
        if "<" in text or ">" in text:
            raise YouTubeError(f"YouTube doesn't allow < or > in the {label}.")
    tags, seen = [], set()
    for t in body.get("tags") or []:
        t = re.sub(r"\s+", " ", str(t)).strip().lstrip("#").strip()
        if t and t.lower() not in seen and "<" not in t and ">" not in t:
            seen.add(t.lower())
            tags.append(t)
    # YouTube counts a tag with a space as if it were quoted, plus a comma between tags
    if sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1) > TAGS_MAX:
        raise YouTubeError(f"The tags are too long together; YouTube allows about {TAGS_MAX} characters.")
    privacy = body.get("privacy") or "private"
    if privacy not in PRIVACY:
        raise YouTubeError("Privacy must be private, unlisted or public.")
    if body.get("made_for_kids") is None:
        raise YouTubeError("Say whether the video is made for kids: YouTube requires an answer.")
    return {"title": title, "description": description, "tags": tags, "privacy": privacy,
            "category_id": str(body.get("category_id") or "22"), "made_for_kids": bool(body["made_for_kids"]),
            "ai_label": bool(body.get("ai_label"))}


def upload(up: dict, account: dict, progress: Callable[[int], None], cancel: threading.Event) -> str:
    """Send one file, carrying on from a saved upload address if there is one. Returns the new video id."""
    path = Path(up["file_path"])
    try:
        size = path.stat().st_size
    except OSError as e:
        raise YouTubeError("The file isn't there any more.") from e
    if size != up["file_size"]:
        raise YouTubeError("The file changed since it was added. Remove this upload and add the file again.")
    session, offset = up.get("session_url"), 0
    if session:
        found = _ask_offset(session, size, account)
        if isinstance(found, str):
            return found
        if found is None:
            session = None
        else:
            offset = found
    restarted = False
    with path.open("rb") as f:
        while True:
            if not session:
                session = _start_session(up, size, account)
                store.update_upload(up["id"], session_url=session, bytes_sent=0)
                offset = 0
            progress(offset)
            try:
                done = _send_from(f, session, offset, size, account, progress, cancel)
            except _SessionGone:
                if restarted:
                    raise YouTubeError("YouTube lost the upload twice. Try again later.") from None
                restarted, session = True, None
                continue
            return done


class _SessionGone(Exception):
    pass


def _start_session(up: dict, size: int, account: dict) -> str:
    meta = {
        "snippet": {"title": up["title"], "description": up["description"], "tags": up["tags"],
                    "categoryId": up["category_id"]},
        "status": {"privacyStatus": up["privacy"], "selfDeclaredMadeForKids": bool(up["made_for_kids"])},
    }
    if up.get("ai_label"):
        meta["status"]["containsSyntheticMedia"] = True
    when = up.get("publish_at")
    if when and when > time.time() + 60:
        # scheduled: YouTube keeps it private and makes it public at this time (UTC, as RFC 3339)
        meta["status"].update(privacyStatus="private", publishAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)))
    elif when:
        store.update_upload(up["id"], error="The scheduled time passed before the upload started, so the video is "
                                            "private. Publish it in YouTube Studio.")
    mime = mimetypes.guess_type(up["file_name"])[0] or "video/*"
    for attempt in (0, 1):
        token = access_token(account, force=attempt == 1)
        with _http() as h:
            r = h.post(UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"},
                       headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8",
                                "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": mime},
                       content=json.dumps(meta).encode())
        if r.status_code == 401 and attempt == 0:
            continue
        if r.status_code == 200 and r.headers.get("Location"):
            return r.headers["Location"]
        raise _api_error(r.status_code, _json(r))
    raise YouTubeError("YouTube didn't accept the sign-in.", 401)


def _ask_offset(session: str, size: int, account: dict) -> int | str | None:
    """How much of the file YouTube has (an int), the video id if it has all of it, or None if the address expired."""
    for attempt in range(len(RETRY_DELAYS)):
        try:
            with _http() as h:
                r = h.put(session, headers={"Authorization": f"Bearer {access_token(account)}",
                                            "Content-Range": f"bytes */{size}", "Content-Length": "0"})
        except httpx.TransportError:
            time.sleep(RETRY_DELAYS[attempt])
            continue
        if r.status_code in (200, 201):
            return _json(r).get("id") or ""
        if r.status_code == 308:
            return _range_end(r)
        if r.status_code in (404, 410):
            return None
        if r.status_code >= 500:
            time.sleep(RETRY_DELAYS[attempt])
            continue
        raise _api_error(r.status_code, _json(r))
    raise YouTubeError("Couldn't reach YouTube to carry on the upload. Try again later.")


def _range_end(r: httpx.Response) -> int:
    rng = r.headers.get("Range") or ""
    m = re.match(r"bytes=0-(\d+)$", rng.strip())
    return int(m.group(1)) + 1 if m else 0


def _send_from(f, session: str, offset: int, size: int, account: dict, progress, cancel: threading.Event) -> str:
    failures = 0
    while True:
        if cancel.is_set():
            raise Canceled()
        f.seek(offset)
        chunk = f.read(CHUNK)
        end = offset + len(chunk) - 1
        try:
            with _http() as h:
                r = h.put(session, content=chunk, headers={
                    "Authorization": f"Bearer {access_token(account)}",
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {offset}-{end}/{size}" if chunk else f"bytes */{size}",
                })
        except httpx.TransportError as e:
            r, err = None, e
        else:
            err = None
        if r is not None and r.status_code in (200, 201):
            progress(size)
            vid = _json(r).get("id")
            if not vid:
                raise YouTubeError("YouTube finished the upload but didn't say the video's id.")
            return vid
        if r is not None and r.status_code == 308:
            offset, failures = _range_end(r), 0
            progress(offset)
            continue
        if r is not None and r.status_code == 401:
            access_token(account, force=True)
            continue
        if r is not None and r.status_code in (404, 410):
            raise _SessionGone()
        if r is not None and r.status_code < 500:
            raise _api_error(r.status_code, _json(r))
        # a lost connection or a server error: wait, then ask YouTube how much it has
        if failures >= len(RETRY_DELAYS):
            raise YouTubeError("YouTube kept failing during the upload. It will carry on from here when you try again."
                               if r is not None else f"The connection to YouTube kept failing ({type(err).__name__}).")
        if cancel.wait(RETRY_DELAYS[failures]):
            raise Canceled()
        failures += 1
        found = _ask_offset(session, size, account)
        if isinstance(found, str):
            progress(size)
            return found
        if found is None:
            raise _SessionGone()
        offset = found
        progress(offset)


# ---------- errors ----------

REASONS = {
    "quotaExceeded": "Today's YouTube API quota is used up (about 100 uploads a day by default). It resets at "
                     "midnight Pacific time; the upload can be tried again then.",
    "uploadLimitExceeded": "YouTube says this channel has uploaded too many videos today. Try again tomorrow.",
    "rateLimitExceeded": "YouTube asked to slow down. Try again in a few minutes.",
    "accessNotConfigured": "YouTube Data API v3 isn't turned on in your Google Cloud project. Turn it on (step 2), "
                           "then try again.",
    "SERVICE_DISABLED": "YouTube Data API v3 isn't turned on in your Google Cloud project. Turn it on (step 2), "
                        "then try again.",
    "youtubeSignupRequired": "This Google account has no YouTube channel. Connect the account that owns the channel.",
    "insufficientPermissions": "The sign-in doesn't allow this. Disconnect, then connect again and tick every box "
                               "on Google's page.",
    "ACCESS_TOKEN_SCOPE_INSUFFICIENT": "The sign-in doesn't allow this. Disconnect, then connect again and tick every "
                                       "box on Google's page.",
    "invalidTitle": "YouTube didn't accept the title.",
    "invalidDescription": "YouTube didn't accept the description.",
    "invalidTags": "YouTube didn't accept the tags.",
    "invalidCategoryId": "YouTube didn't accept the category.",
    "mediaBodyRequired": "YouTube didn't receive the video file.",
    "invalidImage": "YouTube didn't accept the thumbnail picture.",
    "uploadRateLimitExceeded": "This channel set too many thumbnails recently. Try again tomorrow.",
    "videoNotFound": "YouTube can't find the video (deleted?).",
    "forbidden": "YouTube doesn't let this channel set custom thumbnails yet: verify the channel with a phone "
                 "number at youtube.com/verify, then send the thumbnail again.",
}


# ---------- changing a scheduled time ----------

NO_EDIT = ("To change the time from here, sign in to YouTube again once and allow the app to edit your videos "
           "(Google asks on its page). Or change it in YouTube Studio.")


def reschedule(account: dict, video_id: str, at: float) -> str:
    """Move a scheduled video (private, with a time to go public, never published) to a new time. Only its status is
    sent: YouTube resets embeddable, publicStatsViewable, license and the AI label when they are left out, so they go
    back as they are. Returns the new time as YouTube keeps it."""
    items = _get(account, "videos", {"part": "status", "id": video_id}).get("items") or []
    if not items:
        raise YouTubeError(REASONS["videoNotFound"], 404, "videoNotFound")
    st = items[0].get("status") or {}
    if st.get("privacyStatus") != "private" or not st.get("publishAt"):
        raise YouTubeError("This video isn't scheduled any more (it may be public already). Sync to see it as it is "
                           "now.", 409, "notScheduled")
    iso = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    status = {"privacyStatus": "private", "publishAt": iso}
    for k in ("embeddable", "publicStatsViewable", "license", "containsSyntheticMedia"):
        if k in st:
            status[k] = st[k]
    for attempt in (0, 1):
        token = access_token(account, force=attempt == 1)
        try:
            with _http() as h:
                r = h.put(f"{API}/videos", params={"part": "status"}, json={"id": video_id, "status": status},
                          headers={"Authorization": f"Bearer {token}"})
        except httpx.TransportError as e:
            raise YouTubeError("Couldn't reach YouTube. Check the internet connection, then try again.", 0,
                               "offline") from e
        if r.status_code == 401 and attempt == 0:
            continue
        data = _json(r)
        if r.status_code == 200:
            return (data.get("status") or {}).get("publishAt") or iso
        err = _api_error(r.status_code, data)
        if err.reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
            store.set_can_edit(account["id"], False)
            raise YouTubeError(NO_EDIT, 403, "needsEdit")
        raise err
    raise YouTubeError("YouTube didn't accept the sign-in.", 401)


# ---------- thumbnail ----------

def processing_status(account: dict, video_id: str) -> str | None:
    """processing | succeeded | failed | terminated, or None when YouTube doesn't say (or the video is gone)."""
    items = _get(account, "videos", {"part": "processingDetails", "id": video_id}).get("items") or []
    if not items:
        raise YouTubeError("YouTube can't find the video (deleted?).", 404, "videoNotFound")
    return (items[0].get("processingDetails") or {}).get("processingStatus")


def set_thumbnail(account: dict, video_id: str, path: Path) -> None:
    """Send the custom thumbnail of an uploaded video (for a Short, after YouTube finished processing it, or it may
    not be applied)."""
    data = path.read_bytes()
    mime = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
    for attempt in (0, 1):
        token = access_token(account, force=attempt == 1)
        with _http() as h:
            r = h.post(THUMBNAIL_URL, params={"videoId": video_id, "uploadType": "media"},
                       headers={"Authorization": f"Bearer {token}", "Content-Type": mime}, content=data)
        if r.status_code == 401 and attempt == 0:
            continue
        if r.status_code == 200:
            return
        raise _api_error(r.status_code, _json(r))
    raise YouTubeError("YouTube didn't accept the sign-in.", 401)


def _api_error(status: int, data: dict) -> YouTubeError:
    err = data.get("error") if isinstance(data.get("error"), dict) else {}
    reasons = [e.get("reason") for e in err.get("errors") or [] if isinstance(e, dict)]
    reasons += [d.get("reason") for d in err.get("details") or [] if isinstance(d, dict)]
    reason = next((r for r in reasons if r in REASONS), next((r for r in reasons if r), ""))
    message = REASONS.get(reason) or f"YouTube said: {err.get('message') or f'error {status}'}"
    if status == 401:
        return NeedsSignIn("YouTube didn't accept the sign-in. Connect again.", status, reason)
    return YouTubeError(message, status, reason)


def _oauth_message(tok: dict, lead: str) -> str:
    err = str(tok.get("error") or "")
    if err == "invalid_client":
        return f"{lead}: the OAuth client is wrong or was deleted. Add the client JSON again."
    if err == "redirect_uri_mismatch":
        return f"{lead}: the client must be of type \"Desktop app\"."
    desc = tok.get("error_description")
    return f"{lead} ({desc or err or 'no reason given'})."


def _json(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
