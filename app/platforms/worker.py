"""Platforms' upload queue: one upload at a time, in its own thread.

An upload cut off by quitting the app is queued again on the next start (store.init) and carries on from what the
platform says it already has. Between uploads it sets the custom thumbnails of finished ones, once YouTube has
processed each video (a Short's thumbnail may not be applied before that).
"""

import logging
import threading
import time
from pathlib import Path

from . import facebook, instagram, store, youtube

log = logging.getLogger("platforms.worker")
THUMB_EVERY = 20          # seconds between looks at a video still processing
THUMB_GIVE_UP = 2 * 3600  # after this long processing, stop waiting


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
        """A reel to a Facebook Page: sent, then published now, at its time or as a draft (facebook.upload_reel)."""
        try:
            video_id = facebook.upload_reel(up, account, self._progress(up), self._cancel)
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
        """Set a finished upload's thumbnail once YouTube says the video is processed; look again later if not."""
        account = store.get_account(up["account_id"])
        path = Path(up.get("thumbnail_path") or "")

        def fail(msg: str) -> None:
            log.warning("thumbnail of upload %s: %s", up["id"], msg)
            store.update_upload(up["id"], thumbnail_status="failed", thumbnail_error=msg, thumbnail_next=None)

        if not account or account["status"] != "connected":
            return fail("The channel isn't connected. Connect it, then send the thumbnail again.")
        if not path.is_file():
            return fail("The thumbnail picture isn't there any more. Make it again, then send it.")
        try:
            state = youtube.processing_status(account, up["video_id"])
            if state in ("failed", "terminated"):
                return fail("YouTube couldn't process the video, so its thumbnail can't be set.")
            if state not in ("succeeded", None) and time.time() - (up.get("finished_at") or 0) < THUMB_GIVE_UP:
                store.update_upload(up["id"], thumbnail_next=time.time() + THUMB_EVERY)
                return None
            youtube.set_thumbnail(account, up["video_id"], path)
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
