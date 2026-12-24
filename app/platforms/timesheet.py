"""Time Sheet: every video on every connected channel and Page, and every upload sent from here that no sync has
found yet, by the time it went (or goes) public. Read from this Mac's copy (the last sync and the uploads list): no
call to a platform.

Each item's `status` says where it stands, in one word:
  scheduled   private until `at`, then the platform makes it public
  due         its time came after the last sync, so nobody has checked yet (the Time Sheet syncs it then)
  late        its time came, and a sync after it still found it private (YouTube: an API project that isn't audited)
  published   public or unlisted since `at`
  private     private with no time to go public (`at`: when it was uploaded)
  processing  uploaded, the platform is still processing it
  queued | uploading | failed   an upload from here that isn't on the platform yet (`at`: its time, or when it was added)
  rejected    the platform refused or failed it
"""
import time

CHECKED_AFTER = 5 * 60  # a sync this long after a time counts as having checked it (the switch to public isn't instant)

from . import facebook, store
from . import sync as yt_sync

YT_WATCH = "https://www.youtube.com/watch?v={}"
YT_STUDIO = "https://studio.youtube.com/video/{}/edit"
FB_SUITE = "https://business.facebook.com/latest/posts/{}?asset_id={}"


def _account(a: dict) -> dict:
    return {k: a.get(k) for k in ("id", "platform", "title", "handle", "thumbnail", "status", "link_id")} | {
        "can_edit": bool(a.get("can_edit")), "synced_at": a.get("synced_at")}


def _passed(at: float | None, synced: float | None) -> str:
    """A time that passed while it was still private: "late" when a sync after it saw that, "due" when none has yet."""
    return "late" if at and synced and synced >= at + CHECKED_AFTER else "due"


def _links(a: dict, video_id: str | None, url: str | None, status: str, story: bool = False) -> dict:
    if a["platform"] == "instagram":  # a synced post has its own address; one sent from here, the profile until then
        return {"url": url or a.get("uploads_list"), "studio_url": None}
    if story:  # a story is on the Page for a day
        return {"url": a.get("uploads_list") or f"https://www.facebook.com/{a['account_id']}", "studio_url": None}
    if not video_id:
        return {"url": None, "studio_url": None}
    if a["platform"] == "facebook":
        if status == "scheduled":  # that reel, open for editing
            return {"url": url or f"https://www.facebook.com/{video_id}",
                    "studio_url": facebook.suite_edit_url(a["account_id"], video_id)}
        where = "scheduled_posts" if status in ("due", "late") else "published_posts"
        return {"url": url or f"https://www.facebook.com/{video_id}",
                "studio_url": FB_SUITE.format(where, a["account_id"])}
    return {"url": YT_WATCH.format(video_id), "studio_url": YT_STUDIO.format(video_id)}


def _video(a: dict, v: dict, sent: dict | None, now: float, synced: float | None = None) -> dict | None:
    state = yt_sync.state_of(v)
    if state == "removed":
        return None
    publish = yt_sync.timestamp(v.get("publish_at"))
    published = yt_sync.timestamp(v.get("published_at"))
    if state == "scheduled" or (state == "processing" and publish):
        status = "scheduled" if publish > now else _passed(publish, synced)
        at = publish
    elif state in ("public", "unlisted"):
        status, at = "published", published
    elif state == "private" and yt_sync.is_late(v, sent, now):
        status, at = _passed(sent["publish_at"], synced), sent["publish_at"]
    else:
        status, at = state, published
    at = at or (sent or {}).get("finished_at") or (sent or {}).get("created_at")
    if not at:
        return None
    return {"key": f"{a['id']}:{v['id']}", "account_id": a["id"], "platform": a["platform"], "video_id": v["id"],
            "upload_id": (sent or {}).get("id"), "title": v.get("title") or (v.get("description") or "").split("\n")[0][:120]
            or (sent or {}).get("title") or "", "thumbnail": v.get("thumbnail"), "duration": v.get("duration"),
            "kind": v.get("kind"), "at": at, "status": status, "state": state, "privacy": v.get("privacy"),
            "publish_at": v.get("publish_at"), "uploaded_at": published, "views": v.get("views"),
            "likes": v.get("likes"), "comments": v.get("comments"), "problem": v.get("problem"),
            "file_name": (sent or {}).get("file_name"), "sent_at": (sent or {}).get("created_at"),
            **_links(a, v["id"], v.get("url"), status)}


