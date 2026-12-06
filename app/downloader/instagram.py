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

from .common import (
    PAGE_HEADERS,
    TIMEOUT,
    BadExport,
    FetchError,
    find_object,
    first_line,
    merge_tags,
    text_tags,
    to_int,
    trim_raw,
)

PLATFORM = "instagram"
NAME = "Instagram"
IG_HOSTS = re.compile(r"^(?:[a-z0-9-]+\.)*(?:instagram\.com|instagr\.am)$", re.IGNORECASE)
SHORTCODE = re.compile(r"/(?:reels?|p|tv)/([A-Za-z0-9_-]{5,40})")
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


def _post(html: str, code: str) -> dict | None:
    """The reel's own data in its page (the page also holds other reels, so it is found by its code)."""
    return find_object(html, "code", code, need="taken_at")


def _from_page(post: dict | None) -> str | None:
    """The best ready-made MP4 address."""
    versions = (post or {}).get("video_versions") or []
    urls = [v.get("url") for v in versions if isinstance(v, dict) and v.get("url")]
    return urls[0] if urls else None


PRODUCTS = {"clips": "reel", "feed": "post", "igtv": "igtv", "carousel_container": "carousel"}


def details(post: dict, code: str) -> dict:
    """Everything the reel's page says about it, in the shape store.save_details takes."""
    user = post.get("user") or {}
    caption = (post.get("caption") or {}).get("text") or ""
    clips = post.get("clips_metadata") or {}
    music = (clips.get("music_info") or {}).get("music_asset_info") or {}
    sound = clips.get("original_sound_info") or {}
    candidates = (post.get("image_versions2") or {}).get("candidates") or []
    loc = post.get("location") or {}
    username = user.get("username")
    tagged = [((t.get("user") or {}).get("username") or (t.get("user") or {}).get("full_name"))
              for t in (post.get("usertags") or {}).get("in") or []]
    coauthors = [c.get("username") for c in post.get("coauthor_producers") or [] if c.get("username")]
    return {
        "platform": PLATFORM,
        "kind": "video" if post.get("media_type") == 2 or post.get("video_versions") else "image",
        "product": PRODUCTS.get(str(post.get("product_type")), post.get("product_type")),
        "canonical_url": reel_url(code),
        "title": first_line(caption),
        "description": caption or None,
        "published_at": to_int(post.get("taken_at")),
        "duration_ms": int(post["video_duration"] * 1000) if isinstance(post.get("video_duration"), int | float) else None,
        "width": to_int(post.get("original_width")),
        "height": to_int(post.get("original_height")),
        "view_count": to_int(post.get("play_count") or post.get("ig_play_count") or post.get("view_count")),
        "like_count": to_int(post.get("like_count")),
        "comment_count": to_int(post.get("comment_count")),
        "music_id": str(music.get("audio_asset_id") or sound.get("audio_asset_id") or "") or None,
        "music_title": music.get("title") or sound.get("original_audio_title") or None,
        "music_artist": music.get("display_artist") or (sound.get("ig_artist") or {}).get("username") or None,
        "music_original": 1 if sound and not music else (0 if music else None),
        "location": loc.get("name") if isinstance(loc, dict) else None,
        "thumbnail_url": (candidates[0].get("url") if candidates else None) or post.get("display_uri"),
        "accessibility_caption": post.get("accessibility_caption"),
        "has_audio": post.get("has_audio"),
        "coauthors": coauthors or None,
        "author": {
            "id": user.get("pk") or user.get("id"),
            "username": username,
            "name": user.get("full_name") or None,
            "url": f"https://www.instagram.com/{username}/" if username else None,
            "avatar_url": user.get("profile_pic_url"),
            "verified": int(bool(user.get("is_verified"))) if "is_verified" in user else None,
            "raw": trim_raw(user),
        },
        "tags": merge_tags(text_tags(caption), {"tagged": [t for t in tagged if t]}, {"mention": coauthors}),
        "raw": trim_raw(post),
    }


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
    """Where to download a public reel from: {"url", "quality", "duration_ms", "title", "headers", "details"}."""
    final, html = _open(reel_url(code))
    post = None if "/accounts/login" in final else _post(html, code)
    file_url = _from_page(post)
    if not file_url:
        final, html = _open(reel_url(code) + "embed/captioned/")
        if "/accounts/login" not in final:
            file_url = _from_embed(html)
    if not file_url:
        raise FetchError("No video found for this reel (it may be private, removed, a photo post, or Instagram "
                         "wants a login right now; try again later)")
    tag = _details(file_url)
    info = details(post, code) if post else {"platform": PLATFORM, "kind": "video", "product": "reel"}
    info["duration_ms"] = info.get("duration_ms") or tag.get("duration_ms")
    return {
        "url": file_url,
        "quality": tag.get("quality") or "HD",
        "headers": None,
        "duration_ms": info["duration_ms"],
        "title": (info.get("description") or "")[:500] or None,
        "details": info,
    }
