"""Reel Generator: the engine side of the tool (its page is in static/tools/reel-generator/).

A narration is transcribed, matched to analyzed library footage, edited and exported as a reel.
"""

from . import store
from .routes import router, worker

__all__ = ["router", "start", "stop"]


def start() -> None:
    if store.init():  # if reels.db could not be upgraded, the page says so and nothing runs
        worker.start()


def stop() -> None:
    worker.stop()
