"""Sync with YouTube or Facebook: read a channel's or a Page's current state into the app. It only ever reads.

One sync reads the channel's details, the list of its videos, and each video's real state: title, visibility,
scheduled time, views, likes and comments; then the channel's playlists and the videos in them. Every video uploaded from here is asked for by its id as well, so one that
was deleted on YouTube is noticed. Nothing is saved until the whole sync worked, so a sync cut off half-way (no
internet, quota used up) leaves the last good copy as it was.

A sync costs 1 quota unit for the channel, 2 for every 50 videos, 1 for the list of playlists and 1 for each playlist
(1 more per 50 videos in it), of the project's 10,000 a day.

A Facebook Page's sync reads the Page (name, picture, followers, category), the ids of its reels and its videos with
their state, views, likes and comments: 1 call, plus 1 for every 100 reels, 1 for every 25 videos and, for the scheduled
ones (which that list leaves out), 1 for every 100 scheduled posts and 1 for every 25 of their videos.

An Instagram account's sync (started with its Page's) reads the account and its posts through the Page's sign-in: 1
call, plus 1 for every 50 posts.
"""

import logging
import threading
import time
from datetime import datetime

from . import facebook, instagram, match, store, youtube

log = logging.getLogger("platforms.sync")

MAX_VIDEOS = 2000       # newest videos read from the channel's list (80 units); uploads from here are always checked
MAX_PLAYLISTS = 200
MAX_IN_PLAYLIST = 500   # videos read of one playlist
JUST_SENT = 15 * 60     # a video sent this recently may not be listed yet: don't call it removed
QUOTA = ("quotaExceeded", "dailyLimitExceeded")


def state_of(v: dict) -> str:
    """A video's state in one word: removed | rejected | processing | scheduled | private | unlisted | public."""
    if v.get("removed_at") or v.get("upload_status") == "deleted":
        return "removed"
    if v.get("upload_status") in ("rejected", "failed"):
        return "rejected"
    if v.get("upload_status") == "uploaded":
        return "processing"
    if v.get("privacy") == "private" and v.get("publish_at"):
        return "scheduled"
    return v.get("privacy") or "private"


def sent_state(up: dict) -> str:
    """The state a video was sent with: what it is compared to until it has been synced once."""
    return "scheduled" if up.get("publish_at") else up["privacy"]


def is_late(v: dict, up: dict | None, now: float | None = None) -> bool:
    """Scheduled here, its time has passed, and YouTube still has it private (an API project that isn't audited)."""
    when = (up or {}).get("publish_at")
    return bool(when and when < (now or time.time()) and state_of(v) == "private")


