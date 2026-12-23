"""A reel's own cover: to Instagram as a web address, and on Facebook looked at again after it was taken. Meta is faked.

    uv run python -m unittest tests.test_covers_sent -v
"""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="covers-tests-"))  # never the real library
os.environ["PLATFORMS_SECRET_STORE"] = "file"  # never the Keychain
os.environ["PLATFORMS_OPEN_BROWSER"] = "0"

import httpx

from app.platforms import details, facebook, routes, store
from tests import test_facebook, test_instagram

COVER_AT = "https://scontent.example/cover.jpg"
LOOKS = sys.modules["app.platforms.worker"].COVER_LOOKS  # (the package's "worker" is the queue itself)


def picture(folder: Path, name: str, source: str) -> Path:
    dest = folder / name
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, "-frames:v", "1", str(dest)], check=True)
    return dest


class Meta(test_instagram.FakeMeta):
    """FakeMeta, with the Page's unpublished photos and the cover each reel shows."""

    def __init__(self):
        super().__init__()
        self.photos: list[bytes] = []
        self.photo_error = None
        self.refuse_cover = None   # Meta's error for a container with a cover
        self.bad_cover = False     # a container with a cover ends in ERROR
        self.shown = {}            # reel id -> the picture it shows

    def __call__(self, r):
        path = r.url.path.split("/", 2)[-1]
        if r.url.host == "scontent.example":
            assert "authorization" not in r.headers, "no token to the picture's address"
            return httpx.Response(200, content=self.shown[r.url.path.strip("/")])
        if path == "111/photos":
            body = r.read()
            assert r.method == "POST" and r.headers["authorization"] == "Bearer PAGE-1"
            assert b'name="published"\r\n\r\nfalse' in body and b'name="temporary"\r\n\r\ntrue' in body, "never on the Page"
            if self.photo_error:
                return httpx.Response(self.photo_error[0], json={"error": self.photo_error[1]})
            self.photos.append(body)
            return httpx.Response(200, json={"id": "photo1"})
        if path.endswith("/thumbnails"):  # a picture, not a form
            return test_facebook.FakeFacebook.__call__(self, r)
        if path == "photo1":
            return httpx.Response(200, json={"id": "photo1", "images": [{"width": 320, "source": "https://small"},
                                                                        {"width": 1080, "source": COVER_AT}]})
        if path == f"{test_instagram.IG}/media" and r.method == "POST":
            form = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
            if "cover_url" in form and self.refuse_cover:
                return httpx.Response(400, json={"error": self.refuse_cover})
            answer = super().__call__(r)
            if "cover_url" in form and self.bad_cover:
                self.containers[answer.json()["id"]]["error"] = True
            return answer
        if path in self.shown and r.url.params.get("fields", "").startswith("thumbnails"):
            return httpx.Response(200, json={"id": path, "thumbnails": {"data": [
                {"id": "1", "is_preferred": False, "uri": "https://scontent.example/other"},
                {"id": "2", "is_preferred": True, "uri": f"https://scontent.example/{path}"}]}})
        return super().__call__(r)


class Base(test_instagram.Instagram):
    """Only its helpers: its own tests run in test_instagram."""

    def setUp(self):
        super().setUp()
        self.fb = Meta()
        p = mock.patch.object(facebook, "transport", httpx.MockTransport(self.fb))
        p.start()
        self.addCleanup(p.stop)
        self.folder = Path(tempfile.mkdtemp())


for _name in [n for n in dir(test_instagram.Instagram) if n.startswith("test_")]:
    setattr(Base, _name, None)


