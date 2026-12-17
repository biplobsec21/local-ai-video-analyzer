"""Listens to the downloads, so that they are found by what is said in them and not only by their title.

Off until it is switched on from the page; then it also takes what is downloaded later. One video at a time, first
those of 15 seconds to 3 minutes: shorter clips mostly have no speech, and a long one takes the time of many. It works like the Scholars queue, which it shares its listening,
its rests and its pauses with, and takes turns with every other AI job (gpu.model_lock)."""

import logging
import threading
import time
from pathlib import Path

from .. import gpu, media, transcribe
from ..scholars import insight
from ..scholars.worker import TalkWorker, listen
from ..worker import AutoPause, Worker
from . import store
from .index import Doc, index

log = logging.getLogger("analyzer.topics")

START, SPEED = 5.0, 0.06  # seconds of work for each video, and for each second of it (measured on an M4 Pro)
FEW = 5  # fewer different words than this is music that was taken for speech


class Listener(TalkWorker):
    def start(self) -> None:
        threading.Thread(target=self._loop, name="topics-listen", daemon=True).start()

    @property
    def on(self) -> bool:
        return store.setting("listen") == "on"

    @property
    def paused(self) -> dict | None:
        return None if self.on else {"reason": store.setting("listen_reason")}

    def pause(self, reason: str = "") -> None:
        store.set_setting("listen", None)
        store.set_setting("listen_reason", reason or None)

    def resume(self) -> None:
        store.forget_failed()
        store.set_setting("listen_reason", None)
        store.set_setting("listen", "on")
        self._wake.set()

    @staticmethod
    def waiting() -> list[Doc]:
        """What was never listened to, in the order it will be."""
        known = store.heard_paths()
        return sorted((d for d in list(index.docs["posts"].values()) if d.extra["path"] not in known),
                      key=lambda d: (not 15 <= (d.extra["seconds"] or 0) <= 180, d.extra["seconds"] or 0))

    def _loop(self) -> None:
        todo: list[Doc] = []
        while not self._stop.is_set():
            try:
                on = self.on
                if on and not todo:
                    index.refresh()
                    todo = self.waiting()
            except Exception:  # the page must not lose its listener to a database that is busy
                log.exception("could not look for downloads to listen to")
                on = False
            if not on or not todo:
                todo = []
                self._keep_awake(False)
                self._wake.wait(20 if on else 5)
                self._wake.clear()
                continue
            self._keep_awake(True)
            d = todo.pop(0)
            if self._listen(d):
                self._cool_down()
            else:
                todo = []  # paused, or something to look at again

    def _listen(self, d: Doc) -> bool:
        path, seconds = Path(d.extra["path"]), d.extra["seconds"]
        self.current = {"id": d.id, "name": d.extra["title"], "started_at": time.time()}
        try:
            if path.as_posix() in store.heard_paths():
                return True
            self._check_file(path)
            ok, why = transcribe.available()
            if not ok:
                raise AutoPause(why or "Speech to text is not set up.")
            with gpu.model_lock:
                if self._stop.is_set() or not self.on:  # it may have waited long for its turn
                    return False
                started = time.perf_counter()
                speech = listen(path, seconds, None) or {}
                took = time.perf_counter() - started
            segments = speech.get("segments") or []
            words = {w for s in segments for w in str(s.get("text") or "").lower().split()}
            if insight.repeats(segments) or len(words) < FEW:  # lost in music
                segments = []
            store.save_heard(str(path), segments, speech.get("language") if segments else None, seconds, took)
        except AutoPause as e:
            self.pause(str(e))
            return False
        except (media.MediaError, transcribe.TranscribeError, OSError) as e:
            log.warning("download %s: %s", path.name, e)
            store.save_heard(str(path), [], None, seconds, 0, error=str(e) or "It could not be read.")
        except Exception as e:  # keep going whatever happens
            log.exception("unexpected error listening to %s", path.name)
            store.save_heard(str(path), [], None, seconds, 0, error=f"Unexpected error: {e}")
        finally:
            self.current = None
        return True

    def status(self) -> dict:
        """For the page: how far it is and how long the rest takes (without the turns of other jobs)."""
        left = self.waiting()
        n = store.heard_counts()
        thought = n["videos"] * START + n["seconds"] * SPEED
        pace = n["took"] / thought if n["videos"] >= 10 else 1.0  # how this Mac does it
        paused = self.paused
        return {"on": paused is None, "reason": paused and paused["reason"], "left": len(left), "done": n["videos"] + n["failed"],
                "speech": n["speech"], "failed": n["failed"], "current": self.current and self.current["name"], "resting": self.cooling,
                "seconds_left": round(sum((START + (d.extra["seconds"] or 0) * SPEED) * pace + Worker.rest_seconds() for d in left))}


listener = Listener()
