"""Instagram professional accounts, through the Facebook Pages they are linked to (Meta's "Instagram API with Facebook
Login"): no Instagram login of their own. The same Meta app and the same Page sign-in are used; the sign-in has to
allow instagram_basic and instagram_content_publish (in a Login for Business configuration, or asked for when Settings'
Instagram button starts the sign-in).

At sign-in (and a Page's Refresh) each Page is asked for its linked Instagram account, which is kept as an account of
its own (platform "instagram") with `link_id` = the Page's account and `can_edit` = the sign-in lets the app post to
it. Its calls use that Page's token (facebook.page_token), so nothing more goes to the Keychain.

Posting a reel (upload_reel, run by worker.py) is Meta's steps for a file on this Mac: make a container
(media_type REELS, upload_type resumable), send the file to rupload.facebook.com, wait until Instagram has processed
it (status_code FINISHED), then publish the container. Instagram's API can't schedule a post, so a scheduled reel
stays in the queue until SEND_AHEAD before its time (store.claim_next_upload), is sent and processed, then waits
(still queued, with its container in session_url) and is published by this app at its time. A container lasts 24
hours; one that expired or failed is made again.

A sync (sync.py, started with its Page's) reads the account and its posts (/{ig-user}/media: only the posted ones; it
says nothing of posts scheduled in Business Suite) with their time, caption, picture, likes and comments, and each one's
views (insights metric "views": plays on Instagram) when the sign-in has instagram_manage_insights. Without it Meta
refuses the views, so the posts are read again without them and the sync says why. Nothing on Instagram changes.
"""

import logging
import threading
import time
from pathlib import Path

from . import facebook, store

log = logging.getLogger("platforms.instagram")

PLATFORM = "instagram"
SCOPES = facebook.INSTAGRAM_SCOPES
ACCOUNT_FIELDS = "id,username,name,profile_picture_url,followers_count,media_count"
MEDIA_FIELDS = ("id,caption,media_type,media_product_type,timestamp,permalink,thumbnail_url,media_url,like_count,"
                "comments_count")
MEDIA_VIEWS = ",insights.metric(views)"  # each post's views, in the same call (needs instagram_manage_insights)
MEDIA_PAGE = 50
SEND_AHEAD = store.INSTAGRAM_SEND_AHEAD  # a scheduled reel is sent this long before its time, then published at it
POSTS_A_DAY = 100           # Meta: posts published through the API per account in 24 hours
CAPTION_MAX, HASHTAGS_MAX = 2200, 30
POLL = 5                    # seconds between looks at a container Instagram is processing
PROCESS_MAX = 20 * 60       # give up waiting for processing after this long
RUPLOAD = f"https://rupload.facebook.com/ig-api-upload/{facebook.VERSION}"


class Waiting(Exception):
    """Sent and processed; its time to be published hasn't come yet."""


def _info(ig: dict) -> dict:
    user = ig.get("username")
    return {"account_id": str(ig["id"]), "handle": f"@{user}" if user else None, "title": ig.get("name") or user,
            "thumbnail": ig.get("profile_picture_url"), "followers": ig.get("followers_count"),
            "video_count": ig.get("media_count"), "uploads_list": f"https://www.instagram.com/{user}/" if user else None}


def link_page(page: dict, can_post: bool | None = None) -> dict | None:
    """Look up the Instagram account linked to a connected Page and keep it. can_post: whether the sign-in allowed
    posting (None: not known, so Meta is asked what the Page's sign-in has now). Returns the account, or None when the
    Page has none (or the sign-in may not see it)."""
    try:
        d = facebook._call("GET", page["account_id"], facebook.page_token(page), facebook._app(),
                           {"fields": f"instagram_business_account{{{ACCOUNT_FIELDS}}}"}, page)
    except facebook.NeedsSignIn:
        raise
    except facebook.FacebookError as e:
        log.info("no Instagram account read for Page %s: %s", page["id"], e.message)
        return None
    ig = d.get("instagram_business_account") or {}
    if not ig.get("id"):
        return None
    pk = store.save_account(PLATFORM, _info(ig))
    store.set_link(pk, page["id"])
    if can_post is None:  # a Refresh: ask Meta (and keep what was known if it can't say)
        scopes = facebook.page_scopes(page)
        can_post = None if scopes is None else all(s in scopes for s in SCOPES)
    if can_post is not None:
        store.set_sign_in(pk, None, can_edit=can_post)
    return store.get_account(pk)