class InstagramCover(Base):
    def post(self, **body):
        self.connect()
        path = Path(body.pop("path", None) or self.video())
        cover = path.with_name(path.stem + "-thumbnail.jpg")
        cover.write_bytes(b"\xff\xd8\xffTHE COVER")
        self.addCleanup(cover.unlink)
        with mock.patch.object(details, "_size", return_value=(1080, 1920)):  # this cover isn't a real picture
            r = self.queue(self.page()["id"], file_path=str(path), description="Hi", when="now", instagram=True, cover=True, **body)
        self.assertEqual(r.status_code, 200, r.text)
        self.run_queue()
        return store.get_upload(r.json()["instagram_upload"]["id"])

    def test_goes_with_the_reel(self):
        up = self.post()
        self.assertEqual((up["status"], up["thumbnail_status"], up["thumbnail_error"]), ("done", "set", None))
        self.assertIn(b"THE COVER", self.fb.photos[0])
        self.assertEqual(self.fb.containers["c1"]["cover_url"], COVER_AT)
        self.assertIsNone(up["thumbnail_next"])  # nothing to look at again

    def test_a_refused_cover_never_stops_the_reel(self):
        for trouble in ("photo", "container", "processing"):
            with self.subTest(trouble):
                self.setUp()
                if trouble == "photo":
                    self.fb.photo_error = (400, {"message": "Invalid image", "code": 324})
                elif trouble == "container":
                    self.fb.refuse_cover = {"message": "The cover can't be read", "code": 9004}
                else:
                    self.fb.bad_cover = True
                up = self.post()
                self.assertEqual((up["status"], up["thumbnail_status"]), ("done", "failed"))
                self.assertIn("Instagram didn't take the cover", up["thumbnail_error"])
                self.assertEqual(len(self.fb.published), 1)
                self.assertNotIn("cover_url", self.fb.containers[self.fb.published[0]])

    def test_the_reels_own_instagram_cover(self):
        for name in ("thumbnail", "thumbnail-facebook", "thumbnail-instagram"):
            (self.folder / f"{name}.jpg").write_bytes(b"\xff\xd8\xff" + name.encode())
        self.connect()
        ig = next(a for a in store.accounts("instagram"))
        with mock.patch.object(routes.reel_store, "thumbnail_get", return_value={"file_path": str(self.folder / "thumbnail.jpg")}), \
                mock.patch.object(routes.reel_store, "project_dir", return_value=self.folder):
            up = store.add_upload(ig["id"], {"file_path": "/x.mp4", "file_name": "x.mp4", "file_size": 1, "title": "x", "privacy": "public"})
            self.assertTrue(routes._queue_thumbnail(up, 7))
        self.assertTrue(Path(store.get_upload(up)["thumbnail_path"]).read_bytes().endswith(b"thumbnail-instagram"))


class FacebookCover(Base):
    def setUp(self):
        super().setUp()
        self.connect()
        self.ours = picture(self.folder, "ours.jpg", "testsrc2=s=1280x720")
        self.frame = picture(self.folder, "frame.jpg", "color=navy:s=640x360")
        self.up = store.add_upload(self.page()["id"], {"file_path": "/x.mp4", "file_name": "x.mp4", "file_size": 1, "title": "x",
                                                       "privacy": "public"})
        store.update_upload(self.up, status="done", video_id="r1", finished_at=time.time(), thumbnail_path=str(self.ours),
                            thumbnail_status="waiting", thumbnail_next=0)
        self.fb.states["r1"] = "ready"
        self.look()

    def look(self):
        """The queue's next look, as if its time had come."""
        if store.get_upload(self.up)["thumbnail_next"] is not None:
            store.update_upload(self.up, thumbnail_next=0)
        if up := store.claim_due_thumbnail():
            routes.worker._thumbnail(up)
        return store.get_upload(self.up)

    def test_a_cover_that_stays_is_looked_at_a_few_times(self):
        self.assertEqual(store.get_upload(self.up)["thumbnail_status"], "set")
        self.fb.covers.clear()
        self.fb.shown["r1"] = self.ours.read_bytes()
        for _ in LOOKS:
            self.assertIsNotNone(store.get_upload(self.up)["thumbnail_next"])
            self.assertEqual(self.look()["thumbnail_status"], "set")
        self.assertIsNone(store.get_upload(self.up)["thumbnail_next"])
        self.assertIsNone(store.claim_due_thumbnail())
        self.assertEqual(self.fb.covers, {})

    def test_a_replaced_cover_is_set_again(self):
        self.fb.covers.clear()
        self.fb.shown["r1"] = self.frame.read_bytes()
        self.assertEqual(self.look()["thumbnail_status"], "set")
        self.assertIn("r1", self.fb.covers)
        for _ in LOOKS[1:]:
            row = self.look()
        self.assertEqual((row["thumbnail_status"], row["thumbnail_next"]), ("failed", None))  # Facebook never kept it
        self.assertIn("keeps showing a frame", row["thumbnail_error"])

    def test_a_scheduled_reel_is_looked_at_after_it_goes_up_too(self):
        at = time.time() + 7200
        with store.connect() as c:
            c.execute("UPDATE uploads SET publish_at=? WHERE id=?", (at, self.up))
        self.fb.shown["r1"] = self.ours.read_bytes()
        for _ in LOOKS:
            row = self.look()
        self.assertEqual((row["thumbnail_looks"], row["thumbnail_next"]), (0, at + LOOKS[0]))

    def test_when_facebook_cant_say_nothing_is_sent(self):
        self.fb.covers.clear()
        self.fb.shown["r1"] = b"not a picture"
        self.assertEqual(self.look()["thumbnail_status"], "set")
        self.assertEqual(self.fb.covers, {})


if __name__ == "__main__":
    unittest.main()
