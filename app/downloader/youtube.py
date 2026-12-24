"""YouTube videos and Shorts from pasted links or the Chrome extension's JSON export, downloaded with yt-dlp.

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

from .common import (
    BadExport,
    FetchError,
    first_line,
    merge_tags,
    text_tags,
    to_int,
    trim_raw,
)

PLATFORM = "youtube"
NAME = "YouTube"
YT_HOSTS = re.compile(r"^(?:[a-z0-9-]+\.)*(?:youtube\.com|youtube-nocookie\.com|youtu\.be)$", re.IGNORECASE)
VIDEO_ID = re.compile(r"(?:[?&]v=|/shorts/|/live/|/embed/|/v/|youtu\.be/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")
# H.264 + AAC in MP4 first (plays everywhere); anything else only if a video has no such version
FORMAT = ("bv*[vcodec^=avc1][ext=mp4]+ba[ext=m4a]/bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4][acodec!=none]/bv*+ba/b")
AUDIO_FORMAT = "ba[ext=m4a]/ba[acodec^=mp4a]/ba"
log = logging.getLogger(__name__)


def owns_host(host: str) -> bool:
    return bool(YT_HOSTS.match(host))


def looks_like_export(data: object) -> bool:
    return (isinstance(data, dict) and isinstance(data.get("videos"), list)
            and str(data.get("platform") or "").lower() == PLATFORM)


def parse_export(data: object, file_name: str = "") -> dict:
    """The channel and its videos from the extension's JSON. Only each video's id is taken from its link: the links
    can carry more after it ("/watch?v=mPO4G_XJprU&pp=…"), and so does the file's own videoId."""
    if not looks_like_export(data):
        raise BadExport("This isn't a YouTube file from the Chrome extension (no \"videos\" list in it).")
    rows = [v for v in data["videos"] if isinstance(v, dict)]
    videos, seen = [], set()
    for v in rows:
        href = str(v.get("href") or "")
        m = VIDEO_ID.search(href) or re.match(r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])", str(v.get("videoId") or ""))
        if not m or m.group(1) in seen:
            continue
        vid = m.group(1)
        seen.add(vid)
        videos.append({"media_id": vid, "page_url": video_url(vid, "/shorts/" in href),
                       "views": str(v.get("viewsText") or "").strip() or None})
    if not videos:
        raise BadExport("No videos found in this file.")
    info = data.get("pageInfo") if isinstance(data.get("pageInfo"), dict) else {}
    slug = str(info.get("slug") or next((v["videoPageslug"] for v in rows if v.get("videoPageslug")), "")).strip().lstrip("@")
    if not slug:
        raise BadExport("The file doesn't say which channel the videos are from.")
    return {
        "source": {
            "platform": PLATFORM,
            "slug": slug,
            "name": str(info.get("pageName") or "").strip() or slug,
            "url": str(info.get("url") or f"https://www.youtube.com/@{slug}").strip(),
            "followers": str(info.get("subscribersText") or "").strip(),
        },
        "reels": videos,
        "collected_at": str(data.get("collectedAt") or ""),
    }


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


def _upload_time(info: dict) -> int | None:
    if isinstance(info.get("timestamp"), int | float):
        return int(info["timestamp"])
    day = str(info.get("upload_date") or "")
    if len(day) == 8 and day.isdigit():
        import calendar
        return calendar.timegm((int(day[:4]), int(day[4:6]), int(day[6:]), 0, 0, 0))
    return None


