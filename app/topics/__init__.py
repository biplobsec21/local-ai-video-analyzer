"""Topic Search: type a topic, however it is spelled, and get what suits it from every database (its page is in
static/tools/topics/).

dictionary.py  the topics it knows, with their English, Arabic, Bangla and Urdu names
text.py        comparing words: endings, accents, and how a word sounds
understand.py  which topics and which scholar a search is about
think.py       plain sentences: the AI picks the closest topics
index.py       talks, quotes, footage, downloads and reels, kept in memory and read again when they change
search.py      ranking
routes.py      /api/topics/...

It writes nothing: there is no database of its own."""

from .routes import router

__all__ = ["router"]
