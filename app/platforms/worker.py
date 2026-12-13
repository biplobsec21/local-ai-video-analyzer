"""Platforms' upload queue: one upload at a time, in its own thread.

An upload cut off by quitting the app is queued again on the next start (store.init) and carries on from what the
platform says it already has.
"""

import logging
import threading
import time

from . import store, youtube

log = logging.getLogger("platforms.worker")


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
