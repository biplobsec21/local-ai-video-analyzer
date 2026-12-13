"""Background queue: analyzes one video at a time so the model has the GPU to itself.

Built for long unattended runs (days, 100K videos):
- pause / resume (remembered across restarts) and cancel
- failed videos are retried automatically, up to config.MAX_ATTEMPTS tries
- copies of a video that is already in the library are discarded, not analyzed again
- videos with text on screen (captions, titles, watermarks) are discarded before the model runs, when the
  "check new videos for text" setting is on (default)
- if the drive is unplugged or Ollama stops, the queue pauses itself instead of failing every video
- the Mac is kept from idle-sleeping while the queue runs
- heat: waits for the Mac to cool down when macOS reports it is hot, and can rest between videos
"""

import json
import logging
import os
import subprocess
import threading
import time
from pathlib import Path

from . import analyzer, config, db, gpu, heat, media, screentext, seo, transcribe

log = logging.getLogger("analyzer.worker")


# Heat guard: start waiting at this macOS thermal pressure level ("heavy": the Mac is slowing itself down)…
COOL_START = heat.HOT
# …and carry on once it is back to normal, or after this long at "moderate" (some Macs stay there under load).
COOL_MAX_WARM_SECONDS = 10 * 60


class AutoPause(Exception):
    """Stop the queue: something outside the video is wrong (drive gone, Ollama down)."""


