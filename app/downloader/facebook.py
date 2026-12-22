"""Facebook reels: read the Chrome extension's JSON export and fetch each public reel's video file.

No login is used. The export file may contain the browser's Facebook cookies: they are ignored and never stored.
"""

import json
import re
import urllib.error
import urllib.request

from .common import (
    PAGE_HEADERS,
    TIMEOUT,
    BadExport,
    FetchError,
    first_line,
    merge_tags,
    parse_count,
    text_tags,
    to_int,
    value_after,
)

PLATFORM = "facebook"
NAME = "Facebook"
MEDIA_ID = re.compile(r"/(?:reel|videos)/(\d+)|[?&]v=(\d+)")
FB_HOSTS = re.compile(r"^(?:[a-z0-9-]+\.)*(?:facebook\.com|fb\.com|fb\.watch)$", re.IGNORECASE)
OG_URL = re.compile(r'<meta\s+property="og:url"\s+content="([^"]+)"')
HD = (r'"browser_native_hd_url":"(.*?)"', r'"playable_url_quality_hd":"(.*?)"')
SD = (r'"browser_native_sd_url":"(.*?)"', r'"playable_url":"(.*?)"')
ADULTS_ONLY = "CometAgeInappropriate"  # the page Facebook shows logged-out visitors in place of an 18+ reel


def media_id(href: str) -> str | None:
    m = MEDIA_ID.search(href or "")
    return (m.group(1) or m.group(2)) if m else None


def owns_host(host: str) -> bool:
    return bool(FB_HOSTS.match(host))


def looks_like_export(data: object) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("reels"), list) or "instagramPageInfo" in data:
        return False
    first = next((r for r in data["reels"] if isinstance(r, dict)), {})
    return "instagram.com" not in str(first.get("reelUrl", ""))


def resolve_link(link: str) -> dict:
    """{"media_id", "page_url"} for a pasted Facebook link (with https://). Reel, video and watch links are read
    directly; share and fb.watch links are opened to see where they lead. Raises BadExport if there's no video."""
    mid = media_id(link)
    if mid:
        return {"media_id": mid, "page_url": reel_url(mid)}
    try:
        with urllib.request.urlopen(urllib.request.Request(link, headers=PAGE_HEADERS), timeout=TIMEOUT) as r:
            final = r.geturl()
            html = r.read(2_000_000).decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError) as e:
        raise BadExport(f"couldn't open the link ({getattr(e, 'reason', e)})") from e
    og = OG_URL.search(html)
    mid = media_id(final) or (og and media_id(og.group(1).replace("&amp;", "&")))
    if not mid:
        raise BadExport("no video found at this link")
    return {"media_id": mid, "page_url": reel_url(mid)}


def reel_url(mid: str) -> str:
    return f"https://www.facebook.com/reel/{mid}/"


def parse_export(data: object, file_name: str = "") -> dict:
    """The page and its reels from the extension's JSON. Cookies in the file are left out on purpose."""
    if not isinstance(data, dict) or not isinstance(data.get("reels"), list):
        raise BadExport("This isn't a reels file from the Chrome extension (no \"reels\" list in it).")
    reels, seen = [], set()
    for r in data["reels"]:
        if not isinstance(r, dict):
            continue
        mid = media_id(str(r.get("href", "")))
        if not mid or mid in seen:
            continue
        seen.add(mid)
        reels.append({"media_id": mid, "page_url": reel_url(mid), "views": str(r.get("targetSpanText") or "") or None})
    if not reels:
        raise BadExport("No reels found in this file.")
    info = data.get("fbPageInfo") if isinstance(data.get("fbPageInfo"), dict) else {}
    first = next((r for r in data["reels"] if isinstance(r, dict)), {})
    slug = str(info.get("slug") or first.get("reelPageslug") or "").strip()
    if not slug:
        raise BadExport("The file doesn't say which page the reels are from.")
    return {
        "source": {
            "platform": PLATFORM,
            "slug": slug,
            "name": str(info.get("pageName") or first.get("reelPage") or "").strip(),
            "url": str(info.get("url") or first.get("reelUrl") or "").strip(),
            "followers": str(info.get("followersText") or "").strip(),
        },
        "reels": reels,
        "collected_at": str(data.get("collectedAt") or ""),
    }


