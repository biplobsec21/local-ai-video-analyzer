"""Posts on a Page that aren't videos (app/platforms/posts.py): words, photos and links, now or at a time, and that one
is never sent twice by itself. Facebook is faked, as in test_facebook.

    uv run python -m unittest tests.test_facebook_posts -v
"""

import json
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs

import httpx

from tests import test_facebook as base  # first: it sets the scratch folder and the file for secrets
from app.exported import scanner
from app.platforms import facebook, posts, routes, store, timesheet


class PostsFacebook(base.FakeFacebook):
    def __init__(self):
        super().__init__()
        self.photos = []      # the raw body of each photo call
        self.posts = {}       # post id -> the feed call's form
        self.feed_answer = None  # an exception to raise, or (status, error), after or instead of making the post
        self.deleted = []

    def __call__(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path.split("/", 2)[-1]
        if path not in ("111/photos", "111/feed") and not path.startswith("111_"):
            return super().__call__(r)
        assert r.headers["authorization"] == "Bearer PAGE-1" and r.url.params["appsecret_proof"]
        if path == "111/photos":
            assert r.headers["content-type"].startswith("multipart/form-data")
            self.photos.append(r.content)
            return httpx.Response(200, json={"id": f"ph{len(self.photos)}"})
        if path == "111/feed":
            if isinstance(self.feed_answer, tuple):
                return httpx.Response(self.feed_answer[0], json={"error": self.feed_answer[1]})
            if isinstance(self.feed_answer, httpx.ConnectError):
                raise self.feed_answer
            pid = f"111_{len(self.posts) + 1}"
            self.posts[pid] = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
            if self.feed_answer:
                raise self.feed_answer  # made, but the answer got lost
            return httpx.Response(200, json={"id": pid})
        form = self.posts.get(path)
        if r.method == "DELETE":
            self.deleted.append(path)
            return httpx.Response(200, json={"success": True})
        if not form:
            return httpx.Response(400, json={"error": {"message": "Unsupported get request.", "code": 100}})
        return httpx.Response(200, json={"id": path, "is_published": form.get("published") != "false"})


def picture(kind: str = "jpg", size: str = "320x200") -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / ("p.png" if kind == "png" else "p.jpg")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}", "-frames:v", "1",
                        str(out)], check=True, timeout=60)
        if kind == "heic":  # as an iPhone takes them
            posts._sips("-s", "format", "heic", str(out), "--out", str(out := Path(tmp) / "p.heic"))
        return out.read_bytes()


