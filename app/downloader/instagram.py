"""Instagram reels: read the Chrome extension's JSON export and fetch each public reel's video file.

No login is used. The export file also holds the browser's Instagram cookies (including the login session): they
are ignored and never stored or sent. A reel is read from its public page, or from its public embed page when the
main page doesn't show it, and saved as the ready-made MP4 with sound (usually 720p, H.264).
"""

import base64
import binascii
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from .common import PAGE_HEADERS, TIMEOUT, BadExport, FetchError

PLATFORM = "instagram"
NAME = "Instagram"
IG_HOSTS = re.compile(r"^(?:[a-z0-9-]+\.)*(?:instagram\.com|instagr\.am)$", re.IGNORECASE)
SHORTCODE = re.compile(r"/(?:reels?|p|tv)/([A-Za-z0-9_-]{5,40})")
VIDEO_VERSIONS = '"video_versions":'
EMBED_URL = re.compile(r'video_url\\*":\\*"(https:[^"]+?)\\*"')


def media_id(href: str) -> str | None:
    m = SHORTCODE.search(href or "")
    return m.group(1) if m else None


def reel_url(code: str) -> str:
    return f"https://www.instagram.com/reel/{code}/"


def owns_host(host: str) -> bool:
    return bool(IG_HOSTS.match(host))


def looks_like_export(data: object) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("reels"), list):
        return False
    if isinstance(data.get("instagramPageInfo"), dict):
        return True
    first = next((r for r in data["reels"] if isinstance(r, dict)), {})
    return "instagram.com" in str(first.get("reelUrl", ""))


def resolve_link(link: str) -> dict:
    """{"media_id", "page_url"} for a pasted Instagram link (with https://). Reel and post links are read directly;
    share links are opened to see where they lead."""
    code = media_id(link) if "/share/" not in link else None
    if not code:
        try:
            with urllib.request.urlopen(urllib.request.Request(link, headers=PAGE_HEADERS), timeout=TIMEOUT) as r:
                code = media_id(r.geturl())
        except (urllib.error.URLError, TimeoutError) as e:
            raise BadExport(f"couldn't open the link ({getattr(e, 'reason', e)})") from e
        if not code:
            raise BadExport("no reel found at this link")
    return {"media_id": code, "page_url": reel_url(code)}


def parse_export(data: object, file_name: str = "") -> dict:
    """The account and its reels from the extension's JSON. Cookies in the file are left out on purpose."""
    if not looks_like_export(data):
        raise BadExport("This isn't an Instagram file from the Chrome extension.")
    reels, seen = [], set()
    for r in data["reels"]:
        if not isinstance(r, dict):
            continue
        code = media_id(str(r.get("href", ""))) or str(r.get("reelId") or "").strip() or None
        if not code or not re.fullmatch(r"[A-Za-z0-9_-]{5,40}", code) or code in seen:
            continue
        seen.add(code)
        views = str(r.get("targetSpanText") or r.get("viewsText") or "").strip()
        reels.append({"media_id": code, "page_url": reel_url(code), "views": views or None})
    if not reels:
        raise BadExport("No reels found in this file.")
    info = data.get("instagramPageInfo") if isinstance(data.get("instagramPageInfo"), dict) else {}
    first = next((r for r in data["reels"] if isinstance(r, dict)), {})
    slug = str(info.get("slug") or first.get("reelPageslug") or "").strip().lstrip("@")
    if not slug:
        raise BadExport("The file doesn't say which account the reels are from.")
    name = str(first.get("reelPage") or info.get("pageName") or slug).strip()
    name = name.removesuffix("'s")
    return {
        "source": {
            "platform": PLATFORM,
            "slug": slug,
            "name": name,
            "url": str(info.get("url") or first.get("reelUrl") or f"https://www.instagram.com/{slug}/").strip(),
            "followers": str(info.get("followersText") or "").strip(),
        },
        "reels": reels,
        "collected_at": str(data.get("collectedAt") or ""),
    }


def _open(url: str) -> tuple[str, str]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=PAGE_HEADERS), timeout=TIMEOUT) as r:
            return r.geturl(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise FetchError("Instagram says this reel isn't there (it may be removed)") from e
        raise FetchError(f"Instagram answered {e.code} for this reel") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise FetchError(f"Could not reach Instagram: {getattr(e, 'reason', e)}") from e


def _details(url: str) -> dict:
    """Quality and length, from the tag Instagram puts in the file address."""
    m = re.search(r"[?&]efg=([^&]+)", url)
    if not m:
        return {}
    raw = urllib.parse.unquote(m.group(1))
    try:
        tag = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)))
    except (binascii.Error, ValueError):
        return {}
    vtag = str(tag.get("vencode_tag", ""))
    named = re.search(r"(\d{3,4})p\b", vtag)  # e.g. "..._720p"
    side = re.search(r"\.(\d{3,4})\.", vtag)  # e.g. ".720.": one side of the frame, not always the short one
    q = named or (side if side and int(side.group(1)) <= 1080 else None)
    dur = tag.get("duration_s")
    return {"quality": f"{q.group(1)}p" if q else None,
            "duration_ms": int(dur * 1000) if isinstance(dur, int | float) and dur > 0 else None}


def _from_page(html: str, code: str) -> tuple[str | None, str | None]:
    """The best ready-made MP4 address and the caption from the reel's own page."""
    at = html.find(f'"code":"{code}"')
    start = html.find(VIDEO_VERSIONS, max(at, 0))
    if start < 0:
        start = html.find(VIDEO_VERSIONS)
    if start < 0:
        return None, None
    try:
        versions, _ = json.JSONDecoder().raw_decode(html[start + len(VIDEO_VERSIONS):])
    except json.JSONDecodeError:
        return None, None
    urls = [v.get("url") for v in versions if isinstance(v, dict) and v.get("url")] if isinstance(versions, list) else []
    cap = re.search(r'"caption":\{[^{}]*?"text":"((?:[^"\\]|\\.)*)"', html[max(at, 0):])
    caption = None
    if cap:
        try:
            caption = json.loads(f'"{cap.group(1)}"')
        except json.JSONDecodeError:
            caption = None
    return (urls[0] if urls else None), caption


def _from_embed(html: str) -> str | None:
    m = EMBED_URL.search(html)
    if not m:
        return None
    url = m.group(1)
    for _ in range(3):  # the address sits in JSON inside JSON, so it's escaped more than once
        url = re.sub(r"\\+(?=/)", "", url)
        url = re.sub(r"\\+u([0-9a-fA-F]{4})", lambda u: chr(int(u.group(1), 16)), url)
    return url


def video_info(code: str, page_url: str | None = None) -> dict:
    """Where to download a public reel from: {"url", "quality", "duration_ms", "title", "headers"}."""
    final, html = _open(reel_url(code))
    file_url, caption = (None, None) if "/accounts/login" in final else _from_page(html, code)
    if not file_url:
        final, html = _open(reel_url(code) + "embed/captioned/")
        if "/accounts/login" not in final:
            file_url = _from_embed(html)
    if not file_url:
        raise FetchError("No video found for this reel (it may be private, removed, a photo post, or Instagram "
                         "wants a login right now; try again later)")
    details = _details(file_url)
    return {
        "url": file_url,
        "quality": details.get("quality") or "HD",
        "headers": None,
        "duration_ms": details.get("duration_ms"),
        "title": (caption or "")[:500] or None,
    }
