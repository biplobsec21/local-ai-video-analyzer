"""Exported Items: every finished video on this Mac, and which channel and playlists each one is on (its page is in
static/tools/exported-items/).

store.py    data/exported.db: the folders to look in, and every video found in them with its checksum
scanner.py  looks through the folders in the background
items.py    puts the videos next to the uploads, the channels and the playlists that Platforms knows about
routes.py   /api/exported-items/...

A folder with a list of its shorts (index.csv: number, title, theme, when to post) is a series: app/series.py.
"""

from . import store
from .routes import router, runner

__all__ = ["router", "start", "stop"]


def start() -> None:
    store.init()


def stop() -> None:
    runner.stop()
