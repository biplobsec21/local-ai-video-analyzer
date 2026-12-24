"""Platforms' upload queue: one upload at a time, in its own thread.

An upload cut off by quitting the app is queued again on the next start (store.init) and carries on from what the
platform says it already has. Between uploads it sets the custom thumbnails of finished ones (a reel's cover on
Facebook), once YouTube or Facebook has processed each video (a Short's thumbnail may not be applied before that).
"""

import logging
import threading
import time
from pathlib import Path

from . import facebook, instagram, posts, store, youtube

log = logging.getLogger("platforms.worker")
THUMB_EVERY = 20          # seconds between looks at a video still processing
THUMB_GIVE_UP = 2 * 3600  # after this long processing, stop waiting
COVER_LOOKS = (120, 480, 1200, 1800)  # seconds between looks at whether Facebook still shows a cover it took


class UploadWorker:
    def __init__(self) -> None:
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.current: dict | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="platform-uploads", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._cancel.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def cancel(self, upload_id: int) -> bool:
        if store.cancel_queued(upload_id):
            return True
        if self.current and self.current["id"] == upload_id:
            self._cancel.set()
            return True
        return False

    def _loop(self) -> None:
        while not self._stop.is_set():
            up = store.claim_next_upload()
            if up is None:
                if thumb := store.claim_due_thumbnail():
                    self._thumbnail(thumb)
                    continue
                self._wake.wait(3)
                self._wake.clear()
                continue
            self.current = up
            self._cancel.clear()
            try:
                self._run(up)
            except Exception as e:  # keep the queue alive whatever happens
                log.exception("upload %s failed", up["id"])
                store.update_upload(up["id"], status="failed", error=f"Unexpected error: {e}")
            finally:
                self.current = None

    def _run(self, up: dict) -> None:
        account = store.get_account(up["account_id"])
        if not account or account["status"] != "connected":
            store.update_upload(up["id"], status="failed", error="The account isn't connected. Connect it, then try again.")
            return
        if account["platform"] == facebook.PLATFORM:
            return self._run_facebook(up, account)
        if account["platform"] == instagram.PLATFORM:
            return self._run_instagram(up, account)
        last = {"t": 0.0}

        def progress(sent: int) -> None:
            now = time.monotonic()
            if sent >= up["file_size"] or now - last["t"] > 0.5:
                last["t"] = now
                store.update_upload(up["id"], bytes_sent=sent)
            self.current = {**up, "bytes_sent": sent}

        try:
            video_id = youtube.upload(up, account, progress, self._cancel)
        except youtube.Canceled:
            if self._stop.is_set():  # quitting: carry on next time
                store.update_upload(up["id"], status="queued")
            else:
                store.update_upload(up["id"], status="canceled", session_url=None)
            return
        except youtube.YouTubeError as e:
            log.warning("upload %s failed: %s", up["id"], e.message)
            store.update_upload(up["id"], status="failed", error=e.message)
            return
        store.update_upload(up["id"], status="done", video_id=video_id, bytes_sent=up["file_size"],
                            session_url=None, finished_at=time.time())
        log.info("upload %s done: YouTube video %s", up["id"], video_id)
        if up.get("thumbnail_path"):
            store.update_upload(up["id"], thumbnail_status="waiting", thumbnail_error=None,
                                thumbnail_next=time.time() + THUMB_EVERY)

    def _progress(self, up: dict):
        last = {"t": 0.0}

        def progress(sent: int) -> None:
            now = time.monotonic()
            if sent >= up["file_size"] or now - last["t"] > 0.5:
                last["t"] = now
                store.update_upload(up["id"], bytes_sent=sent)
            self.current = {**up, "bytes_sent": sent}
        return progress

    def _run_facebook(self, up: dict, account: dict) -> None:
        """A reel to a Facebook Page: sent, then published now, at its time or as a draft (facebook.upload_reel). Or a
        post: words, photos or a link (posts.send). Or a wide video (facebook.upload_video)."""
        send = {"post": posts.send, "video": facebook.upload_video}.get(up.get("post_as"), facebook.upload_reel)
        try:
            video_id = send(up, account, self._progress(up), self._cancel)
        except facebook.Canceled:
            if self._stop.is_set():  # quitting: carry on next time, from what Facebook has
                store.update_upload(up["id"], status="queued")
            else:
                store.update_upload(up["id"], status="canceled", session_url=None)
            return
        except facebook.FacebookError as e:
            log.warning("upload %s failed: %s", up["id"], e.message)
            store.update_upload(up["id"], status="failed", error=e.message)
            return
        store.update_upload(up["id"], status="done", video_id=video_id, bytes_sent=up["file_size"],
                            session_url=None, finished_at=time.time())
        log.info("upload %s done: Facebook %s %s", up["id"], up.get("post_as") or "reel", video_id)
        if up.get("thumbnail_path") and up.get("post_as") != "story":
            store.update_upload(up["id"], thumbnail_status="waiting", thumbnail_error=None, thumbnail_next=time.time() + 5)

    def _run_instagram(self, up: dict, account: dict) -> None:
        """A reel to Instagram: sent and processed, then published now or, back in the queue, at its time
        (instagram.upload_reel; store.claim_next_upload takes it again then)."""
        try:
            media_id = instagram.upload_reel(up, account, self._progress(up), self._cancel)
        except instagram.Waiting:
            store.update_upload(up["id"], status="queued", bytes_sent=up["file_size"])
            log.info("upload %s sent to Instagram; it is published at its time", up["id"])
            return
        except facebook.Canceled:
            if self._stop.is_set():
                store.update_upload(up["id"], status="queued")
            else:
                store.update_upload(up["id"], status="canceled", session_url=None)
            return
        except facebook.FacebookError as e:
            log.warning("upload %s failed: %s", up["id"], e.message)
            store.update_upload(up["id"], status="failed", error=e.message)
            return
        store.update_upload(up["id"], status="done", video_id=media_id, bytes_sent=up["file_size"],
                            session_url=None, finished_at=time.time())
        log.info("upload %s done: Instagram post %s", up["id"], media_id)

    def _thumbnail(self, up: dict) -> None:
        """Set a finished upload's thumbnail once YouTube or Facebook says the video is processed; look again later
        if not."""
        account = store.get_account(up["account_id"])
        path = Path(up.get("thumbnail_path") or "")

        def fail(msg: str) -> None:
            log.warning("thumbnail of upload %s: %s", up["id"], msg)
            store.update_upload(up["id"], thumbnail_status="failed", thumbnail_error=msg, thumbnail_next=None)

        if up["thumbnail_status"] == "set":  # on Facebook, and maybe replaced since
            if account and account["status"] == "connected" and path.is_file():
                return self._cover_again(up, account, path)
            return store.update_upload(up["id"], thumbnail_next=None)
        if not account or account["status"] != "connected":
            return fail("The channel isn't connected. Connect it, then send the thumbnail again.")
        if not path.is_file():
            return fail("The thumbnail picture isn't there any more. Make it again, then send it.")
        young = time.time() - (up.get("finished_at") or 0) < THUMB_GIVE_UP
        try:
            if account["platform"] == facebook.PLATFORM:
                state = facebook.cover_state(account, up["video_id"])
                if state == "failed":
                    return fail("Facebook couldn't process the video, so its cover can't be set.")
                if state == "processing" and young:
                    store.update_upload(up["id"], thumbnail_next=time.time() + THUMB_EVERY)
                    return None
                facebook.set_cover(account, up["video_id"], path)
                store.update_upload(up["id"], thumbnail_status="set", thumbnail_error=None, thumbnail_looks=0,
                                    thumbnail_next=time.time() + COVER_LOOKS[0])
                log.info("upload %s: cover set on Facebook", up["id"])
                return None
            state = youtube.processing_status(account, up["video_id"])
            if state in ("failed", "terminated"):
                return fail("YouTube couldn't process the video, so its thumbnail can't be set.")
            if state not in ("succeeded", None) and young:
                store.update_upload(up["id"], thumbnail_next=time.time() + THUMB_EVERY)
                return None
            youtube.set_thumbnail(account, up["video_id"], path)
        except facebook.FacebookError as e:
            if young and facebook.passing(e):
                store.update_upload(up["id"], thumbnail_next=time.time() + 60)
                return None
            return fail(e.message)
        except youtube.YouTubeError as e:
            return fail(e.message)
        except OSError as e:
            return fail(f"Couldn't read the thumbnail: {e}")
        except Exception as e:  # the internet dropped while sending, say: the queue must go on
            log.exception("thumbnail of upload %s", up["id"])
            return fail(f"The thumbnail couldn't be sent ({type(e).__name__}). Check the internet connection, then send it again.")
        store.update_upload(up["id"], thumbnail_status="set", thumbnail_error=None, thumbnail_next=None)
        log.info("upload %s: thumbnail set", up["id"])
        return None

    def _cover_again(self, up: dict, account: dict, path: Path) -> None:
        """Facebook can replace a cover it took with a frame of the video (while it still makes the other sizes, or on
        publishing a scheduled reel): look a few times, and after publishing again, and put ours back."""
        looks = (up.get("thumbnail_looks") or 0) + 1
        fields = {"thumbnail_looks": looks, "thumbnail_next": time.time() + COVER_LOOKS[looks] if looks < len(COVER_LOOKS) else None}
        last = fields["thumbnail_next"] is None
        if last and (up.get("publish_at") or 0) > time.time():
            fields.update(thumbnail_looks=0, thumbnail_next=up["publish_at"] + COVER_LOOKS[0])
        try:
            if facebook.cover_shown(account, up["video_id"], path) is False:
                facebook.set_cover(account, up["video_id"], path)
                log.info("upload %s: Facebook had replaced the cover; set again", up["id"])
                if last and fields["thumbnail_next"] is None:
                    fields.update(thumbnail_status="failed", thumbnail_error="Facebook keeps showing a frame of the video "
                                  "instead of the cover. Set it in Meta Business Suite, or try again.")
        except facebook.FacebookError as e:
            log.warning("cover of upload %s: %s", up["id"], e.message)
            if not facebook.passing(e):
                fields["thumbnail_next"] = None
        except Exception:  # the queue must go on
            log.exception("cover of upload %s", up["id"])
        store.update_upload(up["id"], **fields)
