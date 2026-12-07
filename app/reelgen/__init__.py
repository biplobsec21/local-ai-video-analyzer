"""Reel Generator: the engine side of the tool (its page is in static/tools/reel-generator/).

A narration is transcribed, matched to analyzed library footage, edited and exported as a reel.
"""

from . import store
from .routes import router, worker

__all__ = ["router", "start", "stop"]


def start() -> None:
    store.init()
    worker.start()


def stop() -> None:
    worker.stop()
