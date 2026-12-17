"""Works through queued posts one at a time in the background, with a short gap between them.

For each post it reads the details from the platform (author, caption, counts, tags …) and saves what the list asks
for that isn't saved yet: the video (or image) as <folder>/[id].mp4, its sound as <folder>/audio/[id].m4a and its
thumbnail as <folder>/thumbnails/[id].jpg. Every file is recorded with its size, codecs and fingerprint."""

import json
import logging
import threading
import time
from pathlib import Path

from . import files, platforms, store
from .common import FetchError, download

log = logging.getLogger(__name__)
GAP_SECONDS = 1.5  # between videos, to go easy on the site
SAVED_EXTS = (".mp4", ".webm", ".jpg", ".jpeg", ".png", ".gif", ".webp")  # a saved video or image pin
AUDIO_EXTS = (".m4a", ".webm", ".opus", ".mp3")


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
        Job(self, item, folder).run()


class Job:
    """One post: work out what's missing, fetch it, record it."""

    def __init__(self, worker: DownloadWorker, item: dict, folder: Path) -> None:
        self.w, self.item, self.folder = worker, item, folder
        self.mid, self.ref = item["media_id"], item["media_ref"]
        self.site = platforms.get(item["platform"])
        base = f"[{self.mid}]"
        self.video_dest = folder / f"{base}.mp4"
        self.audio_dest = folder / files.AUDIO_DIR / f"{base}.m4a"
        self.thumb_dest = folder / files.THUMB_DIR / f"{base}.jpg"
        self.saved: list[tuple[str, Path, dict]] = []  # (kind, path, extra) of files saved now
        self.found: list[tuple[str, Path, dict]] = []  # files already there but not recorded yet
        self.problems: list[str] = []
        self.details: dict | None = None
        self.info: dict = {}  # quality, duration, title of the main file

    # ---------- what is there ----------

    def _existing(self, kinds: tuple[str, ...], local: list[Path]) -> Path | None:
        there = next((p for p in local if p.is_file()), None)
        if there:
            if store.needs_probe(there):  # saved before this was recorded, or put there by hand
                self.found.append((self._kind_of(there), there, {}))
            return there
        for k in kinds:
            if found := store.file_of(self.ref, k):
                if store.needs_probe(Path(found)):
                    self.found.append((k, Path(found), {}))
                return Path(found)
        return None

    @staticmethod
    def _kind_of(path: Path) -> str:
        if path.parent.name == files.AUDIO_DIR:
            return "audio"
        if path.parent.name == files.THUMB_DIR:
            return "thumbnail"
        return "video" if path.suffix.lower() in (".mp4", ".webm") else "image"

    def run(self) -> None:
        item, base = self.item, f"[{self.mid}]"
        media = store.media_row(self.ref) or {}
        kind = media.get("kind")
        video = self._existing(("video", "image"), [self.folder / f"{base}{e}" for e in SAVED_EXTS])
        if not video and (elsewhere := store.saved_elsewhere(item["platform"], self.mid)):
            video = Path(elsewhere)
        audio = self._existing(("audio",), [self.audio_dest.with_suffix(e) for e in AUDIO_EXTS])
        thumb = self._existing(("thumbnail",), [self.thumb_dest])
        if video and video.suffix.lower() not in (".mp4", ".webm"):
            kind = "image"
        need_video = bool(item["want_video"]) and not video
        need_audio = bool(item["want_audio"]) and not audio and kind != "image"
        need_thumb = bool(item["want_thumbnail"]) and not thumb and kind != "image"
        need_details = not media.get("details_at")
        if not (need_video or need_audio or need_thumb or need_details):
            self._record()
            store.finish_item(item["id"], "skipped", file_path=str(video) if video else None,
                              file_size=video.stat().st_size if video and video.is_file() else None,
                              note="Already saved" if video and video.parent == self.folder else
                              ("Saved before" if video else "Nothing new to save"))
            return

        self.w.current = {"item_id": item["id"], "batch_id": item["batch_id"], "media_id": self.mid,
                          "stage": "Reading the post", "bytes": 0, "total": None, "started": time.time()}
        temp: list[Path] = []
        try:
            video = self._fetch(need_video, need_audio, video, temp) or video
            kind = (self.details or {}).get("kind") or kind
            if need_thumb and kind != "image":
                self._thumbnail(video)
        except FetchError as e:
            self.problems.insert(0, str(e))
        except OSError as e:
            self.problems.insert(0, f"Could not save the file: {e.strerror or e}")
        finally:
            for t in temp:
                t.unlink(missing_ok=True)
        if self.details:
            store.save_details(self.ref, self.details)
        self._record()
        got = [k for k, _, _ in self.saved]
        if not got and not self.details:
            store.finish_item(item["id"], "failed", error=self.problems[0] if self.problems else "Nothing was saved")
            return
        if need_video and not ({"video", "image"} & set(got)):
            store.finish_item(item["id"], "failed", error=self.problems[0] if self.problems else "No video saved")
            return
        note = _note(got, self.details is not None)
        if self.problems:
            note += f" ({'; '.join(self.problems)})"
        status = "done" if got or need_details else "skipped"
        store.finish_item(item["id"], status, file_path=str(video) if video else None,
                          file_size=video.stat().st_size if video and video.is_file() else None,
                          quality=self.info.get("quality"), duration_ms=self.info.get("duration_ms"),
                          title=self.info.get("title") or (self.details or {}).get("title"), note=note, error=None)

    # ---------- fetching ----------

    def _progress(self, done: int, total: int | None) -> None:
        if self.w.current:
            self.w.current["bytes"], self.w.current["total"] = done, total

    def _stage(self, text: str) -> None:
        if self.w.current:
            self.w.current.update(stage=text, bytes=0, total=None)

    def _fetch(self, need_video: bool, need_audio: bool, video: Path | None, temp: list[Path]) -> Path | None:
        """Read the details and save the video and sound as needed. Returns the video's path if saved now."""
        site, mid, page = self.site, self.mid, self.item["page_url"]
        # what the extension's file says about the post (only sites that use it get it)
        given = {"given": json.loads(self.item["given_json"])} if self.item.get("given_json") else {}
        new_video = None
        if hasattr(site, "save"):  # the site saves files itself (YouTube, Pinterest)
            if need_video:
                self._stage("Downloading the video")
                info = site.save(mid, page, self.video_dest, self._progress, self._stage, **given)
                new_video = Path(info.get("file_path") or self.video_dest)
                self._keep_main(info, new_video)
            elif need_audio and hasattr(site, "save_audio"):
                pass  # the sound download reads the details too
            else:
                self.details = site.info(mid, page, **given)["details"]
            if need_audio and (self.details or {}).get("kind") != "image":
                if hasattr(site, "save_audio"):
                    self._stage("Downloading the sound")
                    got = site.save_audio(mid, page, self.audio_dest, self._progress, self._stage)
                    self.details = self.details or got["details"]
                    self.saved.append(("audio", Path(got["file_path"]), {}))
                else:
                    src = new_video or (video if video and video.suffix == ".mp4" else None)
                    if not src:
                        tmp = self.folder / f".sound-{mid}.mp4"
                        temp.append(tmp)
                        self._stage("Downloading the video for its sound")
                        got = site.save(mid, page, tmp, self._progress, self._stage, **given)
                        src = Path(got.get("file_path") or tmp)
                        temp.append(src)
                    self._audio_from(src)
            return new_video

        info = site.video_info(mid, page)  # one page read gives the file address and the details
        self.details = info.get("details")
        if need_video:
            self._stage(f"Downloading ({info['quality']})")
            size = download(info["url"], self.video_dest, self._progress, info["headers"])
            new_video = self.video_dest
            self._keep_main({**info, "file_size": size}, new_video)
        if need_audio:
            src = new_video or (video if video and video.suffix == ".mp4" else None)
            if not src:
                src = self.folder / f".sound-{mid}.mp4"
                temp.append(src)
                self._stage("Downloading the video for its sound")
                download(info["url"], src, self._progress, info["headers"])
            self._audio_from(src)
        return new_video

    def _keep_main(self, info: dict, path: Path) -> None:
        self.details = info.get("details") or self.details
        self.info = {"quality": info.get("quality"), "duration_ms": info.get("duration_ms"), "title": info.get("title")}
        self.saved.append(("video" if path.suffix.lower() in (".mp4", ".webm") else "image", path,
                           {"quality": info.get("quality")}))

    def _audio_from(self, video: Path) -> None:
        self._stage("Taking out the sound")
        try:
            self.saved.append(("audio", files.extract_audio(video, self.audio_dest), {}))
        except FetchError as e:
            self.problems.append(f"sound: {e}")

    def _thumbnail(self, video: Path | None) -> None:
        self._stage("Saving the thumbnail")
        url = (self.details or {}).get("thumbnail_url")
        self.thumb_dest.parent.mkdir(parents=True, exist_ok=True)
        if url:
            tmp = self.thumb_dest.with_name(f".{self.mid}.img")
            try:
                download(url, tmp, None, {"Referer": self.item["page_url"] or ""})
                self.saved.append(("thumbnail", files.to_jpg(tmp, self.thumb_dest), {}))
                return
            except FetchError:
                pass  # e.g. the address expired: take a frame instead
            finally:
                tmp.unlink(missing_ok=True)
        if video and video.is_file() and video.suffix.lower() in (".mp4", ".webm"):
            try:
                self.saved.append(("thumbnail", files.frame_jpg(video, self.thumb_dest), {}))
                return
            except FetchError as e:
                self.problems.append(f"thumbnail: {e}")
                return
        self.problems.append("thumbnail: the site gave none")

    def _record(self) -> None:
        for kind, path, extra in self.found + self.saved:
            if not path.is_file():
                continue
            try:
                meta = files.probe(path)
            except (FetchError, OSError):
                meta = {"size_bytes": path.stat().st_size}
            store.save_file(self.ref, self.item["id"], kind, path, {**meta, **extra})
            if kind in ("video", "image"):
                store.fill_media(self.ref, {**meta, "kind": kind})


def _note(kinds: list[str], details: bool) -> str:
    names = {"video": "video", "image": "image", "audio": "sound", "thumbnail": "thumbnail"}
    parts = [names[k] for k in dict.fromkeys(kinds)]
    if details and not parts:
        return "Details updated"
    text = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if parts else "Nothing new"
    return text[0].upper() + text[1:] + " saved"
