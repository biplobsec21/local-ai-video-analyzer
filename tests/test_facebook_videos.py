"""Wide videos (16:9) on a Page (facebook.upload_video): sent in the pieces Facebook asks for, carrying on after a cut,
and never posted twice when its last answer gets lost. Facebook is faked, as in test_facebook.

    uv run python -m unittest tests.test_facebook_videos -v
"""

import json
import re
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

import httpx

from tests import test_facebook as base  # first: it sets the scratch folder and the file for secrets
from tests.test_facebook_posts import PostsFacebook
from app.platforms import facebook, routes, store, timesheet

PIECE = 100_000


def form_of(r: httpx.Request) -> dict:
    """The fields of a multipart or an ordinary form, as bytes for a file."""
    kind = r.headers["content-type"]
    if not kind.startswith("multipart/"):
        return {k: v[0] for k, v in base.parse_qs(r.content.decode()).items()}
    out = {}
    for part in r.content.split(b"--" + kind.split("boundary=")[1].encode())[1:-1]:
        head, _, body = part[2:-2].partition(b"\r\n\r\n")
        name = re.search(rb'name="([^"]+)"', head)[1].decode()
        out[name] = body if b"filename=" in head else body.decode()
    return out


class VideosFacebook(PostsFacebook):
    def __init__(self):
        super().__init__()
        self.wide = {}        # video id -> {session, size, data, form}
        self.phases = []
        self.trouble = {}     # phase -> [what goes wrong, one a call]: an exception, or (status, error)
        self.done_anyway = False  # the finish call works although its answer is the trouble

    def __call__(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path.split("/", 2)[-1]
        if path in self.wide and r.method == "GET":
            v = self.wide[path]
            f = v["form"]
            if f is None:
                return httpx.Response(200, json={"id": path, "published": True, "status": {"video_status": "uploading"}})
            later = {"scheduled_publish_time": f["scheduled_publish_time"]} if "scheduled_publish_time" in f else {}
            return httpx.Response(200, json={"id": path, "published": f.get("published") != "false", **later,
                                             "status": {"video_status": "ready"}})
        if path != "111/videos" or r.method != "POST":
            return super().__call__(r)
        assert r.url.host == "graph.facebook.com" and r.headers["authorization"] == "Bearer PAGE-1"
        form = form_of(r)
        phase = form["upload_phase"]
        self.phases.append(phase)
        bad = self.trouble[phase].pop(0) if self.trouble.get(phase) else None
        if bad and not (phase == "finish" and self.done_anyway):
            return self.say(bad)
        if phase == "start":
            vid = f"w{len(self.wide) + 1}"
            self.wide[vid] = {"session": f"S{vid}", "size": int(form["file_size"]), "data": b"", "form": None}
            return self.next(vid, video_id=vid, upload_session_id=f"S{vid}")
        vid = next((k for k, v in self.wide.items() if v["session"] == form["upload_session_id"]), None)
        if not vid:
            return httpx.Response(400, json={"error": {"message": "The session is invalid", "code": 6000}})
        v = self.wide[vid]
        if phase == "transfer":
            if int(form["start_offset"]) != len(v["data"]):
                at = {"start_offset": str(len(v["data"])), "end_offset": str(min(len(v["data"]) + PIECE, v["size"]))}
                return httpx.Response(400, json={"error": {"message": "Wrong offset", "code": 6001, "error_data": json.dumps(at)}})
            v["data"] += form["video_file_chunk"]
            return self.next(vid)
        assert len(v["data"]) == v["size"] and v["form"] is None, "finished once, with every piece there"
        v["form"] = form
        return self.say(bad) if bad else httpx.Response(200, json={"success": True})

    @staticmethod
    def say(bad):
        if isinstance(bad, Exception):
            raise bad
        return httpx.Response(bad[0], json={"error": bad[1]})

    def next(self, vid, **more):
        v = self.wide[vid]
        at = len(v["data"])
        return httpx.Response(200, json={"start_offset": str(at), "end_offset": str(min(at + PIECE, v["size"])), **more})


LOST = httpx.ReadTimeout("no answer")


class WideVideos(unittest.TestCase):
    add_app = base.Facebook.add_app
    sign_in = base.Facebook.sign_in
    connected = base.PageSync.connected
    video = base.Posting.video
    run_queue = base.Posting.run_queue

    def setUp(self):
        with mock.patch.object(base, "FakeFacebook", VideosFacebook):
            base.Facebook.setUp(self)
        wait = mock.patch.object(facebook, "PIECE_WAIT", 0)
        wait.start()
        self.addCleanup(wait.stop)
        self.page = self.connected()
        self.path = self.video(250_000)

    def queue(self, **body):
        shape = {"duration_sec": body.pop("length", 1800.0), "width": body.pop("width", 1920), "height": body.pop("height", 1080)}
        with mock.patch.object(routes.media, "probe", return_value=shape):
            return self.api.post(f"/api/platforms/facebook/accounts/{self.page['id']}/uploads",
                                 json={"file_path": self.path, "description": "Friday talk\n#jummah", **body})

    def sent(self, **body):
        r = self.queue(**body)
        self.assertEqual(r.status_code, 200, r.text)
        self.run_queue()
        return store.get_upload(r.json()["id"])

    def again(self, up):
        self.assertEqual(self.api.post(f"/api/platforms/uploads/{up['id']}/retry").status_code, 200)
        self.run_queue()
        return store.get_upload(up["id"])

    def data(self):
        with open(self.path, "rb") as f:
            return f.read()

    def test_a_long_wide_video_is_sent_in_pieces_and_posted(self):
        up = self.sent()
        self.assertEqual((up["status"], up["video_id"], up["post_as"], up["error"]), ("done", "w1", "video", None))
        self.assertEqual(self.fb.phases, ["start", "transfer", "transfer", "transfer", "finish"])
        self.assertEqual(self.fb.wide["w1"]["data"], self.data())
        self.assertEqual(self.fb.wide["w1"]["form"], {"upload_phase": "finish", "upload_session_id": "Sw1",
                                                      "title": "Friday talk", "description": "Friday talk\n#jummah"})
        self.assertEqual(self.fb.posted, {})  # not a reel
        listed = self.api.get(f"/api/platforms/uploads?account_id={self.page['id']}").json()["items"][0]
        self.assertEqual(listed["url"], "https://www.facebook.com/111/videos/w1")
        self.assertNotIn("session_url", listed)

    def test_a_vertical_one_is_still_a_reel(self):
        up = self.sent(width=1080, height=1920, length=30.0)
        self.assertEqual((up["video_id"], up["post_as"], self.fb.phases), ("r1", None, []))
        self.assertEqual(self.queue(width=1080, height=1920).status_code, 400)  # half an hour

    def test_scheduled_and_draft(self):
        at = datetime.fromtimestamp(time.time() + 7200, timezone.utc).isoformat()
        up = self.sent(when="scheduled", publish_at=at)
        form = self.fb.wide["w1"]["form"]
        self.assertEqual((form["published"], form["unpublished_content_type"]), ("false", "SCHEDULED"))
        self.assertEqual(int(form["scheduled_publish_time"]), int(up["publish_at"]))
        self.sent(when="draft")
        form = self.fb.wide["w2"]["form"]
        self.assertEqual((form["published"], form["unpublished_content_type"]), ("false", "DRAFT"))
        self.assertNotIn("scheduled_publish_time", form)
        items = [i for i in timesheet.sheet()["items"] if i["kind"] == "video" and i["upload_id"] == up["id"]]
        self.assertEqual([i["status"] for i in items], ["scheduled"])

    def test_a_short_drop_is_sent_again_by_itself(self):
        self.fb.trouble["transfer"] = [LOST, (500, {"message": "Try later", "code": 2})]
        self.assertEqual(self.sent()["status"], "done")
        self.assertEqual((len(self.fb.wide), self.fb.wide["w1"]["data"]), (1, self.data()))

    def test_a_long_drop_fails_and_carries_on(self):
        self.fb.trouble["transfer"] = [None, *[LOST] * (facebook.PIECE_TRIES + 1)]
        up = self.sent()
        self.assertEqual(up["status"], "failed")
        self.assertIn("carries on", up["error"])
        self.assertEqual(up["bytes_sent"], PIECE)
        self.assertEqual(self.again(up)["status"], "done")
        self.assertEqual((self.fb.phases.count("start"), self.fb.wide["w1"]["data"]), (1, self.data()))

    def test_facebook_has_more_than_this_mac_knows(self):
        self.fb.trouble["transfer"] = [LOST] * (facebook.PIECE_TRIES + 1)
        up = self.sent()
        self.fb.wide["w1"]["data"] = self.data()[:PIECE]  # it got the first piece; only its answer was lost
        self.assertEqual(self.again(up)["status"], "done")
        self.assertEqual(self.fb.wide["w1"]["data"], self.data())

    def test_a_forgotten_upload_starts_over_once(self):
        self.fb.trouble["transfer"] = [LOST] * (facebook.PIECE_TRIES + 1)
        up = self.sent()
        self.fb.wide["w1"]["session"] = "gone"
        up = self.again(up)
        self.assertEqual((up["status"], up["video_id"]), ("done", "w2"))

    def test_a_refused_piece_says_why(self):
        self.fb.trouble["transfer"] = [(400, {"message": "This format isn't supported", "code": 352})]
        up = self.sent()
        self.assertEqual((up["status"], self.fb.phases), ("failed", ["start", "transfer"]))
        self.assertIn("format isn't supported", up["error"])

    def test_a_lost_last_answer_when_it_was_posted(self):
        self.fb.trouble["finish"], self.fb.done_anyway = [LOST], True
        up = self.sent()
        self.assertEqual((up["status"], up["video_id"], self.fb.phases.count("finish")), ("done", "w1", 1))

    def test_a_lost_last_answer_when_it_wasnt(self):
        self.fb.trouble["finish"] = [LOST]
        up = self.sent()
        self.assertEqual(up["status"], "failed")
        self.assertIn("isn't posted twice", up["error"])
        up = self.again(up)
        self.assertEqual((up["status"], up["video_id"], len(self.fb.wide)), ("done", "w1", 1))  # nothing sent again

    def test_quitting_halfway_and_after_asking(self):
        up_id = self.queue().json()["id"]
        up, stop = store.claim_next_upload(), threading.Event()
        with self.assertRaises(facebook.Canceled):
            facebook.upload_video(up, store.get_account(self.page["id"]), lambda n: stop.set(), stop)
        store.init()  # the app starts again: what was uploading is queued
        self.run_queue()
        self.assertEqual((store.get_upload(up_id)["video_id"], self.fb.phases.count("start")), ("w1", 1))
        # it was posted, but the app quit before it knew
        with store.connect() as c:
            c.execute("UPDATE uploads SET status='uploading', video_id=NULL, session_url=? WHERE id=?",
                      (json.dumps({"video": "w1", "session": "Sw1", "start": 250_000, "end": 250_000, "size": 250_000, "asked": True}), up_id))
        store.init()
        self.run_queue()
        self.assertEqual((store.get_upload(up_id)["status"], self.fb.phases.count("finish")), ("done", 1))

    def test_a_refusal_to_post_starts_over_next_time(self):
        self.fb.trouble["finish"] = [(400, {"message": "Blocked for now", "code": 368})]
        up = self.sent()
        self.assertIn("Blocked for now", up["error"])
        self.assertEqual(self.again(up)["video_id"], "w2")

    def test_what_goes_with_a_wide_video(self):
        for extra, said in (({"facebook_story": True}, "Facebook Page only"), ({"ai_label": True}, "AI label")):
            r = self.queue(**extra)
            self.assertEqual(r.status_code, 400)
            self.assertIn(said, r.json()["detail"])
        self.sent()
        self.assertEqual(facebook.posted_today(self.page["id"]), 0)  # Meta's 30 a day are for reels
        self.assertEqual(self.api.get("/api/platforms/map").json()["other"][0]["video_id"], "w1")

    def test_the_panel_is_told_the_shape(self):
        with mock.patch.object(routes.media, "probe", return_value={"duration_sec": 9.0, "width": 1920, "height": 1080}):
            got = self.api.get("/api/platforms/reel-seo", params={"path": self.path}).json()["video"]
        self.assertEqual(got, {"width": 1920, "height": 1080, "duration": 9.0})
        self.assertIsNone(self.api.get("/api/platforms/reel-seo", params={"path": "/no/such.mp4"}).json()["video"])


if __name__ == "__main__":
    unittest.main()
