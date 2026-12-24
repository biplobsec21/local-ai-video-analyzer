"""Platforms: connect social accounts and upload to them (its page is in static/tools/platforms/).

YouTube (youtube.py), Facebook Pages (facebook.py: reels and stories; posts.py: words, photos and links) and the
Instagram account linked to a Page (instagram.py); sync.py reads them back. TikTok is listed as coming soon.
"""

import logging

from . import bulk, store
from .routes import router, worker
from .facebook import CALLBACK_PATH as FB_CALLBACK_PATH
from .youtube import CALLBACK_PATH
from . import posts

__all__ = ["router", "start", "stop"]


router.include_router(bulk.router)  # /api/platforms/bulk/...
router.include_router(posts.router)  # /api/platforms/facebook/.../posts


class _HideSignInCode(logging.Filter):
    """Keep Google's and Facebook's one-time sign-in codes out of the server's request log."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            for path in (CALLBACK_PATH, FB_CALLBACK_PATH):
                if args[2].startswith(path):
                    record.args = (*args[:2], path, *args[3:])
        return True


class _HideUploadAddress(logging.Filter):
    """httpx logs every request's address; an unfinished YouTube upload's address (upload_id=…) works like a key to
    that upload, and a Facebook address may carry a sign-in code or a proof, so only their path is logged."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 2 and ("upload_id=" in str(args[1]) or "facebook.com" in str(args[1])):
            record.args = (args[0], str(args[1]).split("?")[0] + "?…", *args[2:])
        return True


_filter = _HideSignInCode()
_upload_filter = _HideUploadAddress()


def start() -> None:
    access = logging.getLogger("uvicorn.access")
    if _filter not in access.filters:
        access.addFilter(_filter)
    httpx_log = logging.getLogger("httpx")
    if _upload_filter not in httpx_log.filters:
        httpx_log.addFilter(_upload_filter)
    store.init()
    worker.start()


def stop() -> None:
    worker.stop()
