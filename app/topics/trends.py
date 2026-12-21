"""What is trending on YouTube, as topics of this library: a channel's Trends list (Platforms) read title by title.

It asks platforms/routes.py for the list, so both pages show the same one and a YouTube search is paid for once."""

import re
from collections import Counter
from collections.abc import Callable
from functools import lru_cache

from ..platforms import routes as platforms
from ..platforms import store as channels
from .dictionary import TOPICS
from .search import named, topic_want
from .text import flat, stem, words
from .understand import FILLER, understand

MOST_TOPICS, MOST_WORDS, MOST_OTHER = 8, 10, 8
PILE = 2  # hashtags of more topics than this are there to be found, not to say what the Short is about
EVERYWHERE = {"quran", "social-media"}  # #quran and #tiktok are put on anything
HASHTAG = re.compile(r"#[^\s#]+")
CHAPTER = re.compile(r"\b(?:surah|surat|sura) (?:(?:al|an|ar|as|at|az|ad|ash|ya) )?\w+")
# In nearly every title of such a list, so they say nothing about it (nor would the library find anything by them)
PLAIN = {stem(w) for w in """short shorts shortsfeed shortfeed ytshorts youtubeshorts viralshorts viralvideo shortsvideo trending trendingshorts viral
fyp foryou foryoupage explorepage tiktok reels reel instagram youtube video videos status trend new full official part best beautiful
islam islamic muslim muslims allah quran islamicshorts islamicvideo islamicstatus islamicvlog quranshorts emotional emotion
subhanallah mashallah alhamdulillah""".split()} | {stem(w) for w in FILLER}


def list_channels() -> list[dict]:
    """The channels on the Platforms page: connected, or waiting to be signed in to again. One that was removed is kept in
    the database for its uploads only."""
    return [{"id": a["id"], "name": a["title"] or a["handle"] or "Channel", "connected": a["status"] == "connected", "expired": a["status"] == "expired"}
            for a in channels.accounts("youtube") if a["status"] != "disconnected"]


@lru_cache(maxsize=1)
def _joined() -> dict[str, str]:
    """Topic names as a hashtag has them: surahalfatiha, laylatulqadr."""
    out: dict[str, str] = {}
    for t in TOPICS.values():
        for n in t.names:
            one = "".join(words(n))
            if len(one) >= 5:
                out.setdefault(one, t.id)
    return out


def _named_in(text: str) -> list[str]:
    here = flat(text)
    found = [t for t in TOPICS if named(here, topic_want(t))]
    found += [t for w in words(text) if (t := _joined().get(w))]
    return list(dict.fromkeys(found))


def _pile(tags: list[str]) -> list[str]:
    found = [t for t in _named_in(" | ".join(tags)) if t not in EVERYWHERE]
    return found if len(found) <= PILE else []


def topics_of(video: dict) -> list[str]:
    """The topics a Short names in its title and hashtags; when there are none, in its tags."""
    title = video.get("title") or ""
    said = HASHTAG.sub(" ", title)
    found = _named_in(said)
    for name in CHAPTER.findall(" ".join(words(said))):  # spelled in many ways: Fateha, Fatihah
        found += understand(name, lambda w: False).topics
    found += _pile(HASHTAG.findall(title))
    found = list(dict.fromkeys(found)) or _pile(video.get("tags") or [])
    chapters = [t for t in found if TOPICS[t].group == "quran" and t != "quran"]
    return chapters or found  # "Surah Al-Fatiha, prayer for guidance" is about the chapter


def _says_something(video: dict) -> bool:
    """A title of hashtags alone tells nobody what the Short is about."""
    return len([w for w in words(HASHTAG.sub(" ", video.get("title") or "")) if len(w) > 1 and stem(w) not in PLAIN]) >= 2


def _short(v: dict) -> dict:
    return {k: v.get(k) for k in ("id", "title", "url", "channel", "thumbnail", "views", "per_hour")}


def by_topic(videos: list[dict], measure: str, plan: Callable[[str], dict]) -> dict:
    """The topics of these Shorts, the ones that get the most views first; the words that keep coming back; and the Shorts
    that name no topic. measure: per_hour or views. plan(topic): how much there is for it in the library."""
    found: dict[str, list[dict]] = {}
    other, seen = [], Counter()
    for v in videos:
        ids = topics_of(v)
        for t in ids:
            found.setdefault(t, []).append(v)
        if not ids:
            if _says_something(v):
                other.append(_short(v))
            seen.update({w for w in words(v.get("title")) if len(w) > 3 and not w.isdigit() and stem(w) not in PLAIN})
    size = lambda vs: sum(v.get(measure) or 0 for v in vs)
    order = sorted(found, key=lambda t: -size(found[t]))[:MOST_TOPICS]
    return {"looked": len(videos),
            "topics": [{"id": t, "name": TOPICS[t].name, "shorts": len(found[t]), "amount": size(found[t]),
                        "top": _short(max(found[t], key=lambda v: v.get(measure) or 0)), "plan": plan(t)} for t in order],
            "words": [w for w, n in seen.most_common(MOST_WORDS) if n > 1], "other": other[:MOST_OTHER]}


def read(account: int, region: str, refresh: bool, plan: Callable[[str], dict]) -> dict:
    got = platforms.trend_radar(account, region=region, q="", refresh=refresh)
    return {"region": got["region"], "regions": got["regions"], "checked_at": got["checked_at"],
            "rising": by_topic(got["rising"], "per_hour", plan), "viral": by_topic(got["viral"], "views", plan)}
