"""Several videos to several channels at once: the "Upload to channels" panel of Exported Items. Each video and channel
is one upload in the usual queue, added through the same checks as a single one (routes.add_upload, facebook_upload), so
one that can't go doesn't stop the others. A video a channel already has is left out."""

import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, ValidationError

from .. import media
from . import facebook, instagram, routes, schedule, store, youtube
from . import sync as yt_sync

router = APIRouter(prefix="/bulk", tags=["platforms"])  # inside routes.router: /api/platforms/bulk

LEAD = 30 * 60       # a batch takes a while to send: the first time given is at least this far ahead
APART = 20 * 60      # a time this near one already scheduled is taken
MOST_UPLOADS = 500


class Target(BaseModel):
    account_id: int
    publish_at: str | None = None    # with "scheduled": ISO time with offset
    instagram: bool = False          # a Page's reel: also post it to the Instagram account linked to the Page


class Video(BaseModel):
    file_path: str = Field(max_length=4096)
    title: str = Field(default="", max_length=500)
    description: str = Field(default="", max_length=20_000)
    caption: str = Field(default="", max_length=10_000)  # for Facebook and Instagram; empty: the description
    tags: list[str] = Field(default_factory=list, max_length=200)
    project_id: int | None = None
    to: list[Target] = Field(min_length=1, max_length=50)


class BulkBody(BaseModel):
    videos: list[Video] = Field(min_length=1, max_length=200)
    when: Literal["private", "now", "scheduled"] = "private"  # private: private on YouTube, a draft on Facebook
    made_for_kids: bool | None = None                          # YouTube asks for it
    category_id: str = Field(default="22", max_length=4)
    ai_label: bool = False                                     # made or changed with AI, on every channel
    thumbnails: bool = True                                    # send each video's own thumbnail, when it has one


def _there(account_pk: int) -> set[str]:
    """The checksums of the files this channel has, or is about to get."""
    videos = {v["id"]: v for v in store.videos(account_pk)}
    gone = {i for i, v in videos.items() if yt_sync.state_of(v) in ("removed", "rejected")}
    out = {u["fingerprint"] for u in store.all_uploads()
           if u["account_id"] == account_pk and u["fingerprint"] and u.get("post_as") != "story"
           and u["status"] in ("queued", "uploading", "done") and u["video_id"] not in gone}
    for (_pk, vid), link in store.video_files(account_pk).items():  # posted some other way, its file found since
        if link["how"] != "none" and link["checksum"] and vid in videos and vid not in gone:
            out.add(link["checksum"])
    return out


def _add(account: dict | None, v: Video, t: Target, body: BulkBody, fp: str | None) -> dict:
    """Queue one video for one channel."""
    at = t.publish_at if body.when == "scheduled" else None
    if body.when == "scheduled" and not at:
        raise HTTPException(400, "Pick the time it goes up.")
    if account and account["platform"] == youtube.PLATFORM:
        return routes.add_upload(account["id"], routes.UploadBody(
            file_path=v.file_path, title=v.title, description=v.description, tags=v.tags, project_id=v.project_id,
            privacy="public" if body.when == "now" else "private", publish_at=at, category_id=body.category_id,
            made_for_kids=body.made_for_kids, thumbnail=body.thumbnails, ai_label=body.ai_label))
    if account and account["platform"] == facebook.PLATFORM:
        ig = instagram.linked(account["id"]) if t.instagram and body.when != "private" else None
        return routes.facebook_upload(account["id"], routes.FacebookUploadBody(
            file_path=v.file_path, title=v.title[:255], description=v.caption or v.description or v.title, project_id=v.project_id,
            when="draft" if body.when == "private" else body.when, publish_at=at,
            cover=body.thumbnails, ai_label=body.ai_label, instagram=bool(ig) and fp not in _there(ig["id"])))
    raise HTTPException(404, "That channel isn't connected here.")


