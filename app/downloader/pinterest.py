"""Pinterest pins: a video pin is saved as an MP4, an image pin as its full-size original image.

Pins come from the Pinterest Chrome extension's JSON (a list of {"url": pin link, "pin": its data}) or from pasted
links. No login is used. The pin's data says what it holds: a video (an MP4 address, or only a stream, which ffmpeg
turns into an MP4) or an image (the original upload, else the large preview). It comes from the extension (1.2 and
later), else from the pin's public page, which Pinterest may only show to people who are logged in.

This module saves the file itself (save()), because the file type is only known once the pin is opened.
"""

import base64
import email.utils
import json
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .common import (
    PAGE_HEADERS,
    TIMEOUT,
    USER_AGENT,
    BadExport,
    FetchError,
    download,
    find_object,
    first_line,
    merge_tags,
    text_tags,
    to_int,
    trim_raw,
)

PLATFORM = "pinterest"
NAME = "Pinterest"
PIN_HOSTS = re.compile(r"^(?:[a-z0-9-]+\.)*(?:pinterest\.[a-z]{2,3}(?:\.[a-z]{2})?|pin\.it)$", re.IGNORECASE)
PIN_ID = re.compile(r"/pin/(?:[^/?#]*?--)?(\d{6,25})(?:[/?#]|$)")
LD_JSON = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL)
MP4 = re.compile(r'https://v1?\.pinimg\.com/videos/[^"\\\s]+?\.mp4')
HLS = re.compile(r'https://v1?\.pinimg\.com/videos/[^"\\\s]+?\.m3u8')
FILE_URL = re.compile(r"https://[a-z0-9]+\.pinimg\.com/[^\s\"\\]+")  # the only host a given address may be on
OG_IMAGE = re.compile(r'<meta[^>]+content="(https://i\.pinimg\.com/[^"]+)"[^>]*property="og:image"')
LOGIN_GATE = re.compile(r'__PWS_REDIRECT_PENDING__\s*=\s*"auth_gate"|location\.replace\("/login/')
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
            given = p.get("pin") if isinstance(p.get("pin"), dict) else None
            pins.append({"media_id": pid, "page_url": pin_url(pid), "views": None,
                         "given": given if given and given_media(given)["kind"] else None})
    if not pins:
        raise BadExport("No pin links found in this file.")
    stem = re.sub(r"[^\w.-]+", "_", Path(file_name).stem).strip("._") if file_name else ""
    times = sorted(str(p.get("grabbedAt")) for p in data if isinstance(p, dict) and p.get("grabbedAt"))
    return {
        "source": {"platform": PLATFORM, "slug": stem or "pins", "name": "Pinterest pins", "url": "", "followers": ""},
        "reels": pins,
        "collected_at": times[-1] if times else "",
    }


def _nothing_found(html: str) -> FetchError:
    """Why a pin's page holds no video or image: Pinterest sent its login page instead, or the pin has none."""
    if LOGIN_GATE.search(html):
        return FetchError("Pinterest only shows this pin after logging in, and this app doesn't log in. Select it "
                          "again with the PinURL Grabber extension (1.2 or later), or try again later")
    return FetchError("No video or image found on this pin (it may be private or removed)")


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


def _mp4s(text: str) -> list[str]:
    """The MP4 addresses in a page or in JSON, best first."""
    return sorted(set(MP4.findall(text)), key=lambda u: int((_quality(u) or "0p")[:-1]), reverse=True)


def given_media(pin: dict) -> dict:
    """find_media for a pin's data from the extension. Only addresses on Pinterest's own file servers count."""
    none = {"kind": None}
    title = str(pin.get("title") or pin.get("grid_title") or "").strip()[:500] or None
    if pin.get("kind") == "video":
        text = json.dumps(pin.get("videos"))
        mp4s, hls = _mp4s(text), HLS.findall(text)
        if not (mp4s or hls):
            return none
        # HEVC versions don't play everywhere: last
        mp4s.sort(key=lambda u: "/hevc" in u.lower())
        duration = next((to_int(v.get("duration")) for v in _videos(pin.get("videos")) if v.get("duration")), None)
        return {"kind": "video", "url": mp4s[0] if mp4s else None, "hls": hls[0] if hls else None, "title": title,
                "duration_ms": duration}
    images = pin.get("images")
    if pin.get("kind") == "image" and isinstance(images, dict):
        sizes = [i for i in images.values() if isinstance(i, dict) and FILE_URL.fullmatch(str(i.get("url") or ""))]
        best = next((i for i in sizes if "/originals/" in i["url"]), None) or max(
            sizes, key=lambda i: to_int(i.get("width")) or 0, default=None)
        if best:
            return {"kind": "image", "url": best["url"], "hls": None, "title": title, "duration_ms": None}
    return none


