"""Topic Search: type a topic, however it is spelled, and get what suits it from every database (its page is in
static/tools/topics/).

dictionary.py  the topics it knows, with their English, Arabic, Bangla and Urdu names
text.py        comparing words: endings, accents, and how a word sounds
understand.py  which topics and which scholar a search is about
think.py       plain sentences: the AI picks the closest topics
index.py       talks, quotes, footage, downloads and reels, kept in memory and read again when they change
search.py      ranking
trends.py      what is trending on YouTube, as topics of this library
used.py        what was made into a reel or uploaded already
listen.py      hears what is said in the downloads, when it is switched on
meaning.py     finds what means the same in other words, with a small model
store.py       topics.db: what is marked, kept in collections, heard, and what things mean
routes.py      /api/topics/...

The other tools' databases are only read."""

from .listen import listener
from .meaning import meaning as by_meaning
from .routes import router


def start() -> None:
    listener.start()
    by_meaning.start()


def stop() -> None:
    listener.stop()
    by_meaning.stop()


__all__ = ["router", "start", "stop"]
