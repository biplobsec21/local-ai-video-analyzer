"""Pinterest pins: a video pin is saved as an MP4, an image pin as its full-size original image.

Pins come from the Pinterest Chrome extension's JSON (a list of {"url": pin link}) or from pasted links. No login is
used. The pin's public page says what it holds: a video (an MP4 address, or only a stream, which ffmpeg turns into
an MP4) or an image (the original upload, else the large preview).

This module saves the file itself (save()), because the file type is only known once the pin is opened.
"""

import json
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .common import PAGE_HEADERS, TIMEOUT, USER_AGENT, BadExport, FetchError, download

PLATFORM = "pinterest"
NAME = "Pinterest"
PIN_HOSTS = re.compile(r"^(?:[a-z0-9-]+\.)*(?:pinterest\.[a-z]{2,3}(?:\.[a-z]{2})?|pin\.it)$", re.IGNORECASE)
PIN_ID = re.compile(r"/pin/(?:[^/?#]*?--)?(\d{6,25})(?:[/?#]|$)")
LD_JSON = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL)
MP4 = re.compile(r'https://v1?\.pinimg\.com/videos/[^"\\\s]+?\.mp4')
HLS = re.compile(r'https://v1?\.pinimg\.com/videos/[^"\\\s]+?\.m3u8')
OG_IMAGE = re.compile(r'<meta[^>]+content="(https://i\.pinimg\.com/[^"]+)"[^>]*property="og:image"')
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
FILE_EXTS = (".mp4", *IMAGE_EXTS)  # what a saved pin can be called


def media_id(href: str) -> str | None:
    m = PIN_ID.search(href or "")
    return m.group(1) if m else None


def pin_url(pid: str) -> str:
    return f"https://www.pinterest.com/pin/{pid}/"


def owns_host(host: str) -> bool:
    return bool(PIN_HOSTS.match(host))


def looks_like_export(data: object) -> bool:
    if not isinstance(data, list) or not data:
        return False
    first = next((p for p in data if isinstance(p, dict)), {})
    return "pinterest." in str(first.get("url", "")) or "pin.it/" in str(first.get("url", ""))


def resolve_link(link: str) -> dict:
    """{"media_id", "page_url"} for a pasted pin link (with https://). pin.it short links are opened."""
    pid = media_id(link)
    if not pid:
        try:
            with urllib.request.urlopen(urllib.request.Request(link, headers=PAGE_HEADERS), timeout=TIMEOUT) as r:
                pid = media_id(r.geturl())
        except (urllib.error.URLError, TimeoutError) as e:
            raise BadExport(f"couldn't open the link ({getattr(e, 'reason', e)})") from e
        if not pid:
            raise BadExport("no pin found at this link (paste a pin's own link, not a board)")
    return {"media_id": pid, "page_url": pin_url(pid)}


def parse_export(data: object, file_name: str = "") -> dict:
    """The pins in the extension's file. The file has no board or account in it, so the list is named after the
    file (like the old script's folder)."""
    if not looks_like_export(data):
        raise BadExport("This isn't a Pinterest file from the Chrome extension.")
    pins, seen = [], set()
    for p in data:
        if not isinstance(p, dict):
            continue
        pid = media_id(str(p.get("url", "")))
        if pid and pid not in seen:
            seen.add(pid)
            pins.append({"media_id": pid, "page_url": pin_url(pid), "views": None})
    if not pins:
        raise BadExport("No pin links found in this file.")
    stem = re.sub(r"[^\w.-]+", "_", Path(file_name).stem).strip("._") if file_name else ""
    times = sorted(str(p.get("grabbedAt")) for p in data if isinstance(p, dict) and p.get("grabbedAt"))
    return {
        "source": {"platform": PLATFORM, "slug": stem or "pins", "name": "Pinterest pins", "url": "", "followers": ""},
        "reels": pins,
        "collected_at": times[-1] if times else "",
    }


def _page(pid: str) -> str:
    try:
        with urllib.request.urlopen(urllib.request.Request(pin_url(pid), headers=PAGE_HEADERS), timeout=TIMEOUT) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise FetchError("Pinterest says this pin isn't there (it may be removed)") from e
        raise FetchError(f"Pinterest answered {e.code} for this pin") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise FetchError(f"Could not reach Pinterest: {getattr(e, 'reason', e)}") from e


def _ld(html: str) -> list[dict]:
    out = []
    for m in LD_JSON.finditer(html):
        try:
            j = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        out.extend(x for x in (j if isinstance(j, list) else [j]) if isinstance(x, dict))
    return out


def _exists(url: str) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="HEAD")
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status == 200
    except (urllib.error.URLError, TimeoutError):
        return False


