"""TikTok videos: read the Chrome extension's JSON export and fetch each public video's file.

No login is used. TikTok only serves a video file to the visitor its page was shown to, so each video's page is
opened first and the short-lived visitor cookies it hands out are sent with that one download. They are kept in
memory for that download only and never stored.
"""

import http.cookiejar
import json
import re
import time
import urllib.error
import urllib.request

from .common import PAGE_HEADERS, TIMEOUT, BadExport, FetchError

PLATFORM = "tiktok"
NAME = "TikTok"
TT_HOSTS = re.compile(r"^(?:[a-z0-9-]+\.)*tiktok\.com$", re.IGNORECASE)
VIDEO_ID = re.compile(r"/(?:video|v)/(\d{8,})|[?&](?:item_id|share_item_id)=(\d{8,})")
PHOTO = re.compile(r"/photo/\d+")
USER = re.compile(r"/@([\w.-]+)/")
PAGE_TRIES = 3
PAGE_DATA = re.compile(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">(.*?)</script>', re.DOTALL)


def media_id(href: str) -> str | None:
    m = VIDEO_ID.search(href or "")
    return (m.group(1) or m.group(2)) if m else None


def video_url(mid: str, user: str | None = None) -> str:
    return f"https://www.tiktok.com/@{user or '_'}/video/{mid}"


def _page_url(mid: str, href: str) -> str:
    user = USER.search(href or "")
    return video_url(mid, user.group(1) if user else None)


def owns_host(host: str) -> bool:
    return bool(TT_HOSTS.match(host))


def looks_like_export(data: object) -> bool:
    return (isinstance(data, dict) and isinstance(data.get("videos"), list)
            and str(data.get("platform", "tiktok")).lower() == "tiktok")


def resolve_link(link: str) -> dict:
    """{"media_id", "page_url"} for a pasted TikTok link (with https://). Video links are read directly; short
    links (vt.tiktok.com, vm.tiktok.com, tiktok.com/t/…) are opened to see where they lead."""
    if PHOTO.search(link):
        raise BadExport("a photo post, not a video")
    mid = media_id(link)
    if not mid:
        try:
            with urllib.request.urlopen(urllib.request.Request(link, headers=PAGE_HEADERS), timeout=TIMEOUT) as r:
                link = r.geturl()
        except (urllib.error.URLError, TimeoutError) as e:
            raise BadExport(f"couldn't open the link ({getattr(e, 'reason', e)})") from e
        if PHOTO.search(link):
            raise BadExport("a photo post, not a video")
        mid = media_id(link)
        if not mid:
            raise BadExport("no video found at this link")
    return {"media_id": mid, "page_url": _page_url(mid, link)}


def _name(info: dict, first: dict, slug: str) -> str:
    name = str(first.get("reelPage") or info.get("pageName") or "").strip()
    suffix = f" - {slug}"
    return name[: -len(suffix)] if slug and name.endswith(suffix) else name


def parse_export(data: object, file_name: str = "") -> dict:
    """The account and its videos from the extension's JSON. Photo posts are left out."""
    if not looks_like_export(data):
        raise BadExport("This isn't a TikTok file from the Chrome extension (no \"videos\" list in it).")
    videos, seen = [], set()
    for v in data["videos"]:
        if not isinstance(v, dict):
            continue
        href = str(v.get("href") or "")
        if PHOTO.search(href):
            continue
        mid = media_id(href) or (str(v.get("videoId")) if str(v.get("videoId") or "").isdigit() else None)
        if not mid or mid in seen:
            continue
        seen.add(mid)
        views = str(v.get("viewsText") or v.get("likesText") or "").strip()
        videos.append({"media_id": mid, "page_url": _page_url(mid, href), "views": views or None})
    if not videos:
        raise BadExport("No videos found in this file.")
    info = data.get("pageInfo") if isinstance(data.get("pageInfo"), dict) else {}
    first = next((v for v in data["videos"] if isinstance(v, dict)), {})
    slug = str(info.get("slug") or first.get("reelPageslug") or "").strip().lstrip("@")
    if not slug:
        raise BadExport("The file doesn't say which account the videos are from.")
    followers = str(info.get("followersText") or "").strip()
    if followers.lower().startswith("followers:"):
        followers = f"{followers.split(':', 1)[1].strip()} followers"
    return {
        "source": {
            "platform": PLATFORM,
            "slug": slug,
            "name": _name(info, first, slug),
            "url": str(info.get("url") or first.get("reelUrl") or f"https://www.tiktok.com/@{slug}").strip(),
            "followers": followers,
        },
        "reels": videos,
        "collected_at": str(data.get("collectedAt") or ""),
    }


def _best(video: dict) -> tuple[str | None, str | None]:
    """The address and quality label of the sharpest version (h264 first when two are equally sharp)."""
    options = []
    for b in video.get("bitrateInfo") or []:
        play = b.get("PlayAddr") or {}
        urls = play.get("UrlList") or []
        if urls:
            h = int(play.get("Height") or 0)
            w = int(play.get("Width") or 0)
            options.append((min(h, w) or h, str(b.get("CodecType", "")).startswith("h264"), int(b.get("Bitrate") or 0), urls[0]))
    if options:
        side, _, _, url = max(options)
        return url, f"{side}p" if side else "HD"
    url = video.get("playAddr") or video.get("downloadAddr")
    return (url, "SD") if url else (None, None)


def _video_page(url: str) -> tuple[dict, http.cookiejar.CookieJar]:
    """The video's page data and the visitor cookies TikTok handed out with it. TikTok now and then serves a page
    without the video in it, so that is tried a few times."""
    for attempt in range(PAGE_TRIES):
        if attempt:
            time.sleep(2 * attempt)
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        try:
            with opener.open(urllib.request.Request(url, headers=PAGE_HEADERS), timeout=TIMEOUT) as r:
                html = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise FetchError(f"TikTok answered {e.code} for this video") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise FetchError(f"Could not reach TikTok: {getattr(e, 'reason', e)}") from e
        m = PAGE_DATA.search(html)
        try:
            detail = json.loads(m.group(1))["__DEFAULT_SCOPE__"].get("webapp.video-detail") if m else None
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
            detail = None
        if detail:
            return detail, jar
    raise FetchError("TikTok didn't show the video page (it may be asking for a check). Try again later")


def video_info(mid: str, page_url: str | None = None) -> dict:
    """Where to download a public video from: {"url", "quality", "duration_ms", "title", "headers"}."""
    url = page_url if page_url and media_id(page_url) == mid else video_url(mid)
    detail, jar = _video_page(url)
    if detail.get("statusCode"):
        raise FetchError("TikTok says this video isn't available (it may be private or removed)")
    item = (detail.get("itemInfo") or {}).get("itemStruct") or {}
    if item.get("imagePost"):
        raise FetchError("This is a photo post, not a video")
    video = item.get("video") or {}
    file_url, quality = _best(video)
    if not file_url:
        raise FetchError("No video found on the TikTok page (it may be private or removed)")
    cookies = "; ".join(f"{c.name}={c.value}" for c in jar)
    duration = video.get("duration")
    return {
        "url": file_url,
        "quality": quality,
        "headers": {"Referer": "https://www.tiktok.com/", **({"Cookie": cookies} if cookies else {})},
        "duration_ms": int(duration) * 1000 if isinstance(duration, int | float) and duration else None,
        "title": (item.get("desc") or "")[:500] or None,
    }