class Posts(unittest.TestCase):
    add_app = base.Facebook.add_app
    sign_in = base.Facebook.sign_in
    connected = base.PageSync.connected

    def setUp(self):
        with mock.patch.object(base, "FakeFacebook", PostsFacebook):
            base.Facebook.setUp(self)
        self.page = self.connected()

    def add(self, **body):
        return self.api.post(f"/api/platforms/facebook/accounts/{self.page['id']}/posts", json=body)

    def pick(self, *files):
        r = self.api.post("/api/platforms/facebook/posts/photos", files=[("files", f) for f in files])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    run_queue = base.Posting.run_queue

    @staticmethod
    def ahead(seconds):
        return datetime.fromtimestamp(time.time() + seconds, timezone.utc).isoformat()

    def test_words_are_posted_now(self):
        r = self.add(text="Jummah Mubarak\nRead Al-Kahf today #friday")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["title"], r.json()["status"]), ("Jummah Mubarak", "queued"))
        self.run_queue()
        self.assertEqual(self.fb.posts, {"111_1": {"message": "Jummah Mubarak\nRead Al-Kahf today #friday"}})
        item = self.api.get(f"/api/platforms/facebook/accounts/{self.page['id']}/posts").json()["items"][0]
        self.assertEqual((item["status"], item["url"]), ("done", "https://www.facebook.com/111_1"))
        self.assertNotIn("session_url", item)

    def test_a_link(self):
        self.assertEqual(self.add(text="Read this", link="https://example.com/a?b=1").status_code, 200)
        self.run_queue()
        self.assertEqual(self.fb.posts["111_1"], {"message": "Read this", "link": "https://example.com/a?b=1"})
        for bad in ("example.com", "javascript:alert(1)", "https://nothing", "https://a.com/x y"):
            self.assertEqual(self.add(link=bad).status_code, 400, bad)

    def test_photos_go_first_and_are_joined_in_order(self):
        jpg, png = picture(), picture("png")
        got = self.pick(("a.jpg", jpg), ("b.png", png), ("c.txt", b"not a picture"))
        self.assertEqual([(p["name"], p["width"], p["height"]) for p in got["photos"]], [("a.jpg", 320, 200), ("b.png", 320, 200)])
        self.assertEqual([s["name"] for s in got["skipped"]], ["c.txt"])
        ids = [p["id"] for p in got["photos"]]
        self.assertEqual(self.api.get(f"/api/platforms/facebook/posts/photos/{ids[0]}").content, jpg)
        self.assertEqual(self.add(photos=ids).json()["title"], "2 photos")
        self.run_queue()
        self.assertIn(jpg, self.fb.photos[0])
        self.assertIn(png, self.fb.photos[1])
        self.assertIn(b'name="published"\r\n\r\nfalse', self.fb.photos[0])
        self.assertNotIn(b"temporary", self.fb.photos[0])
        form = self.fb.posts["111_1"]
        self.assertEqual([json.loads(form[f"attached_media[{n}]"]) for n in (0, 1)], [{"media_fbid": "ph1"}, {"media_fbid": "ph2"}])
        self.assertNotIn("published", form)

    def test_other_pictures_become_jpegs(self):
        big = self.pick(("wide.heic", picture("heic", "3000x1000")))["photos"][0]
        self.assertEqual((big["id"][-4:], big["width"], big["height"]), (".jpg", 2048, 682))
        small = self.pick(("small.heic", picture("heic")))["photos"][0]
        self.assertEqual((small["width"], small["height"]), (320, 200))  # never made bigger

    def test_scheduled(self):
        ids = [p["id"] for p in self.pick(("a.jpg", picture()))["photos"]]
        at = self.ahead(7200)
        self.assertEqual(self.add(text="Later", photos=ids, when="scheduled", publish_at=at).status_code, 200)
        self.run_queue()
        self.assertIn(b'name="temporary"\r\n\r\ntrue', self.fb.photos[0])
        form = self.fb.posts["111_1"]
        self.assertEqual((form["published"], form["unpublished_content_type"]), ("false", "SCHEDULED"))
        self.assertEqual(int(form["scheduled_publish_time"]), int(datetime.fromisoformat(at).timestamp()))
        self.assertEqual(self.add(text="x", when="scheduled").status_code, 400)
        self.assertEqual(self.add(text="x", when="scheduled", publish_at=self.ahead(60)).status_code, 400)
        self.assertEqual(self.add(text="x", when="scheduled", publish_at=self.ahead(31 * 86400)).status_code, 400)

    def test_what_cant_be_posted(self):
        ids = [p["id"] for p in self.pick(("a.jpg", picture()))["photos"]]
        for body in ({}, {"text": "  "}, {"photos": ids, "link": "https://example.com"}, {"photos": ["../platforms.db"]},
                     {"photos": ["0" * 32 + ".jpg"]}):
            self.assertEqual(self.add(**body).status_code, 400, body)
        self.assertEqual(self.api.get("/api/platforms/facebook/posts/photos/..%2Fplatforms.db").status_code, 404)
        self.assertEqual(self.fb.posts, {})

    def test_a_lost_answer_isnt_sent_again_by_itself(self):
        self.fb.feed_answer = httpx.ReadTimeout("no answer")
        up_id = self.add(text="Once only").json()["id"]
        self.run_queue()
        up = store.get_upload(up_id)
        self.assertEqual((up["status"], up["error"]), ("failed", posts.UNSURE))
        self.assertEqual(len(self.fb.posts), 1)
        self.fb.feed_answer = None  # the person looked, and presses Try again
        self.api.post(f"/api/platforms/uploads/{up_id}/retry")
        self.run_queue()
        self.assertEqual((store.get_upload(up_id)["status"], len(self.fb.posts)), ("done", 2))

    def test_quitting_while_it_waits_for_the_answer(self):
        up_id = self.add(text="Once only").json()["id"]
        store.claim_next_upload()
        store.update_upload(up_id, session_url=json.dumps({"asked": True}))
        store.init()  # the app starts again: what was uploading is queued
        self.run_queue()
        self.assertEqual((store.get_upload(up_id)["error"], self.fb.posts), (posts.UNSURE, {}))

    def test_a_clear_no_is_said_as_it_is(self):
        self.fb.feed_answer = (400, {"message": "Links aren't allowed", "code": 368})
        a = self.add(text="No").json()["id"]
        self.run_queue()
        self.assertIn("Links aren't allowed", store.get_upload(a)["error"])
        self.fb.feed_answer = httpx.ConnectError("offline")
        b = self.add(text="Offline").json()["id"]
        self.run_queue()
        self.assertIn("Couldn't reach Facebook", store.get_upload(b)["error"])

    def test_photos_already_sent_arent_sent_again(self):
        ids = [p["id"] for p in self.pick(("a.jpg", picture()), ("b.jpg", picture()))["photos"]]
        up_id = self.add(photos=ids).json()["id"]
        store.update_upload(up_id, session_url=json.dumps({"photos": ["old1"], "at": time.time()}))
        self.run_queue()
        self.assertEqual(len(self.fb.photos), 1)
        self.assertEqual(json.loads(self.fb.posts["111_1"]["attached_media[0]"]), {"media_fbid": "old1"})
        up_id = self.add(photos=ids).json()["id"]  # Meta has forgotten these
        store.update_upload(up_id, session_url=json.dumps({"photos": ["old1"], "at": time.time() - 2 * 86400}))
        self.run_queue()
        self.assertEqual(len(self.fb.photos), 3)

    def test_a_time_that_passed_while_the_app_was_off(self):
        up_id = self.add(text="Late", when="scheduled", publish_at=self.ahead(7200)).json()["id"]
        with mock.patch.object(posts.time, "time", return_value=time.time() + 7100):
            self.run_queue()
        self.assertIn("Its time is over", store.get_upload(up_id)["error"])
        self.assertEqual(self.fb.posts, {})

    def test_canceling_a_scheduled_post(self):
        up_id = self.add(text="Later", when="scheduled", publish_at=self.ahead(7200)).json()["id"]
        url = f"/api/platforms/facebook/posts/{up_id}/scheduled"
        self.assertEqual(self.api.delete(url).status_code, 409)  # not on Facebook yet
        self.run_queue()
        self.fb.posts["111_1"].pop("published")  # posted earlier from Business Suite: never delete a public post
        self.assertEqual(self.api.delete(url).status_code, 409)
        self.assertEqual(self.fb.deleted, [])
        self.fb.posts["111_1"]["published"] = "false"
        self.assertEqual(self.api.delete(url).status_code, 200)
        self.assertEqual((self.fb.deleted, store.get_upload(up_id)["status"]), (["111_1"], "canceled"))
        now = self.add(text="Now").json()["id"]
        self.run_queue()
        self.assertEqual(self.api.delete(f"/api/platforms/facebook/posts/{now}/scheduled").status_code, 409)

    def test_posts_stay_out_of_what_is_about_videos(self):
        ids = [p["id"] for p in self.pick(("a.jpg", picture()))["photos"]]
        self.add(text="Now", photos=ids)
        later = self.add(text="Later", when="scheduled", publish_at=self.ahead(7200)).json()["id"]
        self.run_queue()
        self.assertEqual((store.all_uploads(), store.sent_videos(self.page["id"])), ([], {}))
        self.assertEqual(facebook.posted_today(self.page["id"]), 0)  # the reels' daily limit
        self.assertEqual(self.api.get(f"/api/platforms/facebook/accounts/{self.page['id']}/scheduled").json()["items"], [])
        self.assertEqual(self.api.get("/api/platforms/map").json()["other"], [])
        self.assertEqual(self.api.post(f"/api/platforms/uploads/{later}/thumbnail").status_code, 400)
        rows = [i for i in timesheet.sheet()["items"] if i["kind"] == "post"]
        self.assertEqual([(i["title"], i["status"]) for i in rows], [("Now", "published"), ("Later", "scheduled")])
        self.assertIn("scheduled_posts", rows[1]["studio_url"])

    def test_photos_never_posted_are_cleared(self):
        kept, unused = (p["id"] for p in self.pick(("a.jpg", picture()), ("b.jpg", picture()))["photos"])
        self.add(photos=[kept])
        with mock.patch.object(posts.time, "time", return_value=time.time() + 3 * 86400):
            posts._clean()
        self.assertTrue(posts.photo_path(kept))
        self.assertIsNone(posts.photo_path(unused))


if __name__ == "__main__":
    unittest.main()
