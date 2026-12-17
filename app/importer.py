"""Background folder import: walks big folder trees without blocking the app.

Files are added as they are found (in batches), so analysis can start while the import is still running.
Duration and resolution are read later by the worker, which keeps importing fast on slow USB drives.
"""

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import config, db, media
from .scholars import store as scholars

log = logging.getLogger("analyzer.importer")

BATCH = 500


class ImportBusy(RuntimeError):
    pass


class Importer:
    def __init__(self, on_added: Callable[[], None]) -> None:
        self._on_added = on_added
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self.job: dict | None = None

    def status(self) -> dict | None:
        return dict(self.job) if self.job else None

    def start(self, folder: Path, recursive: bool, limit: int, analyze: bool) -> dict:
        with self._lock:
            if self.job and self.job["state"] == "running":
                raise ImportBusy("An import is already running. Wait for it to finish or stop it first.")
            self._cancel.clear()
            self.job = {
                "folder": str(folder), "recursive": recursive, "limit": limit, "analyze": analyze,
                "state": "running", "found": 0, "added": 0, "already": 0, "error": None,
                "started_at": time.time(), "finished_at": None,
            }
            threading.Thread(target=self._run, args=(folder, recursive, limit, analyze),
                             name="importer", daemon=True).start()
            return dict(self.job)

    def cancel(self) -> None:
        self._cancel.set()

    def _flush(self, batch: list[tuple[str, int | None]], analyze: bool) -> None:
        if not batch:
            return
        self.job["added"] += db.add_videos_bulk(batch, queue_them=analyze)
        batch.clear()
        if analyze:
            self._on_added()

    def _run(self, folder: Path, recursive: bool, limit: int, analyze: bool) -> None:
        job = self.job
        batch: list[tuple[str, int | None]] = []
        try:
            known = db.paths_under(str(folder)) | scholars.all_paths()  # talks are kept out of the footage
            for path in media.iter_videos(folder, recursive, config.VIDEO_EXTENSIONS):
                if self._cancel.is_set():
                    job["state"] = "cancelled"
                    break
                job["found"] += 1
                key = str(path)
                if key in known:
                    job["already"] += 1
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                known.add(key)
                batch.append((key, size))
                if job["added"] + len(batch) >= limit:
                    break
                if len(batch) >= BATCH:
                    self._flush(batch, analyze)
            self._flush(batch, analyze)
            if job["state"] == "running":
                job["state"] = "done"
        except Exception as e:  # report it in the UI instead of dying silently
            log.exception("import failed")
            self._flush(batch, analyze)
            job["state"] = "error"
            job["error"] = str(e)
        finally:
            job["finished_at"] = time.time()
            log.info("import of %s: %s, found %d, added %d, already %d",
                     folder, job["state"], job["found"], job["added"], job["already"])
