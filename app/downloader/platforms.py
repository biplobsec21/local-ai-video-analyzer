"""The sites videos can be downloaded from. Each module offers the same functions:

PLATFORM, NAME                 id stored in the database, and the name shown
owns_host(host)                is this link for this site?
resolve_link(link)             {"media_id", "page_url"} for a pasted link (raises BadExport)
looks_like_export(data)        is this JSON the site's Chrome extension file?
parse_export(data, file_name) {"source", "reels", "collected_at"} from that file (raises BadExport)
video_info(media_id, page_url) {"url", "quality", "headers", "duration_ms", "title"} (raises FetchError)
  or save(media_id, page_url, dest, progress, stage) for a site that downloads the file itself:
                               {"file_size", "quality", "duration_ms", "title", and "file_path" if it isn't
                               dest, e.g. an image} (raises FetchError)
A post from parse_export may have "given": the post's data as the extension saw it. It is stored with the item and
passed to save() and info() as given=…, so the site's page needn't be opened (Pinterest).
"""

import re
import urllib.parse

from . import facebook, instagram, pinterest, tiktok, youtube
from .common import BadExport

# Instagram before Facebook: both extensions' files have a "reels" list
PLATFORMS = {m.PLATFORM: m for m in (instagram, facebook, tiktok, youtube, pinterest)}
NAMES_OR = "Facebook, Instagram, TikTok, YouTube or Pinterest"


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
    raise BadExport(f"not a {NAMES_OR} link")


def for_export(data: object):
    for m in PLATFORMS.values():
        if m.looks_like_export(data):
            return m
    raise BadExport("This isn't a file from the Facebook, Instagram, TikTok, YouTube or Pinterest Chrome extension.")