def _first(html: str, patterns: tuple[str, ...]) -> str | None:
    for p in patterns:
        m = re.search(p, html)
        if m and m.group(1):
            try:
                return json.loads(f'"{m.group(1)}"')
            except json.JSONDecodeError:
                continue
    return None


def _meta(html: str, prop: str) -> str | None:
    m = re.search(rf'<meta\s+(?:property|name)="{re.escape(prop)}"\s+content="([^"]*)"', html)
    return m.group(1) if m else None


def details(html: str, mid: str) -> dict:
    """Everything a logged-out visitor's reel page says about it, in the shape store.save_details takes.
    (Facebook doesn't show view counts to logged-out visitors; those come from the extension's file.)"""
    owner = value_after(html, "video_owner")
    owner = owner if isinstance(owner, dict) else {}
    thumb = value_after(html, "preferred_thumbnail")
    thumb = ((thumb or {}).get("image") or {}).get("uri") if isinstance(thumb, dict) else None
    message = value_after(html, "message")
    text = message.get("text") if isinstance(message, dict) else None
    text = text or _meta(html, "og:description") or None
    reactors = value_after(html, "unified_reactors")
    sound = value_after(html, "soundtrack_info")
    sound = sound if isinstance(sound, dict) else {}
    track = value_after(html, "track_title")
    post_id = value_after(html, "post_id")
    avatar = owner.get("displayPicture") or owner.get("profile_picture") or {}
    return {
        "platform": PLATFORM,
        "kind": "video",
        "product": "reel",
        "canonical_url": reel_url(mid),
        "title": first_line(text),
        "description": text,
        "published_at": to_int(value_after(html, "creation_time")),
        "duration_ms": to_int(value_after(html, "playable_duration_in_ms")),
        "like_count": to_int(reactors.get("count")) if isinstance(reactors, dict) else None,
        "comment_count": to_int(value_after(html, "total_comment_count")),
        "share_count": parse_count(value_after(html, "share_count_reduced")),
        "music_id": str(sound["id"]) if sound.get("id") else None,
        "music_title": track if isinstance(track, str) else None,
        "music_original": (1 if "original audio" in track.lower() else 0) if isinstance(track, str) else None,
        "thumbnail_url": thumb or _meta(html, "og:image"),
        "post_id": post_id if isinstance(post_id, str) else None,
        "sound_type": sound.get("type"),
        "author": {
            "id": owner.get("id"),
            "name": owner.get("name"),
            "url": owner.get("url"),
            "avatar_url": avatar.get("uri") if isinstance(avatar, dict) else None,
            "verified": int(bool(owner.get("is_verified"))) if "is_verified" in owner else None,
            "raw": {k: v for k, v in owner.items() if k in ("__typename", "id", "name", "url", "is_verified")},
        },
        "tags": merge_tags(text_tags(text)),
    }


def video_info(mid: str, page_url: str | None = None) -> dict:
    """Where to download a public reel from: {"url", "quality", "duration_ms", "title", "headers", "details"}.
    HD when there is."""
    req = urllib.request.Request(reel_url(mid), headers=PAGE_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            final = r.geturl()
            html = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise FetchError(f"Facebook answered {e.code} for this reel") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise FetchError(f"Could not reach Facebook: {getattr(e, 'reason', e)}") from e
    if "/login" in final or "checkpoint" in final:
        raise FetchError("Facebook asked to log in for this reel (it may be private or removed)")
    html = html.replace("&quot;", '"').replace("&amp;", "&")
    hd, sd = _first(html, HD), _first(html, SD)
    if not hd and not sd:
        if ADULTS_ONLY in html:
            raise FetchError("Facebook marks this reel 18+, so it can't be downloaded without logging in")
        raise FetchError("No video found on the reel's page (it may be private, removed or not public)")
    dur = re.search(r'"playable_duration_in_ms":(\d+)', html)
    title = re.search(r'<meta\s+name="description"\s+content="(.*?)"', html)
    return {
        "url": hd or sd,
        "quality": "HD" if hd else "SD",
        "headers": None,
        "duration_ms": int(dur.group(1)) if dur else None,
        "title": title.group(1)[:500] if title else None,
        "details": details(html, mid),
    }

