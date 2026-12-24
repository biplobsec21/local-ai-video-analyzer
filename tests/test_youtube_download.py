"""The YouTube extension's file on Download Any Content: which videos it lists, and the list it makes. Nothing is fetched.

    uv run python -m unittest tests.test_youtube_download -v
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="youtube-download-tests-"))  # never the real library

from fastapi.testclient import TestClient

from app import main
from app.downloader import platforms, store, tiktok, youtube
from app.downloader.common import BadExport


def row(href, video_id="", views=""):
    return {"href": href, "videoId": video_id, "viewsText": views, "videoTitle": "A talk", "videoPageslug": "SomeChannel"}


def export(*rows, **page):
    return {"platform": "YouTube", "collectedAt": "2026-12-23T18:47:01.654Z", "videos": list(rows),
            "pageInfo": {"pageName": "Some Channel", "slug": "SomeChannel", "subscribersText": "",
                         "url": "https://www.youtube.com/@SomeChannel/videos", **page}}


class File(unittest.TestCase):
    def test_the_videos_and_their_channel(self):
        got = youtube.parse_export(export(row("/watch?v=sDAbl6fW7g4", "sDAbl6fW7g4", "1.2K views"),
                                          row("/shorts/abc-DEF_123", "abc-DEF_123")))
        self.assertEqual(got["reels"], [
            {"media_id": "sDAbl6fW7g4", "page_url": "https://www.youtube.com/watch?v=sDAbl6fW7g4", "views": "1.2K views"},
            {"media_id": "abc-DEF_123", "page_url": "https://www.youtube.com/shorts/abc-DEF_123", "views": None}])
        self.assertEqual((got["source"]["platform"], got["source"]["slug"], got["source"]["name"]),
                         ("youtube", "SomeChannel", "Some Channel"))

    def test_what_follows_the_id_is_left_out(self):
        tail = "mPO4G_XJprU&pp=0gcJCfMIAYcqIYzv"
        for r in (row(f"/watch?v={tail}", tail), row("", tail)):
            got = youtube.parse_export(export(r))["reels"]
            self.assertEqual([(v["media_id"], v["page_url"]) for v in got],
                             [("mPO4G_XJprU", "https://www.youtube.com/watch?v=mPO4G_XJprU")])

    def test_a_video_listed_twice_and_rows_without_one(self):
        got = youtube.parse_export(export(row("/watch?v=sDAbl6fW7g4"), row("/watch?v=sDAbl6fW7g4&pp=x"), row("/playlist?list=PL1"), "junk"))
        self.assertEqual([v["media_id"] for v in got["reels"]], ["sDAbl6fW7g4"])

    def test_the_channel_from_a_video_when_the_page_has_none(self):
        self.assertEqual(youtube.parse_export(export(row("/watch?v=sDAbl6fW7g4"), slug="", pageName=""))["source"]["name"], "SomeChannel")

    def test_a_file_without_videos_says_so(self):
        for data in (export(), export(row("/playlist?list=PL1"))):
            with self.assertRaisesRegex(BadExport, "No videos"):
                youtube.parse_export(data)

    def test_each_site_takes_its_own_file(self):
        self.assertIs(platforms.for_export(export()), youtube)
        self.assertIs(platforms.for_export({"platform": "TikTok", "videos": []}), tiktok)
        self.assertIs(platforms.for_export({"videos": []}), tiktok)  # its older files don't name the site
        with self.assertRaisesRegex(BadExport, "YouTube or Pinterest"):
            platforms.for_export({"something": 1})


class Import(unittest.TestCase):
    def test_the_file_makes_a_list_ready_to_start(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(store, "DB_PATH", Path(folder.name) / "downloads.db")
        patch.start()
        self.addCleanup(patch.stop)
        store.init()
        api = TestClient(main.app)  # not entered: the background workers don't start
        data = export(row("/watch?v=sDAbl6fW7g4"), row("/watch?v=mPO4G_XJprU&pp=x"))
        r = api.post("/api/download/import", files={"file": ("yt.json", json.dumps(data), "application/json")})
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()
        self.assertEqual((got["platform"], got["source_name"], got["counts"]["total"], got["started_at"]),
                         ("youtube", "Some Channel", 2, None))


if __name__ == "__main__":
    unittest.main()
