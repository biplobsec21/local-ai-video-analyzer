"""Scholars: talks by scholars, kept apart from the footage library and analyzed by what is said (its page is in
static/tools/scholars/). It has its own database, so a talk never shows among the footage and never ends up behind
a reel's narration."""

from . import store
from .routes import router, worker

__all__ = ["router", "start", "stop"]


def start() -> None:
    store.init()
    worker.start()


def stop() -> None:
    worker.stop()
