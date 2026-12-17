"""Works through queued talks one at a time: listen (whisper), then read what was said (Ollama) and find its hooks.

It takes turns with the footage queue and the Reel Generator (gpu.model_lock), follows the same heat settings, and
pauses itself when the drive or Ollama is gone instead of failing every talk."""

import json
import logging
import os
import subprocess
import threading
import time
from pathlib import Path

from .. import analyzer, config, gpu, heat, media, transcribe
from ..worker import COOL_START, AutoPause, Worker
from . import hooks, insight, store

log = logging.getLogger("analyzer.scholars")


SURE = 0.85  # a language Whisper hears this clearly is taken as it is
SAMPLE = 30  # seconds


def makes_sense(path: Path, duration: float | None, language: str) -> tuple[float, bool] | None:
    """How sure Whisper is of a stretch written down in this language, and whether it came out in Latin letters.
    None when it doesn't read like speech: unsure words, hardly any, or the same ones over and over."""
    length = min(SAMPLE, duration or SAMPLE)
    text, sure, tokens = transcribe.sample(path, max(0, ((duration or length) - length) * 0.4), language, SAMPLE)
    if sure < 0.7 or tokens < length * 1.2 or insight.repeats([{"text": text}]):
        return None
    letters = [c for c in text if c.isalpha()]
    return sure, sum(c.isascii() for c in letters) >= len(letters) * 0.7


def languages(path: Path, duration: float | None, usual: str | None) -> list[str | None]:
    """The languages to try, the likeliest first. usual: what this scholar mostly speaks, for when it isn't clear.

    Whisper often takes accented or noisy English for Urdu or Arabic, even when it sounds sure. But other speech
    forced into English gives unsure words, or hardly any, so whether it reads well as English tells them apart."""
    heard = transcribe.languages_heard(path, duration)
    best = sorted(heard, key=heard.get, reverse=True)
    clear = bool(best) and heard[best[0]] >= SURE
    if clear and best[0] == "en":
        return best
    english = makes_sense(path, duration, "en")
    if english and english[1]:
        own = makes_sense(path, duration, best[0]) if clear else None
        if not (own and not own[1] and own[0] > english[0]):
            return ["en", *[x for x in best if x != "en"]]
    if usual and not clear:
        return [usual, *[x for x in best if x != usual]]
    return best or [usual]  # None: Whisper decides


def listen(path: Path, duration: float | None, usual: str | None) -> dict:
    """The whole talk as text. In the wrong language Whisper repeats itself, so then the next likely one is tried."""
    first = None
    for language in languages(path, duration, usual)[:2]:
        speech = transcribe.transcribe(path, max_seconds=0, language=language)
        if not insight.repeats(speech.get("segments") or []):
            return speech
        first = first or speech
    return first