def linked(page_pk: int) -> dict | None:
    """The Instagram account a Page posts to, if any (connected)."""
    return next((a for a in store.accounts(PLATFORM) if a.get("link_id") == page_pk and a["status"] != "disconnected"), None)


def page_of(account: dict) -> dict:
    page = store.get_account(account.get("link_id") or 0)
    if not page or page["status"] != "connected":
        raise facebook.FacebookError("The Facebook Page this Instagram account posts through isn't connected. Sign in to "
                                     "it again in Settings.")
    return page


STORY_BYTES = 100 * 1024 * 1024  # Instagram: a story video is at most 100 MB


def posted_today(account_pk: int, now: float | None = None) -> int:
    """Reels and stories published here, or waiting, in the last 24 hours."""
    return facebook.posted_today(account_pk, now, stories=True)


def check_caption(text: str) -> str | None:
    """Why Instagram won't take this caption, or None."""
    if len(text) > CAPTION_MAX:
        return f"Instagram takes captions of up to {CAPTION_MAX} characters; this one has {len(text)}."
    if text.count("#") > HASHTAGS_MAX:
        return f"Instagram takes up to {HASHTAGS_MAX} hashtags; this caption has {text.count('#')}."
    return None


# ---------- reading (a sync) ----------

def account_details(account: dict, token: str) -> dict:
    """The account as a sync saves it (followers, how many posts, its picture), read again."""
    d = facebook._call("GET", account["account_id"], token, facebook._app(), {"fields": ACCOUNT_FIELDS}, page_of(account))
    return {**_info(d), "views": None}


def media_page(account: dict, token: str, after: str | None = None, views: bool = True) -> tuple[list[dict], str | None]:
    """One page of the account's posts, newest first, as the videos table keeps them; views: with each one's views."""
    d = facebook._call("GET", f"{account['account_id']}/media", token, facebook._app(),
                       {"fields": MEDIA_FIELDS + (MEDIA_VIEWS if views else ""), "limit": MEDIA_PAGE,
                        **({"after": after} if after else {})}, page_of(account))
    return [post_of(m) for m in d.get("data", []) if m.get("id")], facebook._next(d)


def _views(m: dict) -> int | None:
    for metric in (m.get("insights") or {}).get("data") or []:
        if metric.get("name") == "views":
            value = ((metric.get("values") or [{}])[0] or {}).get("value", metric.get("total_value", {}).get("value"))
            return value if isinstance(value, int) else None
    return None


def post_of(m: dict) -> dict:
    """One Instagram post in the videos table's words: everything listed is posted, so public."""
    text = (m.get("caption") or "").strip()
    product, kind = m.get("media_product_type"), m.get("media_type")
    return {
        "id": str(m["id"]),
        "title": (text.splitlines()[0][:100].strip() if text else "") or None,
        "description": text or None,
        "published_at": facebook._iso(m.get("timestamp")),
        "thumbnail": m.get("thumbnail_url") or (m.get("media_url") if kind != "VIDEO" else None),
        "privacy": "public",
        "publish_at": None,
        "upload_status": "processed",
        "problem": None,
        "views": _views(m),
        "likes": m.get("like_count") if isinstance(m.get("like_count"), int) else None,
        "comments": m.get("comments_count") if isinstance(m.get("comments_count"), int) else None,
        "duration": None,  # (Instagram doesn't say)
        "kind": "reel" if product == "REELS" else "video" if kind == "VIDEO" else "post",
        "url": m.get("permalink"),
    }


