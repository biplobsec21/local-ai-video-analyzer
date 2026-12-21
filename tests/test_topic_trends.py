"""Topic Search's trends: which topics the Shorts in a channel's Trends list are about. YouTube is never asked.

    uv run python -m unittest tests.test_topic_trends -v
"""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="topic-trends-tests-"))  # never the real library

from fastapi import HTTPException

from app.platforms import routes as platforms
from app.topics import routes, trends


def short(title, per_hour=10, views=100, tags=(), vid=None):
    return {"id": vid or title, "title": title, "url": f"https://www.youtube.com/shorts/{vid or 'x'}", "channel": "Somebody", "thumbnail": None,
            "views": views, "per_hour": per_hour, "tags": list(tags), "published_at": "2026-12-20T10:00:00Z"}


def about(title, tags=()):
    return trends.topics_of(short(title, tags=tags))


class TopicsOfTest(unittest.TestCase):
    def test_the_title_and_its_hashtags(self):
        for title, want in {
            "When The Storm Came, His Salah Protected Him | Day 490": ["salah"],
            "The Voice That Touches Every Soul | Power of Azan #shorts": ["adhan"],
            "My day #laylatulqadr #shorts": ["laylat-al-qadr"],
            "#quranshorts #surahalfatiha #quran": ["surah-fatiha"],
            "The girl helped the boy": [],
        }.items():
            with self.subTest(title):
                self.assertEqual(about(title), want)

    def test_a_chapter_is_what_the_short_is_about(self):
        self.assertEqual(about("Surah Al-Fatiha, Prayer for Guidance #quran"), ["surah-fatiha"])
        self.assertEqual(about("Surah Al Fateha|#islamicshorts"), ["surah-fatiha"])

    def test_hashtags_put_on_anything_say_nothing(self):
        self.assertEqual(about("The girl helped the boy #quran #tiktok"), [])
        self.assertEqual(about("Team Islamic #iman #makkah #hijab #ramadan"), [])

    def test_tags_only_when_the_title_has_none(self):
        self.assertEqual(about("Watch until the end", ["Namaz"]), ["salah"])
        self.assertEqual(about("The power of Azan", ["Namaz"]), ["adhan"])


class ByTopicTest(unittest.TestCase):
    def test_most_views_first_with_what_the_library_has(self):
        got = trends.by_topic([short("Azan one", 50), short("Salah one", 40, vid="best"), short("Salah two", 30), short("The girl helped him", 99)],
                              "per_hour", lambda t: {"topic": t})
        self.assertEqual([(t["id"], t["shorts"], t["amount"], t["top"]["title"], t["plan"]) for t in got["topics"]],
                         [("salah", 2, 70, "Salah one", {"topic": "salah"}), ("adhan", 1, 50, "Azan one", {"topic": "adhan"})])
        self.assertEqual(([o["title"] for o in got["other"]], got["looked"]), (["The girl helped him"], 4))

    def test_words_that_keep_coming_back(self):
        got = trends.by_topic([short("Allah ki madad #shorts #islamic"), short("Khas madad #viral #islamic"), short("islamicvlog #islam #shorts")],
                              "views", lambda t: {})
        self.assertEqual(got["words"], ["madad"])
        self.assertNotIn("islamicvlog #islam #shorts", [o["title"] for o in got["other"]])

    def test_nothing_trending(self):
        self.assertEqual(trends.by_topic([], "views", lambda t: {}), {"looked": 0, "topics": [], "words": [], "other": []})


class RouteTest(unittest.TestCase):
    def setUp(self):
        platforms._radar_cache.clear()
        self.addCleanup(platforms._radar_cache.clear)
        for target, name, value in ((routes, "_plan", lambda t: {"talks": 3, "posts": 1, "state": "few"}), (routes.index, "refresh", lambda: None),
                                    (routes.used, "refresh", lambda: None), (platforms, "_account", lambda pk: {"id": pk})):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(platforms.youtube, "trending", side_effect=lambda a, q, **k: [short("Salah one")])
        self.asked = p.start()
        self.addCleanup(p.stop)

    def test_shares_its_list_with_platforms(self):
        platforms.trend_radar(3, region="bd")
        self.assertEqual(self.asked.call_count, 2)
        got = routes.trending(3, region="bd")
        self.assertEqual(self.asked.call_count, 2)  # YouTube wasn't asked again
        self.assertEqual((got["region"]["id"], got["rising"]["topics"][0]["id"], got["viral"]["topics"][0]["plan"]["state"]), ("bd", "salah", "few"))
        routes.trending(3, region="bd", refresh=True)
        self.assertEqual(self.asked.call_count, 4)

    def test_says_what_youtube_said_when_it_fails(self):
        self.asked.side_effect = platforms.youtube.YouTubeError("Today's quota is used up.")
        with self.assertRaises(HTTPException) as e:
            routes.trending(3)
        self.assertIn("quota", str(e.exception.detail))

    def test_channels_are_the_youtube_ones(self):
        rows = [{"id": 1, "title": "One", "handle": "@one", "status": "connected"}, {"id": 2, "title": None, "handle": "@two", "status": "expired"},
                {"id": 3, "title": "Removed", "handle": "@three", "status": "disconnected"}]
        with mock.patch.object(trends.channels, "accounts", return_value=rows) as accounts:
            self.assertEqual(routes.trend_channels()["channels"], [{"id": 1, "name": "One", "connected": True, "expired": False},
                                                                   {"id": 2, "name": "@two", "connected": False, "expired": True}])
        accounts.assert_called_once_with("youtube")


if __name__ == "__main__":
    unittest.main()