def _quality(url: str) -> str | None:
    m = re.search(r"/(\d{3,4})p/", url)
    return f"{m.group(1)}p" if m else None


def find_media(html: str) -> dict:
    """{"kind": "video"|"image", "url", "hls", "title", "duration_ms"} from a pin page."""
    ld = _ld(html)
    video = next((j for j in ld if j.get("@type") == "VideoObject"), None)
    post = next((j for j in ld if j.get("@type") == "SocialMediaPosting"), {})
    title = str((video or post).get("name") or post.get("headline") or "").strip()[:500] or None
    mp4s = sorted(set(MP4.findall(html)), key=lambda u: int((_quality(u) or "0p")[:-1]), reverse=True)
    hls = [u for u in HLS.findall(html)]
    if video or mp4s or hls:
        stream = str((video or {}).get("contentUrl") or "") or (hls[0] if hls else "")
        dur = re.fullmatch(r"PT(?:(\d+)M)?(\d+(?:\.\d+)?)S", str((video or {}).get("duration") or ""))
        return {
            "kind": "video",
            "url": mp4s[0] if mp4s else None,
            "hls": stream if stream.endswith(".m3u8") else None,
            "title": title,
            "duration_ms": int((int(dur.group(1) or 0) * 60 + float(dur.group(2))) * 1000) if dur else None,
        }
    image = post.get("image")
    if isinstance(image, dict):
        image = image.get("url") or image.get("contentUrl")
    if not image:
        og = OG_IMAGE.search(html)
        image = og.group(1) if og else None
    if not image:
        return {"kind": None}
    return {"kind": "image", "url": str(image), "hls": None, "title": title, "duration_ms": None}


def _mp4_from_stream(hls: str) -> str | None:
    """Pinterest keeps a 720p MP4 next to most streams: .../videos/iht/hls/<path>.m3u8 → .../videos/mc/720p/<path>.mp4"""
    m = re.search(r"/videos/[^/]+/hls/(.+)\.m3u8$", hls)
    if m:
        url = f"https://v1.pinimg.com/videos/mc/720p/{m.group(1)}.mp4"
        if _exists(url):
            return url
    return None


def _ffmpeg_stream(hls: str, dest: Path) -> int:
    part = dest.with_name(dest.name + ".part.mp4")
    try:
        res = subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", hls, "-c", "copy", "-bsf:a", "aac_adtstoasc",
             str(part)], check=False, capture_output=True, text=True, timeout=900)
        if res.returncode != 0 or not part.is_file():
            raise FetchError(f"Couldn't save the video stream: {(res.stderr or '').strip()[-200:] or 'ffmpeg failed'}")
        part.replace(dest)
        return dest.stat().st_size
    except FileNotFoundError as e:
        raise FetchError("ffmpeg is needed for this video (brew install ffmpeg)") from e
    except subprocess.TimeoutExpired as e:
        raise FetchError("Saving the video stream took too long") from e
    finally:
        part.unlink(missing_ok=True)


def save(pid: str, page_url: str | None, dest: Path, progress: Callable[[int, int | None], None] | None = None,
         stage: Callable[[str], None] | None = None) -> dict:
    """Save the pin next to dest: [id].mp4 for a video, [id].jpg (or .png …) for an image.
    Returns {"file_path", "file_size", "quality", "duration_ms", "title"}."""
    media = find_media(_page(pid))
    if media["kind"] is None:
        raise FetchError("No video or image found on this pin (it may be private or removed)")
    if media["kind"] == "image":
        ext = Path(urllib.parse.urlsplit(media["url"]).path).suffix.lower()
        out = dest.with_suffix(ext if ext in IMAGE_EXTS else ".jpg")
        if stage:
            stage("Downloading the image")
        size = download(media["url"], out, progress, {"Referer": "https://www.pinterest.com/"})
        return {"file_path": str(out), "file_size": size, "quality": "Image", "duration_ms": None,
                "title": media["title"]}
    out = dest.with_suffix(".mp4")
    url = media["url"] or (_mp4_from_stream(media["hls"]) if media["hls"] else None)
    if url:
        if stage:
            stage(f"Downloading the video ({_quality(url) or 'MP4'})")
        size = download(url, out, progress, {"Referer": "https://www.pinterest.com/"})
        quality = _quality(url) or "MP4"
    elif media["hls"]:
        if stage:
            stage("Saving the video stream")
        size, quality = _ffmpeg_stream(media["hls"], out), "Stream"
    else:
        raise FetchError("This video pin has no file to download")
    return {"file_path": str(out), "file_size": size, "quality": quality, "duration_ms": media["duration_ms"],
            "title": media["title"]}
