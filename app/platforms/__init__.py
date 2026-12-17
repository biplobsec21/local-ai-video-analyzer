"""Platforms: connect social accounts and upload to them (its page is in static/tools/platforms/).

YouTube works now (youtube.py, and sync.py to read a channel back); Facebook, TikTok and Instagram are listed as
coming soon.
"""

import logging

from . import store
from .routes import router, worker
from .youtube import CALLBACK_PATH

__all__ = ["router", "start", "stop"]


class _HideSignInCode(logging.Filter):
    """Keep Google's one-time sign-in code out of the server's request log."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and args[2].startswith(CALLBACK_PATH):
            record.args = (*args[:2], CALLBACK_PATH, *args[3:])
        return True


class _HideUploadAddress(logging.Filter):
    """httpx logs every request's address; an unfinished YouTube upload's address (upload_id=…) works like a key to
    that upload, so only its path is logged."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 2 and "upload_id=" in str(args[1]):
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