class TalkWorker:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._awake: subprocess.Popen | None = None
        self.current: dict | None = None
        self.cooling = False

    def start(self) -> None:
        threading.Thread(target=self._loop, name="scholars", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._keep_awake(False)

    def wake(self) -> None:
        self._wake.set()

    @property
    def paused(self) -> dict | None:
        reason = store.get_setting("paused")
        return None if reason is None else {"reason": reason or None}

    def pause(self, reason: str = "") -> None:
        store.set_setting("paused", reason)
        log.info("scholars queue paused%s", f": {reason}" if reason else "")

    def resume(self) -> None:
        store.set_setting("paused", None)
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            paused = self.paused is not None
            if not paused and (old := store.next_without_hooks()):  # quick, so before the queue
                self._find_hooks(old)
                continue
            job = None if paused else store.claim_next()
            if not job:
                self._keep_awake(False)
                self._wake.wait(3)
                self._wake.clear()
                continue
            self._keep_awake(True)
            used_model = self._process(job)
            if used_model:
                self._cool_down()

    def _cool_down(self) -> None:
        """Between talks: the rest that is set for the footage queue, longer while the Mac is hot."""
        self.cooling = True
        try:
            self._stop.wait(Worker.rest_seconds())
            since = time.time()
            while Worker.heat_guard() and (heat.level() or 0) >= COOL_START and time.time() - since < 1800:
                if self._stop.wait(10):
                    return
        finally:
            self.cooling = False

    def _keep_awake(self, on: bool) -> None:
        running = self._awake is not None and self._awake.poll() is None
        if on and not running and config.KEEP_AWAKE:
            try:
                self._awake = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            except OSError:
                self._awake = None
        elif not on and running:
            self._awake.terminate()

    def _stage(self, talk_id: int, stage: str, **more) -> None:
        if self.current:
            self.current.update(stage=stage, **more)
        store.set_fields(talk_id, stage=stage)

    def _process(self, job: dict) -> bool:
        """One talk. Returns whether a model ran (then the Mac gets its rest)."""
        talk_id, path = job["id"], Path(job["file_path"])
        self.current = {"id": talk_id, "name": job["title"] or (json.loads(job["origin_json"] or "{}") or {}).get("title")
                        or job["file_name"], "scholar": job["scholar"], "stage": "listening", "started_at": time.time()}
        started = time.perf_counter()
        try:
            segments = json.loads(job["segments_json"]) if job["segments_json"] is not None else None
            speech = None
            duration = job["duration_sec"]
            if segments is None:
                self._check_file(path)
                fp = job["fingerprint"] or media.fingerprint(path)
                if not job["fingerprint"]:
                    store.set_fields(talk_id, fingerprint=fp)
                if original := store.original_of(talk_id, fp):
                    store.set_fields(talk_id, status="copy", stage=None, copy_of=original)
                    return False
                if not duration:
                    duration = media.probe(path)["duration_sec"]
                    store.set_fields(talk_id, duration_sec=duration)
                ok, why = transcribe.available()
                if not ok:
                    raise AutoPause(why)
                with gpu.model_lock:
                    speech = listen(path, duration, job["scholar_language"] or store.usual_language(job["scholar_id"]))
                store.save_speech(talk_id, speech)
                segments = speech.get("segments") or []
            self._stage(talk_id, "reading")

            def part(n: int, total: int) -> None:
                if self.current:
                    self.current.update(part=n, parts=total)

            with gpu.model_lock:
                got = insight.analyze(segments, duration, on_part=part)
                if got:
                    if self.current:
                        self.current["stage"] = "hooks"
                    language = job["language"] if speech is None else speech.get("language")
                    got["hooks"] = hooks.find(path, segments, got["quotes"], duration, language)
            store.save_insight(talk_id, got, config.TEXT_MODEL, int((time.perf_counter() - started) * 1000))
            log.info("read talk %s in %.0fs: %s", job["file_name"], time.perf_counter() - started, got["title"] if got else "nothing said")
        except (AutoPause, analyzer.EngineUnavailable) as e:
            store.set_fields(talk_id, status="queued", stage=None)
            self.pause(str(e))
        except (media.MediaError, transcribe.TranscribeError, analyzer.AnalysisError, OSError) as e:
            log.warning("talk %s: %s", job["file_name"], e)
            store.fail(talk_id, str(e))
        except Exception as e:  # keep the queue alive whatever happens
            log.exception("unexpected error on talk %s", job["file_name"])
            store.fail(talk_id, f"Unexpected error: {e}")
        finally:
            self.current = None
        return True

    def _find_hooks(self, talk: dict) -> None:
        """The hooks of a talk that was read before they were looked for."""
        self.current = {"id": talk["id"], "name": talk["title"], "scholar": talk["scholar"], "stage": "hooks",
                        "started_at": time.time()}
        path = Path(talk["file_path"])
        found: list[dict] = []
        try:
            self._check_file(path)
            quotes = [{"start": q["start_sec"], "end": q["end_sec"]} for q in (store.talk(talk["id"]) or {}).get("quotes", [])]
            with gpu.model_lock:
                found = hooks.find(path, json.loads(talk["segments_json"] or "[]"), quotes, talk["duration_sec"], talk["language"])
        except (AutoPause, analyzer.EngineUnavailable) as e:
            self.pause(str(e))
            return
        except (media.MediaError, analyzer.AnalysisError, OSError) as e:
            log.warning("hooks of talk %s: %s", talk["file_name"], e)
        except Exception:  # keep the queue alive whatever happens
            log.exception("unexpected error finding the hooks of talk %s", talk["file_name"])
        finally:
            self.current = None
        store.save_hooks(talk["id"], found)

    @staticmethod
    def _check_file(path: Path) -> None:
        if path.exists():
            return
        drive = media.volume_root(path)
        if drive and not drive.exists():
            raise AutoPause(f"The drive “{drive.name}” is not connected. Plug it in and press Resume.")
        raise media.MediaError("File not found. It may have been moved or deleted.")