def _upload(a: dict, u: dict, now: float, synced: float | None = None) -> dict | None:
    """An upload from here that the last sync hasn't found (or that never reached the platform)."""
    if u["status"] == "canceled":
        return None
    story, post = u.get("post_as") == "story", u.get("post_as") == "post"
    ours = story or a["platform"] == "instagram"  # posted by this Mac at its time (Meta can't schedule these)
    if u["status"] == "done" and (ours or (post and (u.get("publish_at") or 0) <= now)):
        status = "published"  # (a sync reads videos only, so it never finds a post)
    elif u["status"] == "queued" and ours and (u.get("publish_at") or 0) > now:
        status = "scheduled"
    elif u["status"] == "done":
        status = "scheduled" if u.get("publish_at") and u["publish_at"] > now else (
            _passed(u["publish_at"], synced) if u.get("publish_at")
            else ("published" if u["privacy"] in ("public", "unlisted") else "private"))
    else:
        status = u["status"]  # queued | uploading | failed
    at = u.get("publish_at") or u.get("finished_at") or u["created_at"]
    publish_iso = None
    if u.get("publish_at"):
        from datetime import datetime, timezone
        publish_iso = datetime.fromtimestamp(u["publish_at"], timezone.utc).isoformat().replace("+00:00", "Z")
    vid = u.get("video_id") or None
    return {"key": f"{a['id']}:u{u['id']}", "account_id": a["id"], "platform": a["platform"], "video_id": vid,
            "upload_id": u["id"], "title": u["title"], "thumbnail": None, "duration": None,
            "kind": u["post_as"] if u.get("post_as") in ("story", "post", "video") else None, "at": at,
            "status": status, "state": None, "privacy": u["privacy"], "publish_at": publish_iso, "uploaded_at": None,
            "views": None, "likes": None, "comments": None, "problem": u.get("error"), "file_name": u["file_name"],
            "sent_at": u["created_at"], "by_this_mac": ours, **_links(a, vid, None, status, story),
            **({"studio_url": FB_SUITE.format("scheduled_posts" if status == "scheduled" else "published_posts", a["account_id"])}
               if post and vid else {})}


def sheet(now: float | None = None) -> dict:
    """The connected accounts, and their items oldest first."""
    now = now or time.time()
    accounts = [a for a in store.accounts() if a["status"] != "disconnected"]
    ups: dict[int, list[dict]] = {}
    for u in store.uploads(None, 100_000):  # (not the ones taken off the list)
        ups.setdefault(u["account_id"], []).append(u)
    items = []
    for a in accounts:
        a["synced_at"] = synced = store.synced_at(a["id"])
        sent = store.sent_videos(a["id"])
        seen = set()
        for v in store.videos(a["id"]):
            seen.add(v["id"])
            if it := _video(a, v, sent.get(v["id"]), now, synced):
                items.append(it)
        for u in ups.get(a["id"], []):
            if not (u.get("video_id") and u["video_id"] in seen) and (it := _upload(a, u, now, synced)):
                items.append(it)
    items.sort(key=lambda i: (i["at"], i["key"]))
    order = {"youtube": 0, "facebook": 1, "instagram": 2}
    return {"now": now, "accounts": [_account(a) for a in sorted(accounts, key=lambda a: (order.get(a["platform"], 9), a["id"]))],
            "items": items}
