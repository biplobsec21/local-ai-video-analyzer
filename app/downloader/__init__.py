"""Download Any Content: the engine side of the tool (its page is in static/tools/download/)."""

from . import store
from .routes import router, worker

__all__ = ["router", "start", "stop"]


def start() -> None:
    store.init()
    worker.start()


def stop() -> None:
    worker.stop()