def details(info: dict) -> dict:
    """Everything yt-dlp read about the video, in the shape store.save_details takes."""
    desc = info.get("description") or ""
    short = "/shorts/" in str(info.get("webpage_url") or info.get("original_url") or "")
    channel = info.get("channel_id") or info.get("uploader_id")
    handle = str(info.get("uploader_id") or "")
    return {
        "platform": PLATFORM,
        "kind": "video",
        "product": "short" if short else ("live" if info.get("was_live") else "video"),
        "canonical_url": video_url(info["id"], short) if info.get("id") else None,
        "title": (info.get("title") or "")[:500] or first_line(desc),
        "description": desc or None,
        "language": info.get("language") or None,
        "published_at": _upload_time(info),
        "duration_ms": int(info["duration"] * 1000) if isinstance(info.get("duration"), int | float) else None,
        "width": to_int(info.get("width")),
        "height": to_int(info.get("height")),
        "view_count": to_int(info.get("view_count")),
        "like_count": to_int(info.get("like_count")),
        "comment_count": to_int(info.get("comment_count")),
        "music_title": info.get("track") or None,
        "music_artist": info.get("artist") or (", ".join(info["artists"]) if info.get("artists") else None),
        "location": info.get("location") or None,
        "category": ", ".join(info.get("categories") or []) or None,
        "thumbnail_url": info.get("thumbnail") or None,
        "fps": info.get("fps"),
        "video_codec": info.get("vcodec"),
        "audio_codec": info.get("acodec"),
        "age_limit": info.get("age_limit"),
        "live_status": info.get("live_status"),
        "chapters": [{"title": c.get("title"), "start": c.get("start_time"), "end": c.get("end_time")}
                     for c in info.get("chapters") or []] or None,
        "author": {
            "id": channel,
            "username": handle if handle.startswith("@") else None,
            "name": info.get("channel") or info.get("uploader"),
            "url": info.get("channel_url") or info.get("uploader_url"),
            "verified": int(bool(info.get("channel_is_verified"))) if "channel_is_verified" in info else None,
            "followers": to_int(info.get("channel_follower_count")),
        },
        "tags": merge_tags({"keyword": [str(t) for t in info.get("tags") or []]}, text_tags(desc),
                           {"category": [str(c) for c in info.get("categories") or []]}),
        "raw": trim_raw({k: v for k, v in info.items() if not k.startswith("_")}),
    }


def _run(vid: str, page_url: str | None, out: Path | None, fmt: str, progress=None, stage=None,
         sound_stage: str | None = "Downloading the sound") -> dict:
    """Read the video's details, and download it in fmt to out (when given). Returns yt-dlp's info."""
    import yt_dlp  # loaded on first use: it's large

    opts = {
        "noplaylist": True,
        "noprogress": True,
        "quiet": True,
        "no_warnings": True,
        "logger": _Log(),
        "js_runtimes": _js_runtimes(),
        "retries": 3,
        "fragment_retries": 3,
        "overwrites": True,
    }
    work = None
    if out is not None:
        work = out.parent / f".downloading-{vid}"  # hidden, so the library scan ignores it; removed afterwards
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        parts = {"n": 0}

        def hook(d: dict) -> None:
            if d.get("status") == "downloading":
                if progress:
                    progress(int(d.get("downloaded_bytes") or 0), d.get("total_bytes") or d.get("total_bytes_estimate"))
            elif d.get("status") == "finished":
                parts["n"] += 1
                if stage and sound_stage:
                    stage(sound_stage if parts["n"] == 1 else "Joining video and sound")

        opts.update({"format": fmt, "merge_output_format": "mp4", "outtmpl": str(work / "media.%(ext)s"),
                     "progress_hooks": [hook]})
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(page_url or video_url(vid), download=out is not None)
        if out is not None:
            files = sorted(p for p in work.glob("media.*") if not p.name.endswith((".part", ".ytdl")))
            if not files:
                raise FetchError("YouTube download finished without a file")
            pick = next((f for f in files if f.suffix == out.suffix), files[0])
            target = out if pick.suffix == out.suffix else out.with_suffix(pick.suffix)  # e.g. .webm sound
            pick.replace(target)
            info["_saved"] = str(target)
    except yt_dlp.utils.DownloadError as e:
        raise FetchError(_why(e)) from e
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
    return info


def info(vid: str, page_url: str | None = None) -> dict:
    """The video's details without downloading anything: {"kind", "details"}."""
    return {"kind": "video", "details": details(_run(vid, page_url, None, FORMAT))}


def save(vid: str, page_url: str | None, dest: Path, progress: Callable[[int, int | None], None] | None = None,
         stage: Callable[[str], None] | None = None) -> dict:
    """Download the video to dest. Returns {"file_path", "file_size", "quality", "duration_ms", "title", "details"}."""
    data = _run(vid, page_url, dest, FORMAT, progress, stage)
    dest = Path(data["_saved"])
    w, h = data.get("width") or 0, data.get("height") or 0
    side = min(w, h) or h or w
    d = details(data)
    return {
        "file_path": str(dest),
        "file_size": dest.stat().st_size,
        "quality": f"{side}p" if side else "HD",
        "duration_ms": d["duration_ms"],
        "title": d["title"],
        "details": d,
    }


def save_audio(vid: str, page_url: str | None, dest: Path, progress: Callable[[int, int | None], None] | None = None,
               stage: Callable[[str], None] | None = None) -> dict:
    """Download only the sound (AAC in .m4a where YouTube has it) to dest. Returns {"file_path", "details"}."""
    data = _run(vid, page_url, dest, AUDIO_FORMAT, progress, stage, sound_stage=None)
    return {"file_path": data["_saved"], "details": details(data)}