class Worker:
    def __init__(self) -> None:
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._awake_proc: subprocess.Popen | None = None
        self.current: dict | None = None
        # Set while waiting between videos: {"reason": "heat" | "rest", "since", "until", "level"}.
        self.cooling: dict | None = None
        self._skip = threading.Event()  # "Continue now": end the current wait
        self._worked = False  # a video was just processed: rest before the next one
        # The current (or last) run of the queue, for the progress bar. Reset when work starts after idling.
        self.batch: dict = self._new_batch(None)

    @staticmethod
    def _new_batch(started_at: float | None) -> dict:
        return {"done": 0, "failed": 0, "duplicates": 0, "text": 0, "retried": 0, "started_at": started_at,
                "finished_at": None}

    # ---------- control ----------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="analyzer-worker", daemon=True)
        self._thread.start()
        threading.Thread(target=self._backfill_fingerprints, name="fingerprints", daemon=True).start()

    def _backfill_fingerprints(self) -> None:
        """Fingerprint analyzed videos from before fingerprints existed, so their copies get matched."""
        done = 0
        for video_id, file_path in db.missing_fingerprints():
            if self._stop.is_set():
                return
            try:
                db.set_fingerprint(video_id, media.fingerprint(Path(file_path)))
                done += 1
            except OSError:
                continue  # file or drive not available right now; tried again next start
        if done:
            log.info("fingerprinted %d earlier videos", done)

    def stop(self) -> None:
        self._stop.set()
        self._skip.set()
        self._wake.set()
        self._keep_awake(False)

    def wake(self) -> None:
        self._wake.set()

    @property
    def paused(self) -> dict | None:
        if db.get_setting("paused") != "1":
            return None
        return {"reason": db.get_setting("pause_reason"), "auto": db.get_setting("pause_auto") == "1"}

    def pause(self, reason: str | None = None, auto: bool = False) -> None:
        db.set_setting("paused", "1")
        db.set_setting("pause_reason", reason)
        db.set_setting("pause_auto", "1" if auto else "0")
        log.info("queue paused%s", f": {reason}" if reason else "")

    def resume(self) -> None:
        db.set_setting("paused", None)
        db.set_setting("pause_reason", None)
        db.set_setting("pause_auto", None)
        self._wake.set()

    def skip_cooling(self) -> None:
        """Stop waiting (cool-down or rest) and start the next video now."""
        self._skip.set()

    # ---------- heat ----------

    @staticmethod
    def heat_guard() -> bool:
        return db.get_setting("heat_guard") != "0"  # on unless turned off

    @staticmethod
    def rest_seconds() -> int:
        try:
            return max(0, min(int(db.get_setting("rest_seconds") or 0), 300))
        except ValueError:
            return 0

    def _wait(self, seconds: float) -> bool:
        """Wait, but stop early for quit, "Continue now" or Pause. True if the whole time passed."""
        end = time.time() + seconds
        while time.time() < end:
            if self._stop.is_set() or self._skip.is_set() or self.paused:
                return False
            self._skip.wait(min(1.0, end - time.time()))
        return True

    def _cool_down(self) -> None:
        """Before the next video: wait while the Mac is hot, then rest if a rest is set."""
        self._skip.clear()
        rest = self._worked
        self._worked = False
        try:
            level = heat.level() if self.heat_guard() else None
            if level is not None and level >= COOL_START:
                since = time.time()
                log.info("Mac is %s: waiting for it to cool down", heat.label(level))
                while True:
                    self.cooling = {"reason": "heat", "since": since, "until": None, "level": level}
                    if not self._wait(5):
                        break
                    level = heat.level()
                    if level is None or level == heat.NORMAL:
                        break
                    if level < COOL_START and time.time() - since > COOL_MAX_WARM_SECONDS:
                        break
                log.info("cool-down over after %.0fs (Mac is %s)", time.time() - since, heat.label(level))
            seconds = self.rest_seconds() if rest else 0
            if seconds and not self._skip.is_set():
                now = time.time()
                self.cooling = {"reason": "rest", "since": now, "until": now + seconds, "level": heat.level()}
                self._wait(seconds)
        finally:
            self.cooling = None

    # ---------- loop ----------

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.paused:
                self._keep_awake(False)
                self._sleep()
                continue
            if db.has_work():
                self._cool_down()
                if self.paused or self._stop.is_set():
                    continue
            job = db.claim_next()
            if job is None:
                # Analysis queue is empty: "Transcribe again" jobs next, then captions.
                audio_job = db.claim_next_transcription()
                if audio_job:
                    self._keep_awake(True)
                    with gpu.model_lock:  # take turns with the Reel Generator
                        self._transcribe_job(audio_job)
                    self._worked = True
                    continue
                caption_job = db.claim_next_caption()
                if caption_job:
                    self._keep_awake(True)
                    with gpu.model_lock:
                        self._write_captions(caption_job)
                    continue
                if self.batch["started_at"] and not self.batch["finished_at"]:
                    self.batch["finished_at"] = time.time()
                self._keep_awake(False)
                self._sleep()
                continue
            if not self.batch["started_at"] or self.batch["finished_at"]:
                self.batch = self._new_batch(time.time())
            self._keep_awake(True)
            with gpu.model_lock:
                outcome = self._process(job)
            if outcome in self.batch:
                self.batch[outcome] += 1
            # Discarded copies used no model time, so they need no rest.
            self._worked = outcome in ("done", "retried", "failed")

    def _sleep(self) -> None:
        self._wake.wait(2)
        self._wake.clear()

    def _keep_awake(self, on: bool) -> None:
        """Run macOS `caffeinate` while working so a days-long run isn't stopped by idle sleep."""
        if not config.KEEP_AWAKE:
            return
        running = self._awake_proc is not None and self._awake_proc.poll() is None
        if on and not running:
            try:
                # -i: no idle sleep; -w: exit by itself if this app process dies.
                self._awake_proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            except OSError:
                self._awake_proc = None
        elif not on and running:
            self._awake_proc.terminate()
            self._awake_proc = None

    def _set_stage(self, video_id: int, stage: str) -> None:
        if self.current:
            self.current["stage"] = stage
        db.set_stage(video_id, stage)

    # ---------- one video ----------

    def _process(self, job: dict) -> str:
        """Analyze one video. Returns done | duplicates | text | retried | failed | paused."""
        video_id = job["id"]
        path = Path(job["file_path"])
        self.current = {"id": video_id, "file_name": job["file_name"], "stage": "frames", "started_at": time.time()}
        started = time.perf_counter()
        try:
            self._check_file(path)

            # "Analyze anyway" (keep_anyway) skips the copy check.
            keep = bool(job.get("keep_anyway"))

            # Same bytes as a video already in the library? Discard it: no need to analyze it twice.
            fp = job["fingerprint"] or media.fingerprint(path)
            if not job["fingerprint"]:
                db.set_fingerprint(video_id, fp)
            original = None if keep else db.find_original(fp, video_id)
            if original:
                db.discard(video_id, "duplicate", duplicate_of=original["id"])
                if not job["duration_sec"]:
                    db.update_probe(video_id, original)
                log.info("discarded %s: copy of #%d", job["file_name"], original["id"])
                return "duplicates"

            duration, width, height = job["duration_sec"], job["width"], job["height"]
            if not duration or not width:
                info = media.probe(path)
                db.update_probe(video_id, info)
                duration, width, height = info["duration_sec"], info["width"], info["height"]

            frames = media.extract_frames(
                path, config.FRAMES_DIR / str(video_id), duration, config.FRAME_COUNT, config.FRAME_MAX_SIDE
            )
            images, sheet_of = frames, None
            if config.FRAME_LAYOUT == "sheet" and len(frames) > 1:
                columns = 2 if len(frames) <= 4 else 3
                images = [media.contact_sheet(frames, frames[0].parent / "sheet.jpg", columns=columns)]
                sheet_of = len(frames)

            # Text on screen (captions, titles, watermarks)? Set it aside before spending model time on it.
            if self._text_discarded(video_id, frames, job["file_name"]):
                return "text"

            # Listen: transcribe speech so the model knows what is said, not only what is seen.
            # A transcript the user edited by hand is kept (only "Transcribe again" replaces it).
            speech = db.edited_transcript(video_id)
            if speech is None and transcribe.available()[0]:
                self._set_stage(video_id, "audio")
                try:
                    speech = transcribe.transcribe(path)
                except transcribe.TranscribeError as e:
                    speech = {"status": "failed", "error": str(e), "text": ""}
                    log.warning("transcription failed for %s: %s", job["file_name"], e)
                db.save_transcript(video_id, speech)

            self._set_stage(video_id, "vision")
            result, _metrics = analyzer.run_model(images, duration, width, height, sheet_of=sheet_of,
                                                  speech=speech if speech and speech.get("text") else None)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            db.save_analysis(video_id, result, config.VISION_MODEL, len(frames), elapsed_ms)
            if self._auto_captions():
                db.queue_captions(ids=[video_id])
            log.info("analyzed %s in %.1fs -> %s/%s", job["file_name"], elapsed_ms / 1000,
                     result["category"], result["subcategory"])
            return "done"
        except (AutoPause, analyzer.EngineUnavailable) as e:
            db.put_back(video_id)
            self.pause(str(e), auto=True)
            return "paused"
        except (media.MediaError, analyzer.AnalysisError, OSError) as e:
            return self._fail(job, str(e))
        except Exception as e:  # keep the queue alive whatever happens
            log.exception("unexpected error on %s", job["file_name"])
            return self._fail(job, f"Unexpected error: {e}")
        finally:
            self.current = None

    def _text_discarded(self, video_id: int, frames: list[Path], name: str) -> bool:
        if not text_check_on() or db.text_kept(video_id):
            return False
        try:
            with screentext.Reader() as reader:
                result = screentext.check(reader, frames)
        except Exception as e:  # noqa: BLE001 (the check is a filter: never let it stop the analysis)
            log.warning("text check skipped for %s: %s", name, e)
            return False
        if db.save_text_check(video_id, result, screentext.RULE, discard_it=True):
            log.info("discarded %s: text on screen", name)
            return True
        return False

    # ---------- transcribe again (speech only) ----------

    def _transcribe_job(self, job: dict) -> None:
        video_id = job["id"]
        path = Path(job["file_path"])
        self.current = {"id": video_id, "file_name": job["file_name"], "stage": "transcribe", "started_at": time.time()}
        try:
            self._check_file(path)
            try:
                result = transcribe.transcribe(path)
            except transcribe.TranscribeError as e:
                result = {"status": "failed", "error": str(e), "text": ""}
            db.finish_transcription(video_id, result)
            log.info("transcribed %s again: %s %s", job["file_name"], result.get("status"), result.get("language") or "")
        except AutoPause as e:
            db.finish_transcription(video_id, None)
            self.pause(str(e), auto=True)
        except media.MediaError as e:
            db.finish_transcription(video_id, {"status": "failed", "error": str(e), "text": ""})
        except Exception as e:  # keep the queue alive whatever happens
            log.exception("unexpected error transcribing %s", job["file_name"])
            db.finish_transcription(video_id, {"status": "failed", "error": f"Unexpected error: {e}", "text": ""})
        finally:
            self.current = None

    # ---------- captions ----------

    @staticmethod
    def _auto_captions() -> bool:
        return db.get_setting("auto_captions") == "1"

    def _write_captions(self, job: dict) -> None:
        video_id = job["id"]
        self.current = {"id": video_id, "file_name": job["file_name"], "stage": "captions", "started_at": time.time()}
        try:
            # A copy uses its original's captions when they exist.
            if job["duplicate_of"]:
                original = db.captions_of(job["duplicate_of"])
                if original:
                    db.save_captions(video_id, original)
                    return
            analysis = json.loads(job["analysis_json"] or "null")
            if not analysis:
                db.caption_failure(video_id, "Analyze the video first")
                return
            # With speech, the title is written from what is said, in the spoken language.
            speech = None
            if job.get("audio_status") == "speech" and job.get("transcript_json"):
                speech = json.loads(job["transcript_json"])
            captions, metrics = seo.write(analysis, speech=speech)
            db.save_captions(video_id, captions)
            log.info("captions for %s in %.1fs", job["file_name"], metrics["model_s"])
        except analyzer.EngineUnavailable as e:
            db.put_back_caption(video_id)
            self.pause(str(e), auto=True)
        except analyzer.AnalysisError as e:
            db.caption_failure(video_id, str(e))
        except Exception as e:  # keep the queue alive whatever happens
            log.exception("unexpected error writing captions for %s", job["file_name"])
            db.caption_failure(video_id, f"Unexpected error: {e}")
        finally:
            self.current = None

    def _check_file(self, path: Path) -> None:
        if path.exists():
            return
        drive = media.volume_root(path)
        if drive and not drive.exists():
            raise AutoPause(f"The drive “{drive.name}” is not connected. Plug it in and press Resume.")
        raise media.MediaError("File not found. It may have been moved or deleted.")

    def _fail(self, job: dict, error: str) -> str:
        retried = db.record_failure(job["id"], error, config.MAX_ATTEMPTS)
        log.warning("%s %s: %s", "retrying" if retried else "failed", job["file_name"], error)
        return "retried" if retried else "failed"


def text_check_on() -> bool:
    """Check new videos for text on screen before analyzing them (setting "text_check", on by default)."""
    return db.get_setting("text_check") != "0"
