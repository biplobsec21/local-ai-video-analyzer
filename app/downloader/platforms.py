"""The sites videos can be downloaded from. Each module offers the same functions:

PLATFORM, NAME                 id stored in the database, and the name shown
owns_host(host)                is this link for this site?
resolve_link(link)             {"media_id", "page_url"} for a pasted link (raises BadExport)
looks_like_export(data)        is this JSON the site's Chrome extension file?
parse_export(data)             {"source", "reels", "collected_at"} from that file (raises BadExport)
video_info(media_id, page_url) {"url", "quality", "headers", "duration_ms", "title"} (raises FetchError)
"""

import re
import urllib.parse

from . import facebook, tiktok
from .common import BadExport

PLATFORMS = {m.PLATFORM: m for m in (facebook, tiktok)}
NAMES = " or ".join(m.NAME for m in PLATFORMS.values())


def get(platform: str):
    return PLATFORMS[platform]


def normalize(link: str) -> str:
    link = link.strip()
    return link if re.match(r"^https?://", link, re.IGNORECASE) else "https://" + link


def for_link(link: str):
    """The platform module a link belongs to (link already normalized). Raises BadExport if none does."""
    host = urllib.parse.urlsplit(link).hostname or ""
    for m in PLATFORMS.values():
        if m.owns_host(host):
            return m
    raise BadExport(f"not a {NAMES} link")


def for_export(data: object):
    for m in PLATFORMS.values():
        if m.looks_like_export(data):
            return m
    raise BadExport(f"This isn't a file from the {NAMES} Chrome extension.")
