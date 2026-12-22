"""Reading a public Facebook reel's page: the video's address, or why there is none. Nothing is fetched."""

import io
import unittest
from unittest import mock

from app.downloader import facebook
from app.downloader.common import FetchError

GATE = '{"rootView":{"allResources":[{"__dr":"CometAgeInappropriateLoggedOutErrorRoot.react"}]}}'
VIDEO = r'{"browser_native_hd_url":"https:\/\/video.example\/hd.mp4","playable_duration_in_ms":17677}'


class Page(io.BytesIO):
    def geturl(self) -> str:
        return "https://www.facebook.com/reel/1/"


class ReelPage(unittest.TestCase):
    def read(self, html: str) -> dict:
        with mock.patch.object(facebook.urllib.request, "urlopen", return_value=Page(html.encode())):
            return facebook.video_info("1")

    def test_a_public_reel_gives_its_video(self):
        info = self.read(VIDEO)
        self.assertEqual((info["url"], info["quality"], info["duration_ms"]), ("https://video.example/hd.mp4", "HD", 17677))

    def test_an_18_plus_reel_says_so(self):
        with self.assertRaisesRegex(FetchError, r"marks this reel 18\+"):
            self.read(GATE)

    def test_a_missing_reel_keeps_the_general_reason(self):
        with self.assertRaisesRegex(FetchError, "private, removed or not public"):
            self.read("<html></html>")

    def test_a_video_on_the_page_wins_over_the_18_plus_mark(self):
        self.assertEqual(self.read(VIDEO + GATE)["quality"], "HD")


if __name__ == "__main__":
    unittest.main()
