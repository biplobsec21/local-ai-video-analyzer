"""Check already-analyzed videos for text on screen, in the background.

Goes through every analyzed video without a `video_text` row (or one from an older rule), reads its saved
frames and records the result; videos with text are discarded (reason 'text') unless the user kept them.
Each video is saved as it's done, so a check that is stopped or interrupted continues where it left off.
New videos are checked by the analysis worker before the model runs (see worker.py).
"""

import logging
import threading
import time

from . import db, screentext

log = logging.getLogger("analyzer.textcheck")

_lock = threading.Lock()
_stop = threading.Event()
_state: dict = {"running": False, "total": 0, "done": 0, "found": 0, "no_frames": 0, "error": None,
                "started_at": None, "finished_at": None}


def state() -> dict:
    with _lock:
        return dict(_state)


def start() -> bool:
    """Start checking. False when a check is already running."""
    with _lock:
        if _state["running"]:
            return False
        _stop.clear()
        _state.update(running=True, total=0, done=0, found=0, no_frames=0, error=None,
                      started_at=time.time(), finished_at=None)
    threading.Thread(target=_run, name="text-check", daemon=True).start()
    return True


def stop() -> None:
    _stop.set()


def _run() -> None:
    try:
        ids = db.text_unchecked(screentext.RULE)
        with _lock:
            _state["total"] = len(ids)
        if not ids:
            return
        with screentext.Reader() as reader:
            for video_id in ids:
                if _stop.is_set():
                    break
                frames = screentext.frame_files(video_id)
                if not frames:
                    with _lock:
                        _state["no_frames"] += 1
                        _state["done"] += 1
                    continue
                result = screentext.check(reader, frames)
                db.save_text_check(video_id, result, screentext.RULE, discard_it=True)
                with _lock:
                    _state["done"] += 1
                    _state["found"] += int(result["has_text"])
        log.info("text check: %d checked, %d with text", _state["done"], _state["found"])
    except Exception as e:  # report it on the page; the next run continues from the checkpoint
        log.exception("text check failed")
        with _lock:
            _state["error"] = str(e)
    finally:
        with _lock:
            _state["running"] = False
            _state["finished_at"] = time.time()