# ---------- posting a reel ----------

def upload_reel(up: dict, account: dict, progress, cancel: threading.Event) -> str:
    """Send a queued upload to Instagram as a reel, or a story (post_as "story": no caption), and publish it (now,
    or at publish_at: Waiting until then). Returns the post's media id."""
    story = up.get("post_as") == "story"
    page = page_of(account)
    token, app = facebook.page_token(page), facebook._app()
    path = Path(up["file_path"])
    if not path.is_file():
        raise facebook.FacebookError("The video file isn't there any more. Put it back, or choose it again.")
    size = path.stat().st_size
    cid = up.get("session_url")
    if cid and (up.get("bytes_sent") or 0) < size:
        cid = None  # cut off while sending: a new container
    if cid and _status(cid, token, app, page)[0] in ("ERROR", "EXPIRED", None):
        cid = None
    if not cid:
        form = ({"media_type": "STORIES", "upload_type": "resumable"} if story else
                {"media_type": "REELS", "upload_type": "resumable", "caption": up.get("description") or "",
                 "share_to_feed": "true"})
        d = facebook._call("POST", f"{account['account_id']}/media", token, app, data=form, account=page)
        cid = str(d.get("id") or "")
        if not cid:
            raise facebook.FacebookError("Instagram didn't start the upload (no container came back). Try again.")
        store.update_upload(up["id"], session_url=cid, bytes_sent=0)
        facebook._send(cid, token, path, 0, size, progress, cancel, url=f"{RUPLOAD}/{cid}")
    progress(size)
    _wait_processed(cid, token, app, page, cancel, story)
    if up.get("publish_at") and up["publish_at"] > time.time():
        raise Waiting()
    d = facebook._call("POST", f"{account['account_id']}/media_publish", token, app, data={"creation_id": cid}, account=page)
    media = str(d.get("id") or "")
    if not media:
        raise facebook.FacebookError(f"Instagram didn't publish the {'story' if story else 'reel'} (no post id came back).")
    return media


def _status(cid: str, token: str, app: dict, page: dict) -> tuple[str | None, str]:
    """The container's status_code (IN_PROGRESS, FINISHED, PUBLISHED, ERROR, EXPIRED) and Instagram's words."""
    try:
        d = facebook._call("GET", cid, token, app, {"fields": "status_code,status"}, page)
    except facebook.NeedsSignIn:
        raise
    except facebook.FacebookError as e:
        if not e.status:  # offline: try again later rather than start over
            raise
        return None, e.message
    return d.get("status_code"), d.get("status") or ""


def _wait_processed(cid: str, token: str, app: dict, page: dict, cancel: threading.Event, story: bool = False) -> None:
    until = time.monotonic() + PROCESS_MAX
    while True:
        code, words = _status(cid, token, app, page)
        if code in ("FINISHED", "PUBLISHED"):
            return
        if code in ("ERROR", "EXPIRED", None):
            raise facebook.FacebookError(f"Instagram couldn't take this video ({words or code or 'no reason given'}). "
                                         + ("A story takes an MP4 or MOV of 3 to 60 seconds, up to 100 MB." if story else
                                            "Instagram wants an MP4 or MOV reel of 3 seconds to 15 minutes."))
        if time.monotonic() > until:
            raise facebook.FacebookError("Instagram is still processing the video after 20 minutes. Try again later: "
                                         "it carries on with what Instagram has.")
        if cancel.wait(POLL):
            raise facebook.Canceled()


def links(account: dict, media_id: str | None) -> tuple[str | None, str | None]:
    """Where a post is: its own address once a sync has read it (else the account's profile), and Business Suite's
    content page."""
    page = store.get_account(account.get("link_id") or 0) or {}
    suite = f"https://business.facebook.com/latest/content_calendar?asset_id={page['account_id']}" if page else None
    seen = next((v.get("url") for v in store.videos(account["id"]) if v["id"] == media_id), None) if media_id else None
    return seen or account.get("uploads_list"), suite if media_id else None
