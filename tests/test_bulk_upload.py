"""Several videos to several channels at once (Exported Items' "Upload to channels"). No network: nothing is sent, the
uploads only join the queue.

    uv run python -m unittest tests.test_bulk_upload -v
"""

import os
import tempfile
import time
import unittest
from datetime import datetime
from unittest import mock

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="bulk-tests-")  # never the real library

from fastapi.testclient import TestClient

from app import main
from app.platforms import bulk, routes, store
from app.reelgen import store as reel_store

URL = "/api/platforms/bulk"


def channel(n: str) -> dict:
    return {"account_id": n, "title": f"Channel {n}", "handle": f"@{n}", "thumbnail": None, "secret_key": f"none-{n}"}


class BulkUpload(unittest.TestCase):
    def setUp(self):
        store.init()
        reel_store.init()
        with store.connect() as c:
            for t in ("uploads", "videos", "video_files", "accounts"):
                c.execute(f"DELETE FROM {t}")
        self.one, self.two = (store.save_account("youtube", channel(n)) for n in ("one", "two"))
        self.page = store.save_account("facebook", channel("page"))
        self.ig = store.save_account("instagram", channel("ig"))
        store.set_link(self.ig, self.page)
        store.set_sign_in(self.ig, None, can_edit=True)
        self.seconds = 30.0
        p = mock.patch.object(routes.media, "probe", side_effect=lambda _p: {"duration_sec": self.seconds, "width": 1080, "height": 1920})
        p.start()
        self.addCleanup(p.stop)
        self.api = TestClient(main.app)  # not entered: the background workers don't start

    def video(self):
        f = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False, dir=os.environ["ANALYZER_DATA_DIR"])
        f.write(os.urandom(200_000))
        f.close()
        self.addCleanup(lambda: os.path.exists(f.name) and os.unlink(f.name))
        return f.name

    def item(self, path, *to, **more):
        return {"file_path": path, "title": "A short", "description": "About it #one", "tags": ["one"],
                "to": [t if isinstance(t, dict) else {"account_id": t} for t in to], **more}

    def send(self, *videos, code=200, **body):
        r = self.api.post(f"{URL}/uploads", json={"videos": videos, "made_for_kids": False, **body})
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def at(self, seconds):
        return datetime.fromtimestamp(time.time() + seconds).astimezone().isoformat()

    def test_every_video_goes_to_every_channel_chosen_for_it(self):
        a, b = self.video(), self.video()
        r = self.send(self.item(a, self.one, self.two), self.item(b, self.two), when="private", category_id="27")
        self.assertEqual((r["added"], r["already"], r["failed"]), (3, 0, 0))
        ups = [store.get_upload(i) for x in r["results"] for i in x["upload_ids"]]
        self.assertEqual({(u["file_path"], u["account_id"]) for u in ups}, {(a, self.one), (a, self.two), (b, self.two)})
        for u in ups:
            self.assertEqual((u["status"], u["privacy"], u["category_id"], u["tags"], u["publish_at"]),
                             ("queued", "private", "27", ["one"], None))

    def test_now_is_public(self):
        r = self.send(self.item(self.video(), self.one, self.page), when="now")
        self.assertEqual([store.get_upload(x["upload_ids"][0])["privacy"] for x in r["results"]], ["public", "public"])

    def test_scheduled_ones_queue_in_the_order_they_go_up(self):
        a, b = self.video(), self.video()
        r = self.send(self.item(a, {"account_id": self.one, "publish_at": self.at(9 * 3600)}, {"account_id": self.two, "publish_at": self.at(3600)}),
                      self.item(b, {"account_id": self.one, "publish_at": self.at(5 * 3600)}), when="scheduled")
        self.assertEqual(r["added"], 3)
        ups = sorted(store.uploads(), key=lambda u: u["id"])
        self.assertEqual([(u["file_path"], u["account_id"]) for u in ups], [(a, self.two), (b, self.one), (a, self.one)])
        self.assertAlmostEqual(ups[0]["publish_at"], time.time() + 3600, delta=5)

    def test_what_a_channel_has_is_left_out(self):
        a = self.video()
        self.send(self.item(a, self.one))
        r = self.send(self.item(a, self.one, self.two))
        self.assertEqual({x["account_id"]: x["state"] for x in r["results"]}, {self.one: "already", self.two: "added"})
        self.assertEqual(len(store.uploads(self.one)), 1)
        # one that was canceled isn't there
        store.cancel_queued(store.uploads(self.one)[0]["id"])
        self.assertEqual(self.send(self.item(a, self.one))["added"], 1)

    def test_a_copy_of_the_file_is_the_same_video(self):
        a, b = self.video(), self.video()
        with open(a, "rb") as src, open(b, "wb") as dst:
            dst.write(src.read())
        r = self.send(self.item(a, self.one), self.item(b, self.one))
        self.assertEqual([x["state"] for x in r["results"]], ["added", "already"])

    def test_one_that_cannot_go_does_not_stop_the_others(self):
        gone = self.video()
        os.unlink(gone)
        store.set_account_status(self.two, "expired", "Sign in again.")
        r = self.send(self.item(gone, self.one), self.item(self.video(), self.one, self.two, 999),
                      self.item(self.video(), self.one, title="x" * 101))
        self.assertEqual([x["state"] for x in r["results"]], ["failed", "added", "failed", "failed", "failed"])
        errors = [x["error"] for x in r["results"] if x["error"]]
        self.assertIn("still there", errors[0])
        self.assertEqual(errors[1], "Sign in again.")
        self.assertIn("isn't connected", errors[2])
        self.assertIn("101 characters", errors[3])

    def test_a_scheduled_one_needs_a_good_time(self):
        r = self.send(self.item(self.video(), self.one, {"account_id": self.two, "publish_at": self.at(60)}), when="scheduled")
        self.assertEqual(r["failed"], 2)
        self.assertEqual(store.uploads(), [])

    def test_youtube_needs_the_kids_answer(self):
        self.send(self.item(self.video(), self.one), made_for_kids=None, code=400)
        self.assertEqual(self.send(self.item(self.video(), self.page), made_for_kids=None)["added"], 1)

    def test_a_page_keeps_a_draft_and_instagram_goes_along(self):
        a = self.video()
        r = self.send(self.item(a, {"account_id": self.page, "instagram": True}), when="private")
        self.assertEqual(store.get_upload(r["results"][0]["upload_ids"][0])["privacy"], "draft")
        self.assertEqual(store.uploads(self.ig), [])  # Instagram has no drafts
        b = self.video()
        r = self.send(self.item(b, {"account_id": self.page, "instagram": True}, description=""), when="now")
        self.assertEqual(len(r["results"][0]["upload_ids"]), 2)
        self.assertEqual(store.uploads(self.ig)[0]["description"], "A short")  # no text: its title

    def test_facebook_gets_the_cover_too(self):
        path = self.video()
        cover = path.removesuffix(".mp4") + "-thumbnail.jpg"
        with open(cover, "wb") as f:
            f.write(b"\xff\xd8\xffcover")
        self.addCleanup(os.unlink, cover)
        self.send(self.item(path, self.one, {"account_id": self.page, "instagram": True}), when="now")
        self.assertEqual({u["account_id"]: bool(u["thumbnail_path"]) for u in store.all_uploads()},
                         {self.one: True, self.page: True, self.ig: True})

    def test_facebook_and_instagram_get_their_own_caption(self):
        both = {"account_id": self.page, "instagram": True}
        self.send(self.item(self.video(), self.one, both, caption="Stop here."), when="now")
        self.send(self.item(self.video(), both), when="now")
        said = sorted((u["account_id"], u["description"]) for u in store.all_uploads())
        self.assertEqual(said, sorted([(self.one, "About it #one"), (self.page, "Stop here."), (self.ig, "Stop here."),
                                       (self.page, "About it #one"), (self.ig, "About it #one")]))

    def test_a_reel_too_long_for_facebook_still_goes_to_youtube(self):
        self.seconds = 200.0
        r = self.send(self.item(self.video(), self.one, self.page))
        self.assertEqual([x["state"] for x in r["results"]], ["added", "failed"])
        self.assertIn("90 seconds", r["results"][1]["error"])

    def times(self, pk, **q):
        r = self.api.get(f"{URL}/times", params={"account": pk, "tz": "Asia/Dhaka", **q})
        self.assertEqual(r.status_code, 200, r.text)
        return [datetime.fromisoformat(t) for t in r.json()["times"]]

    def test_free_times_run_over_as_many_days_as_needed(self):
        got = self.times(self.one, count=40, per_day=2)
        self.assertEqual(len(got), 40)
        self.assertEqual(got, sorted(set(got)))
        self.assertGreaterEqual(got[0].timestamp(), time.time() + bulk.LEAD - 5)
        days = [t.date() for t in got]
        self.assertLessEqual(max(days.count(d) for d in days), 2)

    def test_free_times_keep_clear_of_what_is_scheduled(self):
        first = self.times(self.one, count=6, per_day=3)
        for t in first[:3]:
            self.send(self.item(self.video(), {"account_id": self.one, "publish_at": t.isoformat()}), when="scheduled")
        for q in ({}, {"same": True}, {"mine": "08:00,20:30"}):
            for t in self.times(self.one, count=6, per_day=3, **q):
                self.assertTrue(all(abs((t - x).total_seconds()) > bulk.APART for x in first[:3]))
        self.assertEqual({(t.hour, t.minute) for t in self.times(self.two, count=6, mine="08:00,20:30")}, {(8, 0), (20, 30)})

    def test_facebook_times_end_after_29_days(self):
        got = self.times(self.page, count=200, per_day=1)
        self.assertTrue(25 <= len(got) <= 30, len(got))
        self.assertLess(got[-1].timestamp(), time.time() + 29 * 86400)
        self.assertEqual(self.api.get(f"{URL}/times", params={"account": self.ig}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
