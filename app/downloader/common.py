"""What every platform shares: the errors shown to the user, saving a file to disk, and reading the details
(author, counts, tags …) out of a page's JSON."""

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
PAGE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-Dest": "document",
}
TIMEOUT = 45


class BadExport(ValueError):
    """The file or link isn't one we can read; the message is shown to the user."""


class FetchError(RuntimeError):
    """The video couldn't be fetched; the message is shown to the user."""


def download(url: str, dest: Path, progress: Callable[[int, int | None], None] | None = None,
             headers: dict | None = None) -> int:
    """Save the file at url to dest (via dest.part, so a cut-off download never looks finished). Returns its size."""
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    size = 0
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0) or None
            while chunk := r.read(1 << 16):
                f.write(chunk)
                size += len(chunk)
                if progress:
                    progress(size, total)
        if total and size < total:
            raise FetchError(f"The download stopped early ({size} of {total} bytes)")
        part.replace(dest)
        return size
    except urllib.error.HTTPError as e:
        raise FetchError(f"The video server answered {e.code}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise FetchError(f"The download failed: {getattr(e, 'reason', e)}") from e
    finally:
        part.unlink(missing_ok=True)


# ---------- reading details out of pages ----------

_DEC = json.JSONDecoder()
HASHTAG = re.compile(r"#([\w\u0300-\u036f\u0900-\u0dff]+)")  # letters of any script, with Indic vowel signs
MENTION = re.compile(r"(?<![\w.])@([A-Za-z0-9_.]{2,30})")
# parts of a platform's data that are huge or only short-lived file addresses: left out of raw_json
RAW_DROP = {"video_dash_manifest", "video_versions", "bitrateInfo", "playAddr", "downloadAddr", "PlayAddrStruct",
            "subtitleInfos", "playUrl", "formats", "requested_formats", "requested_downloads", "thumbnails",
            "automatic_captions", "subtitles", "heatmap", "http_headers", "fragments", "_format_sort_fields",
            "video_list", "__module_component_PolarisLoggedOutDesktopWWWMediaItem_media_videoPlayerModule",
            "__module_component_PolarisLoggedOutMobileMediaItem_media_videoData",
            "__module_operation_PolarisLoggedOutDesktopWWWMediaItem_media_videoPlayerModule",
            "__module_operation_PolarisLoggedOutMobileMediaItem_media_videoData", "organic_tracking_token",
            "tracking_params"}


def find_object(text: str, key: str, value: str, need: str | None = None, tries: int = 400) -> dict | None:
    """The JSON object in a page that has "key":"value" (and the key need), however deep it sits."""
    pat, pos = f'"{key}":"{value}"', 0
    while (at := text.find(pat, pos)) >= 0:
        pos, start = at + 1, at
        for _ in range(tries):
            start = text.rfind("{", 0, start)
            if start < 0:
                break
            try:
                obj, end = _DEC.raw_decode(text, start)
            except ValueError:
                continue
            if end > at and isinstance(obj, dict) and str(obj.get(key)) == value and (need is None or need in obj):
                return obj
    return None


def value_after(text: str, key: str, start: int = 0) -> object:
    """The JSON value written after the first "key": in the page (from start), or None."""
    at = text.find(f'"{key}":', start)
    if at < 0:
        return None
    try:
        return _DEC.raw_decode(text, at + len(key) + 3)[0]
    except ValueError:
        return None


def to_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return int(value)
    t = str(value).strip().replace(",", "")
    return int(float(t)) if re.fullmatch(r"\d+(?:\.\d+)?", t) else None


def text_tags(text: str | None) -> dict:
    """Hashtags and @mentions written in a caption."""
    text = text or ""
    return {"hashtag": list(dict.fromkeys(t.lower() for t in HASHTAG.findall(text))),
            "mention": list(dict.fromkeys(m.rstrip(".") for m in MENTION.findall(text)))}


def merge_tags(*groups: dict) -> dict:
    out: dict[str, list] = {}
    for g in groups:
        for kind, tags in (g or {}).items():
            out.setdefault(kind, [])
            out[kind].extend(t for t in tags if t and t not in out[kind])
    return {k: v for k, v in out.items() if v}


def trim_raw(obj: object, depth: int = 0) -> object:
    """A copy of a platform's data without the huge or short-lived parts."""
    if depth > 12:
        return None
    if isinstance(obj, dict):
        return {k: trim_raw(v, depth + 1) for k, v in obj.items() if k not in RAW_DROP}
    if isinstance(obj, list):
        return [trim_raw(v, depth + 1) for v in obj[:200]]
    return obj


def first_line(text: str | None, limit: int = 300) -> str | None:
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    return line[:limit] or None


def parse_count(text: object) -> int | None:
    """"3.5K" → 3500, "1M" → 1000000, "1,234" → 1234."""
    if text is None or text == "":
        return None
    if isinstance(text, int | float):
        return int(text)
    t = str(text).strip().replace(",", "").upper()
    for word in ("VIEWS", "VIEW", "PLAYS", "LIKES", "FOLLOWERS"):
        t = t.replace(word, "").strip()
    mult = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(t[-1:], 1)
    try:
        return int(float(t[:-1] if mult > 1 else t) * mult)
    except ValueError:
        return None
