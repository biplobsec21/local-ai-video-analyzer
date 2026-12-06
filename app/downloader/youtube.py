"""YouTube videos and Shorts from pasted links, downloaded with yt-dlp.

YouTube scrambles its video addresses and changes how often, so this uses yt-dlp rather than reading the page.
yt-dlp needs a JavaScript runtime (Deno or Node 22+) to unscramble them; without one some videos fail or come in
lower quality. The best H.264 video and AAC sound are joined with ffmpeg into one MP4. No login is used.

Unlike the other sites this module saves the file itself (save()), because the video and the sound are two
downloads joined afterwards.
"""

import glob
import logging
import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from .common import BadExport, FetchError

PLATFORM = "youtube"
NAME = "YouTube"
YT_HOSTS = re.compile(r"^(?:[a-z0-9-]+\.)*(?:youtube\.com|youtube-nocookie\.com|youtu\.be)$", re.IGNORECASE)
VIDEO_ID = re.compile(r"(?:[?&]v=|/shorts/|/live/|/embed/|/v/|youtu\.be/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")
# H.264 + AAC in MP4 first (plays everywhere); anything else only if a video has no such version
FORMAT = ("bv*[vcodec^=avc1][ext=mp4]+ba[ext=m4a]/bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4][acodec!=none]/bv*+ba/b")
log = logging.getLogger(__name__)


def owns_host(host: str) -> bool:
    return bool(YT_HOSTS.match(host))


def looks_like_export(data: object) -> bool:
    return False  # no bulk file for YouTube yet


def parse_export(data: object, file_name: str = "") -> dict:
    raise BadExport("YouTube files aren't supported yet; paste the links instead.")


def video_url(vid: str, short: bool = False) -> str:
    return f"https://www.youtube.com/shorts/{vid}" if short else f"https://www.youtube.com/watch?v={vid}"


def resolve_link(link: str) -> dict:
    """{"media_id", "page_url"} for a pasted YouTube video or Shorts link (with https://)."""
    m = VIDEO_ID.search(link)
    if not m:
        if "list=" in link:
            raise BadExport("a playlist link: paste the videos' own links")
        raise BadExport("no video in this YouTube link")
    vid = m.group(1)
    return {"media_id": vid, "page_url": video_url(vid, "/shorts/" in link)}


def _js_runtimes() -> dict:
    """Deno or Node for yt-dlp. The desktop app starts the engine with a short PATH, so look in the usual places."""
    home = Path.home()
    deno = shutil.which("deno") or next(
        (p for p in (str(home / ".deno/bin/deno"), "/opt/homebrew/bin/deno", "/usr/local/bin/deno") if os.access(p, os.X_OK)),
        None)
    nodes = [shutil.which("node"), "/opt/homebrew/bin/node", "/usr/local/bin/node",
             *sorted(glob.glob(str(home / ".nvm/versions/node/*/bin/node")), reverse=True),
             *sorted(glob.glob(str(home / "Library/Application Support/Herd/config/nvm/versions/node/*/bin/node")),
                     reverse=True)]
    node = next((p for p in nodes if p and os.access(p, os.X_OK)), None)
    runtimes = {}
    if deno:
        runtimes["deno"] = {"path": deno}
    if node:
        runtimes["node"] = {"path": node}
    return runtimes or {"deno": {}}


class _Log:
    """yt-dlp's messages go to the engine log, not the console."""

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        log.info("yt-dlp: %s", msg)

    def error(self, msg: str) -> None:
        log.warning("yt-dlp: %s", msg)


def _why(err: Exception) -> str:
    msg = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?([A-Za-z0-9_-]{11}:\s*)?", "", str(err)).strip()
    if "Sign in to confirm your age" in msg or "age-restricted" in msg:
        return "YouTube wants a login for this video (age-restricted)"
    if "Private video" in msg or "members" in msg.lower():
        return "This video is private or for members only"
    if "ffmpeg" in msg.lower():
        return "ffmpeg is needed to join the video and sound (brew install ffmpeg)"
    return f"YouTube: {msg[:300]}" if msg else "YouTube download failed"


def save(vid: str, page_url: str | None, dest: Path, progress: Callable[[int, int | None], None] | None = None,
         stage: Callable[[str], None] | None = None) -> dict:
    """Download the video to dest. Returns {"file_size", "quality", "duration_ms", "title"}."""
    import yt_dlp  # loaded on first use: it's large

    work = dest.parent / f".downloading-{vid}"  # hidden, so the library scan ignores it; removed afterwards
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    parts = {"n": 0}

    def hook(d: dict) -> None:
        if d.get("status") == "downloading":
            if progress:
                progress(int(d.get("downloaded_bytes") or 0), d.get("total_bytes") or d.get("total_bytes_estimate"))
        elif d.get("status") == "finished":
            parts["n"] += 1
            if stage:
                stage("Downloading the sound" if parts["n"] == 1 else "Joining video and sound")

    opts = {
        "format": FORMAT,
        "merge_output_format": "mp4",
        "outtmpl": str(work / "video.%(ext)s"),
        "noplaylist": True,
        "noprogress": True,
        "quiet": True,
        "no_warnings": True,
        "logger": _Log(),
        "progress_hooks": [hook],
        "js_runtimes": _js_runtimes(),
        "retries": 3,
        "fragment_retries": 3,
        "overwrites": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(page_url or video_url(vid), download=True)
        files = sorted(work.glob("video.mp4")) or sorted(p for p in work.glob("video.*") if not p.name.endswith(".part"))
        if not files:
            raise FetchError("YouTube download finished without a video file")
        files[0].replace(dest)
    except yt_dlp.utils.DownloadError as e:
        raise FetchError(_why(e)) from e
    finally:
        shutil.rmtree(work, ignore_errors=True)
    w, h = info.get("width") or 0, info.get("height") or 0
    side = min(w, h) or h or w
    dur = info.get("duration")
    return {
        "file_size": dest.stat().st_size,
        "quality": f"{side}p" if side else "HD",
        "duration_ms": int(dur * 1000) if isinstance(dur, int | float) and dur else None,
        "title": (info.get("title") or "")[:500] or None,
    }
