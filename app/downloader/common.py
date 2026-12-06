"""What every platform shares: the errors shown to the user and saving a video file to disk."""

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
