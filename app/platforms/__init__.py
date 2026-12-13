"""Platforms: connect social accounts and upload to them (its page is in static/tools/platforms/).

YouTube works now (youtube.py); Facebook, TikTok and Instagram are listed as coming soon.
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


_filter = _HideSignInCode()


def start() -> None:
    access = logging.getLogger("uvicorn.access")
    if _filter not in access.filters:
        access.addFilter(_filter)
    store.init()
    worker.start()


def stop() -> None:
    worker.stop()
