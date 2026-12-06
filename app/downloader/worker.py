"""Downloads queued videos one at a time in the background, with a short gap between them."""

import logging
import threading
import time
from pathlib import Path

from . import platforms, store
from .common import FetchError, download

log = logging.getLogger(__name__)
GAP_SECONDS = 1.5  # between videos, to go easy on the site
SAVED_EXTS = (".mp4", ".jpg", ".jpeg", ".png", ".gif", ".webp")  # a saved video or image pin


class DownloadWorker:
    def __init__(self) -> None:
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.paused = False
        self.pause_reason: str | None = None
        self.current: dict | None = None  # the video being downloaded, with its progress

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="downloader", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def pause(self, reason: str | None = None) -> None:
        self.paused, self.pause_reason = True, reason

    def resume(self) -> None:
        self.paused, self.pause_reason = False, None
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.paused:
                self._wake.wait(5)
                self._wake.clear()
                continue
            item = store.claim_next()
            if not item:
                self._wake.wait(10)
                self._wake.clear()
                continue
            try:
                self._download(item)
            except Exception:
                log.exception("Download of %s failed", item["media_id"])
                store.finish_item(item["id"], "failed", error="Something went wrong (see the engine log)")
            finally:
                self.current = None
            self._stop.wait(GAP_SECONDS)

    def _download(self, item: dict) -> None:
        location, folder = Path(item["location"]), Path(item["folder"])
        if not location.is_dir():
            # drive unplugged or folder gone: wait instead of failing every video
            store.requeue(item["id"])
            self.pause(f"The download folder isn't available: {location} (is the drive connected?)")
            return
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"[{item['media_id']}].mp4"
        there = next((f for f in (dest.with_suffix(e) for e in SAVED_EXTS) if f.is_file()), None)
        if there:
            store.finish_item(item["id"], "skipped", file_path=str(there), file_size=there.stat().st_size,
                              note="Already in the folder")
            return
        existing = store.saved_elsewhere(item["platform"], item["media_id"])
        if existing:
            store.finish_item(item["id"], "skipped", file_path=existing, note="Saved before")
            return

        self.current = {"item_id": item["id"], "batch_id": item["batch_id"], "media_id": item["media_id"],
                        "stage": "Finding the video", "bytes": 0, "total": None, "started": time.time()}
        site = platforms.get(item["platform"])

        def progress(done: int, total: int | None) -> None:
            if self.current:
                self.current["bytes"], self.current["total"] = done, total

        def stage(text: str) -> None:
            if self.current:
                self.current.update(stage=text, bytes=0, total=None)

        try:
            if hasattr(site, "save"):  # the site downloads the file itself (YouTube: video and sound joined)
                self.current["stage"] = "Downloading the video"
                info = site.save(item["media_id"], item["page_url"], dest, progress, stage)
                size, quality = info["file_size"], info["quality"]
                dest = Path(info.get("file_path") or dest)  # e.g. [id].jpg for an image pin
            else:
                info = site.video_info(item["media_id"], item["page_url"])
                quality = info["quality"]
                stage(f"Downloading ({quality})")
                size = download(info["url"], dest, progress, info["headers"])
        except FetchError as e:
            store.finish_item(item["id"], "failed", error=str(e))
            return
        except OSError as e:
            store.finish_item(item["id"], "failed", error=f"Could not save the file: {e.strerror or e}")
            return
        store.finish_item(item["id"], "done", file_path=str(dest), file_size=size, quality=quality,
                          duration_ms=info["duration_ms"], title=info["title"], error=None)
