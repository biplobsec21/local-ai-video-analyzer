"""Reel Generator's background queue: one job at a time, in its own thread.

transcribe -> (automatically) suggest -> project ready to edit; export jobs wait behind those, and "seo" jobs
(YouTube SEO for many reels at once) come last and never change a reel's stage.
Work that runs a model (whisper, Ollama) holds gpu.model_lock, so it takes turns with the analyzer queue.
Jobs cut off by quitting the app run again on the next start (store.init).
"""

import logging
import threading
import time
from pathlib import Path

from .. import analyzer, gpu, media, transcribe
from . import effects, framing, matcher, render, store, timeline
from . import seo as reel_seo
from . import transcript as tx

log = logging.getLogger("reelgen.worker")

# Waiting for Ollama: try again after 30 s, then less and less often, up to every 5 minutes.
RETRY_SECONDS = (30, 60, 120, 300)


class ReelWorker:
    def __init__(self) -> None:
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self.current: dict | None = None
        self._ai_failures = 0

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="reel-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._cancel.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def cancel(self, job_id: int) -> bool:
        """Stop a job: a waiting one is just marked canceled; the running export is stopped."""
        if store.cancel_queued(job_id):
            return True
        if self.current and self.current["id"] == job_id:
            self._cancel.set()
            return True
        return False

    # ---------- loop ----------

    def _loop(self) -> None:
        while not self._stop.is_set():
            job = store.claim_next_job()
            if job is None:
                self._wake.wait(2)
                self._wake.clear()
                continue
            self.current = job
            self._cancel.clear()
            try:
                getattr(self, f"_{job['kind']}")(job)
            except Exception as e:  # keep the queue alive whatever happens
                log.exception("reel job %s failed", job["id"])
                try:
                    store.finish_job(job["id"], "failed", f"Unexpected error: {e}")
                    if job["kind"] not in ("export", "seo"):
                        self._set_stage(job["project_id"], "failed", f"Unexpected error: {e}")
                except Exception:
                    log.exception("could not record the failure of reel job %s", job["id"])
            finally:
                self.current = None

    @staticmethod
    def _set_stage(project_id: int, stage: str, note: str | None = None) -> None:
        try:
            store.set_stage(project_id, stage, note)
        except KeyError:
            pass  # the project was deleted meanwhile

    # ---------- transcribe ----------

    def _transcribe(self, job: dict) -> None:
        project = store.get_project(job["project_id"])
        if not project:
            store.finish_job(job["id"], "canceled")
            return
        ok, reason = transcribe.available()
        if not ok:
            store.finish_job(job["id"], "failed", reason)
            self._set_stage(project["id"], "failed", reason)
            return
        self._set_stage(project["id"], "transcribing")
        params = job.get("params") or {}
        if params.get("cut") and not (project["audio_path"] and Path(project["audio_path"]).is_file()):
            from ..scholars import reel  # here: it imports this package's routes, which import this module

            store.update_job(job["id"], step="Cutting the video")
            try:
                reel.cut_for(project["id"], Path(params["cut"]["source"]), [tuple(p) for p in params["cut"]["parts"]])
            except (media.MediaError, OSError) as e:
                store.finish_job(job["id"], "failed", str(e))
                self._set_stage(project["id"], "failed", f"The video could not be cut: {e}")
                return
            project = store.get_project(project["id"])
            if not project:
                store.finish_job(job["id"], "canceled")
                return
        store.update_job(job["id"], step="Listening")
        try:
            with gpu.model_lock:
                result = tx.run(Path(project["audio_path"]), params.get("language"))
        except transcribe.TranscribeError as e:
            store.finish_job(job["id"], "failed", str(e))
            self._set_stage(project["id"], "failed", str(e))
            return
        result = tx.normalize(result, project["duration"])
        if not store.get_project(project["id"]):
            store.finish_job(job["id"], "canceled")
            return
        speech = result["status"] == "speech"
        own = effects.clean_settings(project.get("settings"))["footage"]["original"]
        if own:  # the reel keeps its own video: transcribed for its subtitles and SEO, no footage is matched
            fields = {"timeline": timeline.original(project["duration"]), "stage": "ready",
                      "note": None if speech else "No speech found: add subtitles and text by hand"}
        else:
            fields = {"timeline": [] if not speech else None, "stage": "transcribed" if speech else "ready",
                      "note": None if speech else "No speech found: add footage and text by hand"}
        store.update_project(project["id"], {
            "transcript": result, "language": result.get("language"), "language_name": result.get("language_name"),
            "keywords": None, **fields,
        })
        store.save_suggestions(project["id"], {}, replace_all=True)
        store.finish_job(job["id"], "done")
        log.info("transcribed reel %s: %s, %d segments", project["id"], result["status"], len(result["segments"]))
        if speech and not own:
            store.add_job(project["id"], "suggest", {"replace_manual": True})

    # ---------- suggest ----------

    def _suggest(self, job: dict) -> None:
        project = store.get_project(job["project_id"])
        if not project:
            store.finish_job(job["id"], "canceled")
            return
        params = job.get("params") or {}
        only = params.get("segment")
        replace_manual = bool(params.get("replace_manual"))
        segments = (project.get("transcript") or {}).get("segments") or []
        self._set_stage(project["id"], "suggesting")
        store.update_job(job["id"], step="Finding footage")
        settings = effects.clean_settings(project.get("settings"))
        wanted = None if only is None else {int(only)}
        # "rerank" (the footage focus changed): score the keywords the model already gave, without asking it again
        cached = project.get("keywords") or []
        targets = range(len(segments)) if wanted is None else sorted(wanted)
        reuse = params.get("rerank") and len(cached) >= len(segments) and all(cached[i] for i in targets)
        try:
            if reuse:
                found = {i: cached[i] for i in targets}
            else:
                with gpu.model_lock:
                    found = matcher.keywords(segments, wanted)
        except analyzer.EngineUnavailable as e:
            wait = RETRY_SECONDS[min(self._ai_failures, len(RETRY_SECONDS) - 1)]
            self._ai_failures += 1
            reason = f"Waiting for the AI model: {e}"
            store.retry_job_later(job["id"], wait, reason)
            self._set_stage(project["id"], "transcribed", reason)
            return
        except analyzer.AnalysisError as e:
            store.finish_job(job["id"], "failed", str(e))
            self._set_stage(project["id"], "ready", f"Footage suggestions failed: {e}. Search the library instead.")
            return
        self._ai_failures = 0

        slots = timeline.slots(segments, project["duration"])
        focus = matcher.focus_videos(settings["footage"])
        ranked = {i: matcher.rank(info, settings["aspect"], slots[i][1] - slots[i][0], focus=focus,
                                  only=settings["footage"]["only"], seed=project["id"] * 1000 + i)
                  for i, info in found.items()}

        # The project may have been edited while the model was working: apply to the newest version.
        project = store.get_project(project["id"])
        if not project:
            store.finish_job(job["id"], "canceled")
            return
        keywords = project.get("keywords") or [None] * len(segments)
        keywords = (keywords + [None] * len(segments))[:len(segments)]
        for i, info in found.items():
            keywords[i] = info
        store.save_suggestions(project["id"], ranked, replace_all=wanted is None)

        # a reel that keeps its own video: suggestions are offered, its timeline is never rebuilt
        own = effects.clean_settings(project.get("settings"))["footage"]["original"]
        clips = None if params.get("rebuild") and not own else project.get("timeline")
        if not clips:
            picks = matcher.pick(ranked, len(segments), {})
            clips = timeline.build(segments, project["duration"], picks)
        else:
            # Hand-picked clips stay (unless replace_manual); the other clips of their segment get a
            # different video. Segments outside this refresh keep what they have.
            avoid: dict[int, set[int]] = {}
            if not replace_manual:
                for c in clips:
                    if c.get("manual") and c.get("segment") is not None:
                        avoid.setdefault(c["segment"], set()).add(c["video_id"])
            current = {c["segment"]: c["video_id"] for c in clips if c.get("segment") is not None}
            prior = {i: v for i, v in current.items() if wanted is not None and i not in wanted}
            picks = matcher.pick(ranked, len(segments), prior, avoid)
            for c in clips:
                seg = c.get("segment")
                if seg is None or seg not in picks or (wanted is not None and seg not in wanted):
                    continue
                if c.get("manual") and not replace_manual:
                    continue
                c["video_id"], c["in_point"], c["manual"] = picks[seg], 0.0, False
                c.update(framing.DEFAULT)  # a crop or zoom made for the footage it had
            clips = timeline.normalize(clips, project["duration"])
        empty = [i for i in found if not ranked.get(i)]
        note = (f"No library footage matched {len(empty)} of {len(segments)} segments: search the library for them."
                if empty else None)
        if focus is not None and not focus:
            note = "No analyzed footage is in the chosen categories or topics: change the footage focus."
        store.update_project(project["id"], {"keywords": keywords, "timeline": clips, "stage": "ready", "note": note})
        store.finish_job(job["id"], "done")
        log.info("footage suggested for reel %s (%d segments)", project["id"], len(found))

    # ---------- seo ----------

    def _seo(self, job: dict) -> None:
        """Write a reel's YouTube SEO once its transcript and footage are ready (as the SEO panel's "Write SEO")."""
        project = store.get_project(job["project_id"])
        if not project:
            store.finish_job(job["id"], "canceled")
            return
        params = job.get("params") or {}
        if store.has_job(project["id"], "transcribe") or store.has_job(project["id"], "suggest"):
            store.retry_job_later(job["id"], 15, "Writes the SEO once the transcript and footage are ready")
            return
        if (project.get("transcript") or {}).get("status") == "no_speech":
            store.finish_job(job["id"], "failed", "No speech in this reel: SEO is written from what is said")
            return
        current = store.seo_get(project["id"])
        if current and current.get("title") and not params.get("overwrite"):
            store.finish_job(job["id"], "done")  # written meanwhile, in the SEO panel
            return
        store.update_job(job["id"], step="Writing SEO")
        try:
            reel_seo.run(project, "all", "", params.get("language") or "auto", params.get("research", True))
        except reel_seo.NoTranscript as e:
            store.finish_job(job["id"], "failed", str(e))
            return
        except analyzer.EngineUnavailable as e:
            wait = RETRY_SECONDS[min(self._ai_failures, len(RETRY_SECONDS) - 1)]
            self._ai_failures += 1
            store.retry_job_later(job["id"], wait, f"Waiting for the AI model: {e}")
            return
        except analyzer.AnalysisError as e:
            store.finish_job(job["id"], "failed", f"The AI could not write it: {e}")
            return
        self._ai_failures = 0
        store.finish_job(job["id"], "done")

    # ---------- export ----------

    def _export(self, job: dict) -> None:
        project = store.get_project(job["project_id"])
        if not project:
            store.finish_job(job["id"], "canceled")
            return
        params = job.get("params") or {}
        folder = Path(params.get("folder") or "").expanduser()
        name = params.get("name") or project["name"]
        before = project["stage"] if project["stage"] not in ("exporting", "failed") else "ready"
        self._set_stage(project["id"], "exporting")
        started = time.time()
        out = render.free_name(folder, name)

        last = [0.0]

        def report(fraction: float, step: str) -> None:
            now = time.time()
            if now - last[0] < 0.5 and fraction < 1:
                return
            last[0] = now
            elapsed = now - started
            eta = elapsed / fraction * (1 - fraction) if fraction > 0.02 else None
            store.update_job(job["id"], progress=round(fraction, 4), eta=eta, step=step)

        try:
            path = render.export(project, out, report, self._cancel)
        except render.Canceled:
            store.finish_job(job["id"], "canceled")
            self._set_stage(project["id"], "ready" if before == "exported" else before)
            log.info("export of reel %s canceled", project["id"])
            return
        except render.RenderError as e:
            store.finish_job(job["id"], "failed", str(e))
            self._set_stage(project["id"], before if before != "exported" else "ready")
            return
        try:  # before the job shows as done, so the reel's export list already has it
            store.record_export(project, timeline.normalize(project.get("timeline"), project["duration"]), path,
                                job_id=job["id"])
        except Exception:
            log.exception("could not record the export of reel %s (%s)", project["id"], path)
        store.finish_job(job["id"], "done", output_path=str(path))
        try:
            store.update_project(project["id"], {"stage": "exported", "note": None, "last_export_path": str(path)})
        except KeyError:
            pass
        log.info("exported reel %s to %s in %.0fs", project["id"], path, time.time() - started)