@router.post("/uploads")
def upload(body: BulkBody):
    """-> {added, already, failed, results: [{file_path, account_id, state: added | already | failed, error,
    upload_ids}]}. The uploads join the queue by the time they go up, so what is due first is sent first."""
    jobs = [(v, t) for v in body.videos for t in v.to]
    if len(jobs) > MOST_UPLOADS:
        raise HTTPException(400, f"That is {len(jobs)} uploads. Add up to {MOST_UPLOADS} at once.")
    accounts = {pk: store.get_account(pk) for pk in {t.account_id for _v, t in jobs}}
    if body.made_for_kids is None and any(a and a["platform"] == youtube.PLATFORM for a in accounts.values()):
        raise HTTPException(400, "Say whether the videos are made for kids: YouTube requires an answer.")
    if body.when == "scheduled":
        jobs.sort(key=lambda j: _when(j[1].publish_at))
    has = {pk: _there(pk) for pk in accounts}
    sums: dict[str, str | None] = {}
    results = []
    for v, t in jobs:
        out = {"file_path": v.file_path, "account_id": t.account_id, "state": "failed", "error": None, "upload_ids": []}
        results.append(out)
        if v.file_path not in sums:
            try:
                sums[v.file_path] = media.fingerprint(Path(v.file_path).expanduser())
            except OSError:
                sums[v.file_path] = None  # the checks below say the file isn't there
        fp = sums[v.file_path]
        if fp and fp in has[t.account_id]:
            out["state"] = "already"
            continue
        try:
            up = _add(accounts[t.account_id], v, t, body, fp)
        except HTTPException as e:
            out["error"] = str(e.detail)
            continue
        except ValidationError:
            out["error"] = "Its text is too long for this channel."
            continue
        out["state"] = "added"
        out["upload_ids"] = [up["id"]] + ([up["instagram_upload"]["id"]] if up.get("instagram_upload") else [])
        if fp:
            has[t.account_id].add(fp)
    count = {s: sum(r["state"] == s for r in results) for s in ("added", "already", "failed")}
    return {**count, "results": results}


def _when(text: str | None) -> float:
    try:
        return datetime.fromisoformat((text or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0  # refused when it is added


@router.get("/times")
def times(account: int, count: int = 1, per_day: int = 4, tz: str = "UTC", audience: str = schedule.DEFAULT_AUDIENCE,
          same: bool = False, mine: str = ""):
    """The next `count` free upload times of a channel or Page, `per_day` a day, picked the way the planner does and
    around what is already scheduled there. Fewer come back when the platform doesn't schedule that far ahead."""
    a = store.get_account(account)
    if not a or a["platform"] not in (youtube.PLATFORM, facebook.PLATFORM):
        raise HTTPException(404, "That channel isn't connected here.")
    try:
        own = schedule.parse_times(mine) if mine.strip() else None
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    count, per_day = max(1, min(count, MOST_UPLOADS)), max(1, min(per_day, 6))
    now = time.time()
    last = now + (facebook.SCHEDULE_MAX if a["platform"] == facebook.PLATFORM else routes.SCHEDULE_MAX) - 3600
    taken = [i["publish_at"] for i in routes._scheduled(account)["items"]]
    day = datetime.now(schedule.zone(tz)).date()
    out: list[str] = []
    while len(out) < count and time.mktime(day.timetuple()) < last:
        # only as many days as it takes; the same times every day are picked over 14 days, as on the Platforms page
        days = 14 if same and not own else min(14, (count - len(out)) // per_day + 2)
        plan = schedule.plan(tz, audience, days, start=day, per_day=per_day, same=same, mine=own,
                             taken=None if same or own else taken)
        for slot in (s for d in plan["days"] for s in d["slots"]):
            at = datetime.fromisoformat(slot["at"]).timestamp()
            if now + LEAD <= at <= last and all(abs(at - t) > APART for t in taken):
                out.append(slot["at"])
        day += timedelta(days=days)
    return {"times": out[:count]}
