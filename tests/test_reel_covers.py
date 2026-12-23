"""Facebook and Instagram covers saved with a reel's thumbnail (covers.py and the thumbnail routes): the sizes, the
covers the editor draws kept as they are, the ones made from a thumbnail without editable words, and removing them.
A temporary data folder, never the real one.

    uv run python -m unittest tests.test_reel_covers -v
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="reels-tests-")  # never the real library

from fastapi.testclient import TestClient

from app import main
from app.reelgen import covers, effects, routes, store

API = "/api/reel-generator"


def jpeg(path: Path, w: int, h: int, color: str = "0x2f7d5b") -> bytes:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:s={w}x{h}", "-frames:v", "1",
                    str(path)], check=True)
    return path.read_bytes()


class Build(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="covers-"))
        self.addCleanup(shutil.rmtree, self.work, True)

    def test_a_shorts_thumbnail_gives_two_tall_covers(self):
        thumb = self.work / "t.jpg"
        jpeg(thumb, 1080, 1920)
        for name in covers.PLATFORMS:
            dest = self.work / covers.file_name(name)
            self.assertEqual(covers.build(thumb, dest, name, 1080, 1920), (1080, 1920))
            self.assertEqual(routes.jpeg_size(dest.read_bytes()), (1080, 1920))

    def test_a_wide_thumbnail_is_facebooks_cover_and_instagram_gets_4_5(self):
        thumb = self.work / "t.jpg"
        data = jpeg(thumb, 1280, 720)
        fb, ig = self.work / "fb.jpg", self.work / "ig.jpg"
        self.assertEqual(covers.build(thumb, fb, "facebook", 1280, 720), (1280, 720))
        self.assertEqual(fb.read_bytes(), data)
        self.assertEqual(covers.build(thumb, ig, "instagram", 1280, 720), (1080, 1350))
        self.assertEqual(routes.jpeg_size(ig.read_bytes()), (1080, 1350))

    def test_the_safe_band_is_inside_every_crop(self):
        h = 1920
        for keep in (1350, 1440):  # the 4:5 feeds, Instagram's 3:4 grid: the middle of the cover
            self.assertGreaterEqual(covers.SAFE[0] * h, (h - keep) / 2)
        self.assertLessEqual(covers.SAFE[1], 0.8)  # above the players' caption and buttons
        self.assertIn("const SAFE = [0.15, 0.8];", (Path(main.__file__).parent / "static/shared/thumb-editor.js").read_text())


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()
        cls.api = TestClient(main.app)  # not entered: the app's background workers don't start

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="covers-"))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.pid = store.create_project("Covers test", "own.mp4", 8, effects.clean_settings(None))
        store.project_dir(self.pid).mkdir(parents=True, exist_ok=True)

    def save(self, files):
        r = self.api.post(f"{API}/projects/{self.pid}/thumbnail", files=files, data={"spec": "{}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["thumbnail"]

    def test_without_drawn_covers_the_app_makes_them(self):
        thumb = self.save({"image": ("thumbnail.jpg", jpeg(self.work / "t.jpg", 1080, 1920), "image/jpeg")})
        self.assertEqual([c["platform"] for c in thumb["covers"]], ["facebook", "instagram"])
        for c in thumb["covers"]:
            self.assertEqual((c["width"], c["height"]), (1080, 1920))
            r = self.api.get(c["download_url"])
            self.assertEqual(r.status_code, 200)
            self.assertIn(quote(f"Covers test - {c['name']} cover.jpg"), r.headers["content-disposition"])

    def test_covers_drawn_by_the_editor_are_kept(self):
        fb = jpeg(self.work / "fb.jpg", 1080, 1920, "0xff0000")
        thumb = self.save({"image": ("thumbnail.jpg", jpeg(self.work / "t.jpg", 1080, 1920), "image/jpeg"),
                           "image_facebook": ("thumbnail-facebook.jpg", fb, "image/jpeg")})
        self.assertEqual((store.project_dir(self.pid) / "thumbnail-facebook.jpg").read_bytes(), fb)
        self.assertEqual(len(thumb["covers"]), 2)  # Instagram's made from the thumbnail

    def test_a_thumbnail_saved_before_covers_gets_them_when_looked_at(self):
        self.save({"image": ("thumbnail.jpg", jpeg(self.work / "t.jpg", 1080, 1920), "image/jpeg")})
        folder = store.project_dir(self.pid)
        for n in covers.PLATFORMS:
            (folder / covers.file_name(n)).unlink()
        seo = self.api.get(f"{API}/projects/{self.pid}/seo").json()
        self.assertEqual([c["platform"] for c in seo["thumbnail"]["covers"]], list(covers.PLATFORMS))
        self.assertTrue(all((folder / covers.file_name(n)).is_file() for n in covers.PLATFORMS))

    def test_removing_the_thumbnail_removes_the_covers(self):
        self.save({"image": ("thumbnail.jpg", jpeg(self.work / "t.jpg", 1080, 1920), "image/jpeg")})
        self.assertEqual(self.api.delete(f"{API}/projects/{self.pid}/thumbnail").status_code, 200)
        folder = store.project_dir(self.pid)
        self.assertFalse(any((folder / covers.file_name(n)).exists() for n in covers.PLATFORMS))
        self.assertEqual(self.api.get(f"{API}/projects/{self.pid}/cover/facebook.jpg").status_code, 404)
        self.assertEqual(self.api.get(f"{API}/projects/{self.pid}/cover/tiktok.jpg").status_code, 404)


if __name__ == "__main__":
    unittest.main()