def timestamp(iso: str | None) -> float | None:
    try:
        return datetime.fromisoformat((iso or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def compare(before: dict[str, dict], sent: dict[str, dict], found: dict[str, dict], gone: set[str],
            first: bool) -> dict:
    """What changed since the last sync. A video uploaded from here but never synced is compared to what was sent.
    first: nothing was synced before, so the channel's other videos aren't news."""
    changes, gained = [], 0
    for vid, v in found.items():
        was, up = before.get(vid), sent.get(vid)
        if was:
            gained += max(0, (v.get("views") or 0) - (was.get("views") or 0))
        elif not up:
            if not first:
                changes.append({"kind": "new", "video_id": vid, "title": v["title"], "to": state_of(v)})
            continue
        old_title = was["title"] if was and was["title"] else (up or {}).get("title")
        old_state = state_of(was) if was else sent_state(up)
        state = state_of(v)
        # a fresh upload going through processing is no news
        if state != old_state and not (state == "processing" and not was):
            changes.append({"kind": "state", "video_id": vid, "title": v["title"], "from": old_state, "to": state})
        elif state == "scheduled" and was and was.get("publish_at") != v.get("publish_at"):
            changes.append({"kind": "schedule", "video_id": vid, "title": v["title"], "to": v["publish_at"]})
        if old_title and v["title"] and old_title != v["title"]:
            changes.append({"kind": "title", "video_id": vid, "title": v["title"], "from": old_title, "to": v["title"]})
    for vid in gone:
        was, up = before.get(vid), sent.get(vid)
        if was and was.get("removed_at"):
            continue
        changes.append({"kind": "removed", "video_id": vid, "from": state_of(was) if was else sent_state(up),
                        "title": (was or {}).get("title") or (up or {}).get("title")})
    return {"first": first, "videos": len(found), "views_gained": gained, "changes": changes}


def compare_playlists(before: list[dict] | None, now: list[dict]) -> list[dict]:
    """What changed in the playlists since the last sync (nothing to say the first time they are read)."""
    if before is None:
        return []
    old, changes = {p["id"]: p for p in before}, []
    for p in now:
        was = old.pop(p["id"], None)
        change = {"playlist_id": p["id"], "title": p["title"]}
        if not was:
            changes.append({"kind": "playlist_new", **change, "to": len(p["items"])})
            continue
        if was["title"] != p["title"]:
            changes.append({"kind": "playlist_title", **change, "from": was["title"]})
        if was["privacy"] != p["privacy"]:
            changes.append({"kind": "playlist_state", **change, "from": was["privacy"], "to": p["privacy"]})
        had, has = {v["id"] for v in was["items"]}, {v["id"] for v in p["items"]}
        if had != has:
            changes.append({"kind": "playlist_videos", **change, "added": len(has - had), "removed": len(had - has)})
    changes += [{"kind": "playlist_removed", "playlist_id": p["id"], "title": p["title"]} for p in old.values()]
    return changes


class SyncRunner:
    """Syncs channels one after another in a background thread, and says how far each one is."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: dict[int, dict] = {}  # account -> {stage, done, total}; also the ones waiting their turn
        self._queue: list[int] = []
        self._thread: threading.Thread | None = None

    def start(self, account_pks: list[int]) -> None:
        """Sync these channels; one already syncing (or waiting) isn't started twice."""
        with self._lock:
            for pk in account_pks:
                if pk not in self._running:
                    self._running[pk] = {"stage": "waiting", "done": 0, "total": None}
                    self._queue.append(pk)
            if self._queue and not self._thread:
                self._thread = threading.Thread(target=self._loop, name="platform-sync", daemon=True)
                self._thread.start()

    def progress(self, account_pk: int) -> dict | None:
        with self._lock:
            p = self._running.get(account_pk)
            return dict(p) if p else None

    def _loop(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._thread = None
                    return
                pk = self._queue.pop(0)
            try:
                self.run(pk)
            except Exception as e:  # a surprise in one channel doesn't stop the others
                log.exception("sync of account %s failed", pk)
                store.save_failed_sync(pk, time.time(), 0, f"Unexpected error: {e}", "other")
            finally:
                with self._lock:
                    self._running.pop(pk, None)

    def _step(self, pk: int, stage: str, done: int = 0, total: int | None = None) -> None:
        with self._lock:
            if pk in self._running:
                self._running[pk].update(stage=stage, done=done, total=total)

    def run(self, pk: int) -> None:
        account = store.get_account(pk)
        if not account or account["status"] != "connected":
            return
        if account["platform"] == facebook.PLATFORM:
            self.run_facebook(pk, account)
            return
        if account["platform"] == instagram.PLATFORM:
            self.run_instagram(pk, account)
            return
        started, calls = time.time(), 0
        try:
            self._step(pk, "channel")
            calls += 1
            channel = youtube.channel_info(account)
            if not channel:
                raise youtube.YouTubeError("YouTube doesn't have this channel any more. Check it on YouTube; nothing "
                                           "was changed here.")
            before = {v["id"]: v for v in store.videos(pk)}
            sent = store.sent_videos(pk)

            self._step(pk, "list", 0, channel["video_count"])
            ids: dict[str, None] = {}  # in the channel's order, each once
            page = None
            while channel["uploads_list"] and len(ids) < MAX_VIDEOS:
                calls += 1
                got, page, total = youtube.uploads_page(account, channel["uploads_list"], page)
                ids.update(dict.fromkeys(got))
                self._step(pk, "list", len(ids), total)
                if not page:
                    break
            ids.update(dict.fromkeys([*before, *sent]))  # ask for known ones by id: a missing one was removed

            wanted, found = list(ids), {}
            for i in range(0, len(wanted), youtube.PAGE):
                self._step(pk, "videos", i, len(wanted))
                calls += 1
                found.update({v["id"]: v for v in youtube.videos(account, wanted[i:i + youtube.PAGE])
                              if v["upload_status"] != "deleted"})

            self._step(pk, "playlists")
            lists, page = [], None
            while len(lists) < MAX_PLAYLISTS:
                calls += 1
                got, page = youtube.playlists_page(account, page)
                lists += got
                if not page:
                    break
            for i, p in enumerate(lists):
                self._step(pk, "playlists", i, len(lists))
                p["items"], page = [], None
                while p["count"] != 0 and len(p["items"]) < MAX_IN_PLAYLIST:
                    calls += 1
                    got, page = youtube.playlist_items(account, p["id"], page)
                    p["items"] += got
                    if not page:
                        break
        except youtube.YouTubeError as e:
            kind = "sign_in" if isinstance(e, youtube.NeedsSignIn) else "quota" if e.reason in QUOTA \
                else "offline" if e.reason == "offline" else "other"
            text = ("Today's YouTube quota is used up. It starts again at midnight Pacific time; sync after that."
                    if kind == "quota" else e.message)
            log.warning("sync of %s failed: %s", account["account_id"], text)
            store.save_failed_sync(pk, started, calls, text, kind)
            return
        self._step(pk, "saving")
        fresh = {vid for vid, up in sent.items() if started - (up.get("finished_at") or 0) < JUST_SENT}
        gone = {vid for vid in (*before, *sent) if vid not in found and vid not in fresh}
        result = compare(before, sent, found, gone, first=store.synced_at(pk) is None)
        result["playlists"] = len(lists)
        result["changes"] += compare_playlists(store.playlists(pk), lists)
        if channel["followers"] is not None and account["followers"] is not None:
            result["followers"] = channel["followers"] - account["followers"]
        if store.save_sync(pk, channel, list(found.values()), sorted(gone), set(sent), lists, started, calls,
                           result):
            log.info("synced %s: %d videos, %d playlists, %d changes, %d requests", account["account_id"], len(found),
                     len(lists), len(result["changes"]), calls)

    def run_instagram(self, pk: int, account: dict) -> None:
        """An Instagram account, through its Page's sign-in: its details, then its posts (newest first)."""
        started, calls = time.time(), 0
        try:
            token = facebook.page_token(instagram.page_of(account))
            self._step(pk, "channel")
            calls += 1
            info = instagram.account_details(account, token)
            before = {v["id"]: v for v in store.videos(pk)}
            # (a story is gone from Instagram after a day, and never in its posts: not one to call removed)
            sent = {vid: up for vid, up in store.sent_videos(pk).items() if up.get("post_as") != "story"}
            found, after, whole, views = {}, None, False, True
            while len(found) < MAX_VIDEOS:
                self._step(pk, "videos", len(found), info["video_count"])
                calls += 1
                try:
                    got, after = instagram.media_page(account, token, after, views=views is True)
                except facebook.NeedsSignIn:
                    raise
                except facebook.FacebookError as e:
                    if views is not True:
                        raise
                    # (no instagram_manage_insights yet, or Meta won't give a post's views): the rest without them
                    log.info("no views for Instagram %s: %s", account["account_id"], e.message)
                    views = e.message
                    continue
                found.update({v["id"]: v for v in got})
                if not after:
                    whole = True
                    break
        except facebook.FacebookError as e:
            kind = "sign_in" if isinstance(e, facebook.NeedsSignIn) else "quota" if e.code in facebook.RATE_LIMIT \
                else "offline" if not e.status else "other"
            text = ("Instagram says this app made too many calls for now. Wait an hour, then sync again."
                    if kind == "quota" else e.message)
            log.warning("sync of Instagram %s failed: %s", account["account_id"], text)
            store.save_failed_sync(pk, started, calls, text, kind)
            return
        self._step(pk, "saving")
        fresh = {vid for vid, up in sent.items() if started - (up.get("finished_at") or 0) < JUST_SENT}
        gone = {vid for vid in (*before, *sent) if vid not in found and vid not in fresh} if whole else set()
        result = compare(before, sent, found, gone, first=store.synced_at(pk) is None)
        result["reels"] = sum(1 for v in found.values() if v["kind"] == "reel")
        result["views"] = views  # True: read; else why Meta wouldn't give them
        if views is True:
            info["views"] = sum(v["views"] or 0 for v in found.values())
            gained = [v["views"] - before[k]["views"] for k, v in found.items()
                      if v["views"] is not None and (before.get(k) or {}).get("views") is not None]
            result["views_gained"] = sum(g for g in gained if g > 0)
        if info["followers"] is not None and account["followers"] is not None:
            result["followers"] = info["followers"] - account["followers"]
        if store.save_sync(pk, info, list(found.values()), sorted(gone), set(sent), [], started, calls, result):
            log.info("synced Instagram %s: %d posts (%d reels), %d changes, %d requests", account["account_id"],
                     len(found), result["reels"], len(result["changes"]), calls)

    def run_facebook(self, pk: int, account: dict) -> None:
        """A Page: its details, which videos are reels, then every video (newest first)."""
        started, calls = time.time(), 0
        try:
            token = facebook.page_token(account)
            self._step(pk, "channel")
            calls += 1
            page = facebook.page_details(account, token)
            before = {v["id"]: v for v in store.videos(pk)}

            self._step(pk, "list")
            reels, after = set(), None
            while len(reels) < MAX_VIDEOS:
                calls += 1
                got, after = facebook.reel_ids(account, token, after)
                reels |= got
                self._step(pk, "list", len(reels))
                if not after:
                    break

            found, after, whole = {}, None, False
            while len(found) < MAX_VIDEOS:
                self._step(pk, "videos", len(found))
                calls += 1
                got, after = facebook.videos_page(account, token, reels, after)
                found.update({v["id"]: v for v in got})
                if not after:
                    whole = True
                    break

            # the scheduled ones aren't in that list until they are posted
            self._step(pk, "scheduled")
            try:
                ids, after = [], None
                while len(ids) < MAX_VIDEOS:
                    calls += 1
                    got, after = facebook.scheduled_ids(account, token, after)
                    ids += [i for i in got if i not in found and i not in ids]
                    if not after:
                        break
                for i in range(0, len(ids), facebook.BY_ID):
                    calls += 1
                    found.update({v["id"]: v for v in facebook.videos_by_id(account, token, ids[i:i + facebook.BY_ID], reels)})
                    self._step(pk, "scheduled", min(len(ids), i + facebook.BY_ID), len(ids))
            except facebook.NeedsSignIn:
                raise
            except facebook.FacebookError as e:  # the posted ones are still worth keeping; nothing is called gone
                log.warning("could not read the scheduled posts of Page %s: %s", account["account_id"], e.message)
                whole = False
        except facebook.FacebookError as e:
            kind = "sign_in" if isinstance(e, facebook.NeedsSignIn) else "quota" if e.code in facebook.RATE_LIMIT \
                else "offline" if not e.status else "other"
            text = ("Facebook says this app made too many calls for now. Wait an hour, then sync again."
                    if kind == "quota" else e.message)
            log.warning("sync of Page %s failed: %s", account["account_id"], text)
            store.save_failed_sync(pk, started, calls, text, kind)
            return
        self._step(pk, "saving")
        # only a list read to its end says what is gone; a cut-off one (MAX_VIDEOS) keeps the older ones as they were
        gone = {vid for vid in before if vid not in found} if whole else set()
        result = compare(before, {}, found, gone, first=store.synced_at(pk) is None)
        result["reels"] = sum(1 for v in found.values() if v["kind"] == "reel")
        page["video_count"] = len(found) if whole else max(len(found), account["video_count"] or 0)
        page["views"] = sum(v["views"] or 0 for v in found.values())
        if page["followers"] is not None and account["followers"] is not None:
            result["followers"] = page["followers"] - account["followers"]
        if store.save_sync(pk, page, list(found.values()), sorted(gone), set(), [], started, calls, result):
            try:  # which file on this Mac each reel is (match.py): the ones posted some other way too
                match.link_account(pk)
            except Exception:
                log.exception("could not match the videos of Page %s to their files", account["account_id"])
            log.info("synced Page %s: %d videos (%d reels), %d changes, %d requests", account["account_id"],
                     len(found), result["reels"], len(result["changes"]), calls)