def find_media(html: str) -> dict:
    """{"kind": "video"|"image", "url", "hls", "title", "duration_ms"} from a pin page."""
    ld = _ld(html)
    video = next((j for j in ld if j.get("@type") == "VideoObject"), None)
    post = next((j for j in ld if j.get("@type") == "SocialMediaPosting"), {})
    title = str((video or post).get("name") or post.get("headline") or "").strip()[:500] or None
    mp4s = _mp4s(html)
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


def _snake(obj: object, depth: int = 0) -> object:
    """Pinterest pages hold a pin in snake_case or camelCase; this makes them all snake_case."""
    if depth > 10:
        return obj
    if isinstance(obj, dict):
        return {re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", k).lower(): _snake(v, depth + 1) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_snake(v, depth + 1) for v in obj]
    return obj


def pin_object(html: str, pid: str) -> dict | None:
    """The pin's own data in its page (snake_case; id is the pin's number)."""
    raw = find_object(html, "id", pid, need="title") or find_object(html, "entityId", pid, need="title")
    if not raw:
        return None
    pin = _snake(raw)
    if pin.get("entity_id"):
        pin["id"] = pin["entity_id"]
    for who in ("pinner", "native_creator", "origin_pinner", "board"):
        if isinstance(pin.get(who), dict) and pin[who].get("entity_id"):
            pin[who]["id"] = pin[who]["entity_id"]
    if not isinstance(pin.get("images"), dict):  # camelCase pages: images_orig, images_736x …
        pin["images"] = {k[7:]: v for k, v in pin.items() if k.startswith("images_") and isinstance(v, dict)}
    return pin


def _videos(obj: object, depth: int = 0) -> list[dict]:
    """Every video version listed anywhere in the pin: {"url", "width", "height", "duration", "thumbnail"}."""
    if depth > 12:
        return []
    out = []
    if isinstance(obj, dict):
        url = obj.get("url")
        if isinstance(url, str) and "pinimg.com/videos/" in url:
            out.append(obj)
        for v in obj.values():
            out.extend(_videos(v, depth + 1))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(_videos(v, depth + 1))
    return out


def _num_id(value: object) -> str | None:
    """A user's number: "123", or Pinterest's node id (base64 of "User:123")."""
    v = str(value or "")
    if v.isdigit():
        return v
    try:
        kind, _, num = base64.b64decode(v + "=" * (-len(v) % 4)).decode("ascii").partition(":")
    except (ValueError, UnicodeDecodeError):
        return None
    return num if kind == "User" and num.isdigit() else None


def _time(text: object) -> int | None:
    try:
        return int(email.utils.parsedate_to_datetime(str(text)).timestamp()) if text else None
    except (TypeError, ValueError):
        return None


def _open(pid: str, given: dict | None) -> tuple[dict, dict]:
    """(media, details) of a pin, from the extension's data or else from the pin's page."""
    if given and (media := given_media(given))["kind"]:
        return media, details("", pid, media["kind"], given)
    html = _page(pid)
    media = find_media(html)
    if media["kind"] is None:
        raise _nothing_found(html)
    return media, details(html, pid, media["kind"])


def details(html: str, pid: str, kind: str | None = None, given: dict | None = None) -> dict:
    """Everything a pin's page (or the extension's data) says about it, in the shape store.save_details takes."""
    pin = given or pin_object(html, pid)
    ld = _ld(html)
    post = next((j for j in ld if j.get("@type") == "SocialMediaPosting"), {})
    if not pin:  # only the page's summary for search engines
        author = post.get("author") if isinstance(post.get("author"), dict) else {}
        text = str(post.get("articleBody") or "").strip() or None
        return {"platform": PLATFORM, "kind": kind, "product": "pin", "canonical_url": pin_url(pid),
                "title": str(post.get("headline") or "").strip() or first_line(text), "description": text,
                "published_at": _time(post.get("datePublished")),
                "author": {"username": author.get("alternateName"), "name": author.get("name"),
                           "url": author.get("url")} if author else {},
                "tags": merge_tags(text_tags(text)), "raw": post or None}
    images = pin.get("images") or {}
    orig = images.get("orig") or {}
    vids = sorted(_videos({k: v for k, v in pin.items() if k in ("videos", "story_pin_data")}),
                  key=lambda v: to_int(v.get("width")) or 0, reverse=True)
    video = vids[0] if vids else {}
    pinner = pin.get("pinner") or {}
    if not pinner.get("username") and (pin.get("native_creator") or {}).get("username"):
        pinner = pin["native_creator"]  # some pages only fill in the creator
    board = pin.get("board") or {}
    agg = pin.get("aggregated_pin_data") or {}
    reactions = pin.get("reaction_counts") or {}
    text = " ".join(str(pin.get("description") or "").split()) or " ".join(
        str(pin.get("closeup_unified_description") or "").split()) or None
    title = str(pin.get("title") or pin.get("grid_title") or "").strip() or None
    join = pin.get("pin_join") or {}
    username = pinner.get("username")
    music = (pin.get("music_attributions") or [{}])[0] or {}
    is_video = bool(video) or kind == "video"
    thumb = (images.get("736x") or {}).get("url") or orig.get("url") or video.get("thumbnail")
    if given and not FILE_URL.fullmatch(str(thumb or "")):
        thumb = None
    return {
        "platform": PLATFORM,
        "kind": "video" if is_video else "image",
        "product": "idea pin" if pin.get("story_pin_data_id") else "pin",
        "canonical_url": pin_url(pid),
        "title": title or first_line(text) or (str(pin.get("seo_title") or "").split(" | ")[0].strip() or None),
        "description": text,
        "published_at": _time(pin.get("created_at")),
        "duration_ms": to_int(video.get("duration")),
        "width": to_int(video.get("width") or orig.get("width")),
        "height": to_int(video.get("height") or orig.get("height")),
        "like_count": sum(to_int(v) or 0 for v in reactions.values()) if isinstance(reactions, dict) and reactions
        else to_int(pin.get("total_reaction_count")),
        "comment_count": to_int(agg.get("comment_count") or pin.get("comment_count")),
        "share_count": to_int(pin.get("share_count")),
        "save_count": to_int((agg.get("aggregated_stats") or {}).get("saves")),
        "repin_count": to_int(pin.get("repin_count")),
        "music_title": music.get("title") or None,
        "music_artist": music.get("artist_name") or None,
        "category": str(pin.get("category") or "") or None,
        "link_url": pin.get("link") or None,
        # the pin's cover picture (a video's own first frame is often black)
        "thumbnail_url": thumb,
        "image_url": orig.get("url"),
        "seo_title": pin.get("seo_title"),
        "alt_text": pin.get("alt_text") or pin.get("auto_alt_text") or pin.get("seo_alt_text"),
        "dominant_color": pin.get("dominant_color"),
        "domain": pin.get("domain"),
        "board": {k: board.get(k) for k in ("id", "name", "url", "privacy") if board.get(k)} or None,
        "author": {
            "id": _num_id(pinner.get("id")) or _num_id((pin.get("pinner") or {}).get("id")),
            "username": username,
            "name": pinner.get("full_name") or pinner.get("first_name"),
            "url": f"https://www.pinterest.com/{username}/" if username else None,
            "avatar_url": pinner.get("image_large_url") or pinner.get("image_medium_url"),
            "verified": int(bool(pinner.get("verified_identity") or pinner.get("is_verified_merchant")))
            if ("verified_identity" in pinner or "is_verified_merchant" in pinner) else None,
            "followers": to_int(pinner.get("follower_count")),
            "raw": trim_raw(pinner),
        },
        "tags": merge_tags(
            {"hashtag": [str(h).lstrip("#").lower() for h in pin.get("hashtags") or []]},
            text_tags(text),
            {"keyword": [str(k) for k in join.get("visual_annotation") or []]},
        ),
        "raw": trim_raw({k: v for k, v in pin.items() if not k.startswith("images_")}),
    }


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
         stage: Callable[[str], None] | None = None, given: dict | None = None) -> dict:
    """Save the pin next to dest: [id].mp4 for a video, [id].jpg (or .png …) for an image.
    Returns {"file_path", "file_size", "quality", "duration_ms", "title", "details"}."""
    media, info_ = _open(pid, given)
    if media["kind"] == "image":
        ext = Path(urllib.parse.urlsplit(media["url"]).path).suffix.lower()
        out = dest.with_suffix(ext if ext in IMAGE_EXTS else ".jpg")
        if stage:
            stage("Downloading the image")
        size = download(media["url"], out, progress, {"Referer": "https://www.pinterest.com/"})
        return {"file_path": str(out), "file_size": size, "quality": "Image", "duration_ms": None,
                "title": media["title"] or info_.get("title"), "details": info_}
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
    return {"file_path": str(out), "file_size": size, "quality": quality,
            "duration_ms": media["duration_ms"] or info_.get("duration_ms"), "title": media["title"] or info_.get("title"),
            "details": info_}


def info(pid: str, page_url: str | None = None, given: dict | None = None) -> dict:
    """The pin's details without downloading it: {"kind": "video"|"image", "details"}."""
    media, info_ = _open(pid, given)
    return {"kind": media["kind"], "details": info_}
