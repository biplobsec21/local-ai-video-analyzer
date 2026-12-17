"""Pinterest pins: the extension's data used instead of the page, and what the app says when a page holds nothing."""

import unittest
from unittest import mock

from app.downloader import pinterest
from app.downloader.common import FetchError

GATE = ('<html><script>window.__PWS_REDIRECT_PENDING__="auth_gate";'
        'window.location.replace("/login/?next=%2Fpin%2F123456%2F\\u0026auth_gate=1")</script></html>')


class NothingFound(unittest.TestCase):
    def error(self, html: str) -> str:
        with mock.patch.object(pinterest, "_page", return_value=html), self.assertRaises(FetchError) as e:
            pinterest.info("123456")
        return str(e.exception)

    def test_login_page_is_named(self):
        self.assertIn("after logging in", self.error(GATE))

    def test_empty_pin(self):
        self.assertIn("No video or image", self.error("<html></html>"))

    def test_a_pin_with_a_video_still_works_on_a_page_with_a_gate(self):
        html = GATE + '"https://v1.pinimg.com/videos/mc/720p/a/b.mp4"'
        self.assertEqual(pinterest.find_media(html)["kind"], "video")


V = "https://v1.pinimg.com/videos/"
I = "https://i.pinimg.com/"


def export(**pin) -> dict:
    data = [{"url": "https://www.pinterest.com/pin/123456/", "grabbedAt": "2026-12-16T08:26:02Z", "pin": pin}]
    return pinterest.parse_export(data, "quran.json")["reels"][0]


class FromTheExtension(unittest.TestCase):
    def test_video_is_found_without_opening_the_page(self):
        given = export(kind="video", title="Sunset", images={"736x": {"url": I + "736x/a.jpg"}}, pinner={"username": "ana"},
                       videos=[{"url": V + "iht/hevcMp4V2/a_t3.mp4"}, {"url": V + "iht/hls/a.m3u8", "duration": 5000},
                               {"url": V + "mc/720p/a.mp4", "width": 720, "height": 1280}])["given"]
        with mock.patch.object(pinterest, "_page", side_effect=AssertionError("page opened")):
            got = pinterest.info("123456", given=given)
        self.assertEqual(pinterest.given_media(given)["url"], V + "mc/720p/a.mp4")
        d = got["details"]
        self.assertEqual((got["kind"], d["title"], d["author"]["username"], d["thumbnail_url"]),
                         ("video", "Sunset", "ana", I + "736x/a.jpg"))

    def test_hevc_is_the_last_choice(self):
        m = pinterest.given_media({"kind": "video", "videos": [{"url": V + "a/hevcMp4V2/a.mp4"}, {"url": V + "b/expMp4/a.mp4"}]})
        self.assertEqual(m["url"], V + "b/expMp4/a.mp4")

    def test_image_uses_the_original(self):
        given = export(kind="image", images={"736x": {"url": I + "736x/a.jpg", "width": 736},
                                             "orig": {"url": I + "originals/a.png"}})["given"]
        self.assertEqual(pinterest.given_media(given)["url"], I + "originals/a.png")

    def test_addresses_elsewhere_are_ignored(self):
        self.assertIsNone(export(kind="video", videos=[{"url": "https://evil.example/videos/a.mp4"}])["given"])
        self.assertIsNone(export(kind="image", images={"orig": {"url": "file:///etc/passwd"}})["given"])

    def test_a_file_with_links_only_still_imports(self):
        reels = pinterest.parse_export([{"url": "https://www.pinterest.com/pin/123456/"}], "a.json")["reels"]
        self.assertEqual([(r["media_id"], r["given"]) for r in reels], [("123456", None)])


if __name__ == "__main__":
    unittest.main()
