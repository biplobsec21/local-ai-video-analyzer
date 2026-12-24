"""Instagram through the Facebook Page it is linked to: found at sign-in, posting allowed only with Instagram's two
permissions, and a reel posted to it alongside the Page (container, file, processing, publish), now or, since
Instagram's API can't schedule, by this app at its time. Meta is faked (httpx.MockTransport): nothing reaches it.

    uv run python -m unittest tests.test_instagram -v
"""

import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="instagram-tests-"))  # never the real library
os.environ["PLATFORMS_SECRET_STORE"] = "file"  # never the Keychain
os.environ["PLATFORMS_OPEN_BROWSER"] = "0"

import httpx
from fastapi.testclient import TestClient

from app import main, media
from app.platforms import facebook, instagram, keychain, routes, store, timesheet
from tests.test_facebook import APP_ID, SECRET, FakeFacebook

IG = "17841400000000001"


class FakeMeta(FakeFacebook):
    """FakeFacebook, with the Instagram account linked to Page 111 and Instagram's posting calls."""

    def __init__(self):
        super().__init__()
        self.granted = list(facebook.SCOPES) + list(facebook.INSTAGRAM_SCOPES) + [facebook.INSTAGRAM_INSIGHTS]
        self.ig = {"111": {"id": IG, "username": "muslimcompass", "name": "The Muslim Compass",
                           "profile_picture_url": "https://x/ig.jpg", "followers_count": 1200, "media_count": 40}}
        self.containers: dict[str, dict] = {}
        self.published: list[str] = []
        self.looks = 1      # IN_PROGRESS this many times before FINISHED
        self.fail = False   # processing ends in ERROR
        self.refuse = None  # what rupload answers instead of taking the file
        self.late = 0       # rupload answers "Request processing failed" this many times, though it got the file
        self.stuck = 0      # the first containers that never finish
        self.stories: dict[str, str] = {}  # Page story video id -> its post id, once finished
        self.posts: list[dict] = []  # what Instagram lists as the account's posts (newest first)
        self.views: dict[str, int] = {}  # each post's views, given only with instagram_manage_insights

    def __call__(self, r: httpx.Request) -> httpx.Response:
        if r.url.host == "rupload.facebook.com" and r.url.path.startswith(f"/ig-api-upload/{facebook.VERSION}/"):
            cid = r.url.path.rsplit("/", 1)[-1]
            assert r.headers["authorization"] == "OAuth PAGE-1", "the Page token, in the header"
            assert r.headers["offset"] == "0"
            if self.refuse is not None:
                r.read()
                return httpx.Response(400, json=self.refuse)
            self.containers[cid]["bytes"] = r.read()
            assert len(self.containers[cid]["bytes"]) == int(r.headers["file_size"])
            if self.late:
                self.late -= 1
                return httpx.Response(400, json={"debug_info": {"retriable": False, "type": "ProcessingFailedError", "message": "Request processing failed"}})
            return httpx.Response(200, json={"success": True, "message": "Upload successful."})
        if r.url.host == "rupload.facebook.com":  # a Page reel's file
            return super().__call__(r)
        path = r.url.path.split("/", 2)[-1]
        token = (r.headers.get("authorization") or "").removeprefix("Bearer ")
        fields = r.url.params.get("fields", "")
        if path == "debug_token":  # what a Page's sign-in has (asked with the app's own token)
            assert r.url.params["access_token"].startswith(APP_ID + "|") and r.url.params["input_token"] == "PAGE-1"
            return httpx.Response(200, json={"data": {"is_valid": True, "type": "PAGE", "scopes": list(self.granted)}})
        if path == "111/video_stories":  # a Page story: start, (file to rupload), finish
            assert r.method == "POST" and token == "PAGE-1"
            form = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
            if form["upload_phase"] == "start":
                self.started += 1
                return httpx.Response(200, json={"video_id": f"r{self.started}", "upload_url": "x"})
            assert form["upload_phase"] == "finish" and form["video_id"] in self.sent and set(form) == {"upload_phase", "video_id"}
            self.stories[form["video_id"]] = f"story{len(self.stories) + 1}"
            return httpx.Response(200, json={"success": True, "post_id": self.stories[form["video_id"]]})
        if path in ("111", "222") and "instagram_business_account" in fields:
            ig = self.ig.get(path)
            return httpx.Response(200, json={"id": path, **({"instagram_business_account": ig} if ig else {})})
        body = {k: v[0] for k, v in parse_qs(r.content.decode()).items()} if r.content else {}
        if path in (IG, f"{IG}/media") and r.method == "GET" and token in self.dead:
            return httpx.Response(400, json={"error": {"message": "Session has expired", "code": 190}})
        if path == IG and r.method == "GET":  # the account, read again by a sync
            assert token == "PAGE-1" and fields == instagram.ACCOUNT_FIELDS
            return httpx.Response(200, json={**self.ig["111"], "media_count": len(self.posts)})
        if path == f"{IG}/media" and r.method == "GET":  # its posts, a page at a time
            assert token == "PAGE-1" and fields in (instagram.MEDIA_FIELDS, instagram.MEDIA_FIELDS + instagram.MEDIA_VIEWS)
            insights = fields.endswith(instagram.MEDIA_VIEWS)
            if insights and facebook.INSTAGRAM_INSIGHTS not in self.granted:
                return httpx.Response(400, json={"error": {"message": "(#10) Application does not have permission for this action", "code": 10}})
            start, size = int(r.url.params.get("after") or 0), int(r.url.params["limit"])
            more = start + size < len(self.posts)
            page = [{**p, **({"insights": {"data": [{"name": "views", "period": "lifetime", "values": [{"value": self.views.get(p["id"], 0)}]}]}}
                             if insights else {})} for p in self.posts[start:start + size]]
            return httpx.Response(200, json={"data": page, "paging": {
                "cursors": {"after": str(start + size)}, **({"next": "https://graph.facebook.com/next"} if more else {})}})
        if path == f"{IG}/media":
            assert r.method == "POST" and token == "PAGE-1"
            assert "caption" not in str(r.url), "the caption goes in the body"
            cid = f"c{len(self.containers) + 1}"
            self.containers[cid] = {**body, "bytes": b"", "looked": 0}
            return httpx.Response(200, json={"id": cid, "uri": f"https://rupload.facebook.com/ig-api-upload/{facebook.VERSION}/{cid}"})
        if path in self.containers and fields == "status_code,status":
            c = self.containers[path]
            if self.fail or c.get("error"):  # a container that failed stays failed
                c["error"] = True
                return httpx.Response(200, json={"status_code": "ERROR", "status": "Error: unsupported video"})
            c["looked"] += 1
            done = c["bytes"] and c["looked"] > self.looks and int(path[1:]) > self.stuck
            return httpx.Response(200, json={"status_code": "PUBLISHED" if path in self.published else "FINISHED" if done else "IN_PROGRESS"})
        if path == f"{IG}/media_publish":
            cid = body["creation_id"]
            assert self.containers[cid]["bytes"] and cid not in self.published
            self.published.append(cid)
            return httpx.Response(200, json={"id": f"m{len(self.published)}"})
        return super().__call__(r)


class Instagram(unittest.TestCase):
    def setUp(self):
        store.init()
        with store.connect() as c:
            c.execute("DELETE FROM uploads")
            c.execute("DELETE FROM accounts")
        for name in (facebook.APP_KEY, "facebook-page-111", "facebook-page-222"):
            keychain.delete(name)
        self.fb = FakeMeta()
        for p in (mock.patch.object(facebook, "transport", httpx.MockTransport(self.fb)), mock.patch.object(instagram, "POLL", 0)):
            p.start()
            self.addCleanup(p.stop)
        self.api = TestClient(main.app)  # not entered: the background workers don't start

    def connect(self, **app):
        self.assertEqual(self.api.post("/api/platforms/facebook/app", json={"app_id": APP_ID, "app_secret": SECRET, **app}).status_code, 200)
        url = self.api.post("/api/platforms/facebook/connect").json()["url"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        page = self.api.get("/api/platforms/facebook/callback", params={"state": state, "code": "abc"})
        self.assertEqual(page.status_code, 200)
        return page.text

    def page(self, aid="111"):
        return next(a for a in store.accounts("facebook") if a["account_id"] == aid)

    def video(self, size=200_000):
        f = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False, dir=os.environ["ANALYZER_DATA_DIR"])
        f.write(os.urandom(size))
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def queue(self, pk, **body):
        with mock.patch.object(routes.media, "probe", return_value={"duration_sec": 30.0}):
            return self.api.post(f"/api/platforms/facebook/accounts/{pk}/uploads", json=body)

    def at(self, seconds):
        return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(time.time() + seconds))

    def run_queue(self, now=None):
        while up := store.claim_next_upload(now):
            routes.worker._run(up)

    def post(self, mid, product="REELS", kind="VIDEO", **kw):
        return {"id": mid, "caption": f"{mid} caption\nmore", "media_type": kind, "media_product_type": product,
                "timestamp": "2026-12-18T10:31:20+0000", "permalink": f"https://www.instagram.com/reel/{mid}/",
                **({"thumbnail_url": f"https://x/{mid}.jpg"} if kind == "VIDEO" else {"media_url": f"https://x/{mid}.jpg"}),
                "like_count": 7, "comments_count": 2, **kw}

    # ---------- connecting ----------

    def test_the_linked_account_comes_with_the_page(self):
        text = self.connect()
        self.assertIn("@muslimcompass", text)
        ig = store.accounts("instagram")[0]
        self.assertEqual((ig["account_id"], ig["handle"], ig["link_id"], ig["can_edit"], ig["status"]),
                         (IG, "@muslimcompass", self.page()["id"], 1, "connected"))
        self.assertEqual(ig["uploads_list"], "https://www.instagram.com/muslimcompass/")
        self.assertEqual(len(store.accounts("instagram")), 1, "Page 222 has none")
        over = {p["id"]: p for p in self.api.get("/api/platforms").json()["platforms"]}
        self.assertEqual([(a["handle"], a["can_post"], a["page"]) for a in over["instagram"]["accounts"]],
                         [("@muslimcompass", True, "The Muslim Compass")])
        pages = {a["account_id"]: a for a in over["facebook"]["accounts"]}
        self.assertEqual(pages["111"]["instagram"]["handle"], "@muslimcompass")
        self.assertIsNone(pages["222"]["instagram"])
        self.assertNotIn("PAGE-1", self.api.get("/api/platforms").text)

    def test_without_instagrams_permissions_it_is_shown_but_cant_post(self):
        self.fb.granted = list(facebook.SCOPES)
        self.connect()
        self.assertEqual(store.accounts("instagram")[0]["can_edit"], 0)
        r = self.queue(self.page()["id"], file_path=self.video(), description="Patience", when="now", instagram=True)
        self.assertEqual(r.status_code, 403)
        self.assertIn("Instagram", r.json()["detail"])
        self.assertEqual(store.all_uploads(), [], "nothing queued, not even for Facebook")
        # allowed later: signing in again says so
        self.fb.granted += list(facebook.INSTAGRAM_SCOPES)
        self.connect()
        self.assertEqual(store.accounts("instagram")[0]["can_edit"], 1)

    def test_instagrams_permissions_are_asked_for_only_from_its_button(self):
        self.api.post("/api/platforms/facebook/app", json={"app_id": APP_ID, "app_secret": SECRET})
        plain = parse_qs(urlsplit(self.api.post("/api/platforms/facebook/connect").json()["url"]).query)["scope"][0]
        both = parse_qs(urlsplit(self.api.post("/api/platforms/facebook/connect?instagram=true").json()["url"]).query)["scope"][0]
        self.assertNotIn("instagram", plain)
        self.assertEqual(both.split(","), list(facebook.SCOPES) + ["instagram_basic", "instagram_content_publish",
                                                                    "instagram_manage_insights"])

    def test_a_refresh_finds_an_account_linked_since(self):
        self.ig_later = self.fb.ig.pop("111")
        self.connect()
        self.assertEqual(store.accounts("instagram"), [])
        self.fb.ig["111"] = self.ig_later
        self.assertEqual(self.api.post(f"/api/platforms/facebook/accounts/{self.page()['id']}/refresh").status_code, 200)
        ig = store.accounts("instagram")[0]
        self.assertEqual((ig["handle"], ig["can_edit"]), ("@muslimcompass", 1), "Meta says the sign-in may post")

    def test_a_refresh_asks_meta_whether_it_may_post(self):
        self.fb.granted = list(facebook.SCOPES)
        self.connect()
        self.assertEqual(store.accounts("instagram")[0]["can_edit"], 0)
        self.fb.granted += list(facebook.INSTAGRAM_SCOPES)  # allowed on Meta's side since
        self.api.post(f"/api/platforms/facebook/accounts/{self.page()['id']}/refresh")
        self.assertEqual(store.accounts("instagram")[0]["can_edit"], 1)
        self.fb.granted = list(facebook.SCOPES)  # and taken away again
        self.api.post(f"/api/platforms/facebook/accounts/{self.page()['id']}/refresh")
        self.assertEqual(store.accounts("instagram")[0]["can_edit"], 0)

    def test_removing_the_page_removes_its_instagram(self):
        self.connect()
        self.api.post(f"/api/platforms/facebook/accounts/{self.page()['id']}/disconnect")
        self.assertEqual(store.accounts("instagram")[0]["status"], "disconnected")
        over = {p["id"]: p for p in self.api.get("/api/platforms").json()["platforms"]}
        self.assertEqual(over["instagram"]["accounts"], [])

    # ---------- posting ----------

    def test_posted_to_the_page_and_to_instagram(self):
        self.connect()
        path = self.video()
        r = self.queue(self.page()["id"], file_path=path, description="Patience\nA reminder #islam", when="now", instagram=True)
        self.assertEqual(r.status_code, 200, r.text)
        ig_up = r.json()["instagram_upload"]
        self.assertEqual((ig_up["title"], ig_up["privacy"], ig_up["status"]), ("Patience", "public", "queued"))
        self.run_queue()
        self.assertEqual(store.get_upload(r.json()["id"])["status"], "done")
        up = store.get_upload(ig_up["id"])
        self.assertEqual((up["status"], up["video_id"], up["error"], up["session_url"]), ("done", "m1", None, None))
        c = self.fb.containers["c1"]
        self.assertEqual({k: c[k] for k in ("media_type", "upload_type", "caption", "share_to_feed")},
                         {"media_type": "REELS", "upload_type": "resumable", "caption": "Patience\nA reminder #islam", "share_to_feed": "true"})
        self.assertEqual(c["bytes"], open(path, "rb").read())
        self.assertEqual(self.fb.published, ["c1"])
        listed = self.api.get(f"/api/platforms/uploads?account_id={up['account_id']}").json()["items"][0]
        self.assertEqual(listed["url"], "https://www.instagram.com/muslimcompass/")

    def test_a_scheduled_reel_is_sent_before_its_time_and_posted_at_it(self):
        self.connect()
        now = time.time()
        when = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now + 3600))
        r = self.queue(self.page()["id"], file_path=self.video(), description="Friday", when="scheduled", publish_at=when, instagram=True)
        self.assertEqual(r.status_code, 200, r.text)
        ig_id = r.json()["instagram_upload"]["id"]
        self.run_queue()  # Facebook schedules it itself; Instagram's waits
        self.assertEqual(store.get_upload(r.json()["id"])["status"], "done")
        self.assertEqual((store.get_upload(ig_id)["status"], self.fb.containers), ("queued", {}))
        sheet = {i["upload_id"]: i for i in timesheet.sheet()["items"]}
        self.assertEqual((sheet[ig_id]["platform"], sheet[ig_id]["status"]), ("instagram", "scheduled"))
        self.run_queue(now + 3600 - instagram.SEND_AHEAD + 60)  # half an hour before: sent and processed, not posted
        up = store.get_upload(ig_id)
        self.assertEqual((up["status"], up["session_url"], up["bytes_sent"]), ("queued", "c1", up["file_size"]))
        self.assertEqual(self.fb.published, [])
        self.assertIsNone(store.claim_next_upload(now + 3600 - 60), "not taken again before its time")
        with store.connect() as c:  # its time comes
            c.execute("UPDATE uploads SET publish_at=? WHERE id=?", (time.time() - 1, ig_id))
        self.run_queue()
        self.assertEqual((store.get_upload(ig_id)["status"], self.fb.published, len(self.fb.containers)), ("done", ["c1"], 1))

    # ---------- reading it back ----------

    def test_a_page_sync_reads_its_instagram_posts_for_the_time_sheet(self):
        self.connect()
        page = self.page()
        ig = instagram.linked(page["id"])
        r = self.queue(page["id"], file_path=self.video(), description="Patience", when="now", instagram=True)
        self.run_queue()  # posted from here as m1
        self.fb.posts = [self.post("m1"), self.post("p2", "FEED", "IMAGE", timestamp="2026-12-17T08:00:00+0000"),
                         self.post("p3", like_count=None)]
        with mock.patch.object(routes.syncer, "start") as start:  # the Page's sync takes its Instagram along
            self.assertEqual(self.api.post(f"/api/platforms/facebook/accounts/{page['id']}/sync").status_code, 200)
        start.assert_called_once_with([page["id"], ig["id"]])
        with mock.patch.object(instagram, "MEDIA_PAGE", 2):  # pages through the posts
            routes.syncer.run(ig["id"])
        s = self.api.get(f"/api/platforms/instagram/accounts/{ig['id']}/sync").json()
        self.assertIsNone(s["history"][0]["error"])
        self.assertEqual((s["history"][0]["result"]["reels"], s["history"][0]["calls"]), (2, 1 + 2))
        self.assertEqual(s["account"]["video_count"], 3)
        posts = {v["id"]: v for v in store.videos(ig["id"])}
        self.assertEqual({k: (v["kind"], v["privacy"], v["likes"]) for k, v in posts.items()},
                         {"m1": ("reel", "public", 7), "p2": ("post", "public", 7), "p3": ("reel", "public", None)})
        self.assertEqual((posts["m1"]["title"], posts["m1"]["published_at"], posts["m1"]["url"], posts["p2"]["thumbnail"]),
                         ("m1 caption", "2026-12-18T10:31:20Z", "https://www.instagram.com/reel/m1/", "https://x/p2.jpg"))
        # on the Time Sheet once each (the one posted from here is the synced post), at the time it went out
        items = [i for i in timesheet.sheet()["items"] if i["platform"] == "instagram"]
        self.assertEqual(sorted((i["video_id"], i["status"], i["url"]) for i in items),
                         [("m1", "published", "https://www.instagram.com/reel/m1/"),
                          ("p2", "published", "https://www.instagram.com/reel/p2/"),
                          ("p3", "published", "https://www.instagram.com/reel/p3/")])
        self.assertEqual(next(i for i in items if i["video_id"] == "m1")["file_name"], os.path.basename(store.get_upload(r.json()["instagram_upload"]["id"])["file_path"]))
        listed = self.api.get(f"/api/platforms/uploads?account_id={ig['id']}").json()["items"][0]
        self.assertEqual(listed["url"], "https://www.instagram.com/reel/m1/")  # its own address now

        self.fb.posts = [self.post("p2", "FEED", "IMAGE")]  # two taken down on Instagram
        store.update_upload(r.json()["instagram_upload"]["id"], finished_at=time.time() - 3600)  # (not just sent)
        routes.syncer.run(ig["id"])
        posts = {v["id"]: v for v in store.videos(ig["id"])}
        self.assertEqual(set(posts), {"m1", "p2"})  # the one posted from here stays, marked removed
        self.assertTrue(posts["m1"]["removed_at"])
        self.assertEqual(sorted(c["kind"] for c in store.syncs(ig["id"])[0]["result"]["changes"]), ["removed", "removed"])
        self.assertEqual((self.fb.published, len(self.fb.containers)), (["c1"], 1), "a sync only reads")

    def test_views_with_the_insights_permission_and_why_not_without(self):
        self.connect()
        ig = instagram.linked(self.page()["id"])
        self.fb.posts = [self.post("p1"), self.post("p2")]
        self.fb.views = {"p1": 1500, "p2": 40}
        routes.syncer.run(ig["id"])
        self.assertEqual({v["id"]: v["views"] for v in store.videos(ig["id"])}, {"p1": 1500, "p2": 40})
        self.assertEqual(store.get_account(ig["id"])["views"], 1540)
        self.fb.views = {"p1": 1700, "p2": 40}
        routes.syncer.run(ig["id"])
        last = store.syncs(ig["id"])[0]
        self.assertEqual((last["result"]["views"], last["result"]["views_gained"], last["calls"]), (True, 200, 2))
        page = self.api.get(f"/api/platforms/facebook/accounts/{self.page()['id']}/sync").json()["account"]
        self.assertIs(page["instagram"]["views"], True)
        item = next(i for i in timesheet.sheet()["items"] if i["video_id"] == "p1")
        self.assertEqual((item["views"], item["likes"]), (1700, 7))
        lib = self.api.get(f"/api/platforms/instagram/accounts/{ig['id']}/library").json()  # Performance's Instagram switch
        self.assertEqual([(i["id"], i["views"], i["state"]) for i in lib["items"]][:2], [("p1", 1700, "public"), ("p2", 40, "public")])
        stats = self.api.get(f"/api/platforms/accounts/{ig['id']}/stats").json()
        self.assertEqual((stats["days"][-1]["views"], stats["gained"]["p1"]), (1740, 1700))
        self.assertEqual(self.api.get(f"/api/platforms/instagram/accounts/{self.page()['id']}/library").status_code, 404)

        self.fb.granted.remove(facebook.INSTAGRAM_INSIGHTS)  # a sign-in without it: the posts still come, without views
        self.fb.posts.append(self.post("p3"))
        routes.syncer.run(ig["id"])
        last = store.syncs(ig["id"])[0]
        self.assertIsNone(last["error"])
        self.assertIn("permission", last["result"]["views"])
        self.assertEqual({v["id"]: v["views"] for v in store.videos(ig["id"])}, {"p1": None, "p2": None, "p3": None})
        page = self.api.get(f"/api/platforms/facebook/accounts/{self.page()['id']}/sync").json()["account"]
        self.assertIn("permission", page["instagram"]["views"])
        self.assertIn("instagram_manage_insights", facebook.start_sign_in("http://localhost:8765/cb", instagram=True))

    def test_an_instagram_sync_that_fails_keeps_the_last_copy(self):
        self.connect()
        ig = instagram.linked(self.page()["id"])
        self.fb.posts = [self.post("p1")]
        routes.syncer.run(ig["id"])
        self.fb.dead.add("PAGE-1")
        routes.syncer.run(ig["id"])
        self.assertEqual(store.syncs(ig["id"])[0]["error_kind"], "sign_in")
        self.assertEqual([v["id"] for v in store.videos(ig["id"])], ["p1"])
        self.assertEqual(self.api.post("/api/platforms/instagram/accounts/999/sync").status_code, 404)

    def test_what_instagram_wont_take(self):
        self.connect()
        pk, path = self.page()["id"], self.video()
        draft = self.queue(pk, file_path=path, description="Draft", when="draft", instagram=True)
        self.assertEqual(draft.status_code, 400)
        tags = self.queue(pk, file_path=path, description=" ".join(f"#t{i}" for i in range(31)), when="now", instagram=True)
        self.assertEqual(tags.status_code, 400)
        long = self.queue(pk, file_path=path, description="x" * 2201, when="now", instagram=True)
        self.assertEqual(long.status_code, 400)
        none = self.queue(self.page("222")["id"], file_path=path, description="Hi", when="now", instagram=True)
        self.assertEqual(none.status_code, 400)
        self.assertEqual(store.all_uploads(), [])

    def test_a_video_instagram_refuses_fails_and_a_retry_starts_over(self):
        self.connect()
        r = self.queue(self.page()["id"], file_path=self.video(), description="Hi", when="now", instagram=True)
        ig_id = r.json()["instagram_upload"]["id"]
        self.fb.fail = True
        self.run_queue()
        up = store.get_upload(ig_id)
        self.assertEqual(up["status"], "failed")
        self.assertIn("unsupported video", up["error"])
        self.fb.fail = False
        self.assertEqual(self.api.post(f"/api/platforms/uploads/{ig_id}/retry").status_code, 200)
        self.run_queue()
        self.assertEqual((store.get_upload(ig_id)["status"], self.fb.published), ("done", ["c2"]))


    def test_a_refused_file_says_instagrams_reason(self):
        self.connect()
        r = self.queue(self.page()["id"], file_path=self.video(), description="Hi", when="now", instagram=True)
        ig_id = r.json()["instagram_upload"]["id"]
        for answer, words in (
            ({"debug_info": {"retriable": False, "type": "ProcessingFailedError",
                             "message": '{"success":false,"error":{"message":"unauthorized user request"}}'}}, "unauthorized user request"),
            ({"debug_info": {"retriable": False, "type": "ProcessingFailedError", "message": "Unsupported file"}}, "Unsupported file"),
            ({"debug_info": {"type": "ProcessingFailedError"}}, "ProcessingFailedError"),
            ({"error": {"message": "Bad video"}}, "Bad video"),
            ({}, "no reason given"),
        ):
            self.fb.refuse = answer
            self.run_queue()
            up = store.get_upload(ig_id)
            self.assertEqual((up["error"], up["session_url"], up["bytes_sent"]), (f"Instagram didn't take the file ({words}).", None, 0))
            self.api.post(f"/api/platforms/uploads/{ig_id}/retry")
        self.fb.refuse = None
        self.run_queue()
        self.assertEqual(store.get_upload(ig_id)["status"], "done")

    def late(self, late, stuck, path=None):
        self.connect()
        r = self.queue(self.page()["id"], file_path=path or self.video(), description="Hi", when="now", instagram=True)
        self.fb.late, self.fb.stuck = late, stuck
        with mock.patch.object(instagram, "SETTLE", 0.05):
            self.run_queue()
        return store.get_upload(r.json()["instagram_upload"]["id"])

    def test_refused_for_time_but_finished_all_the_same_is_posted_once(self):
        up = self.late(late=1, stuck=0)
        self.assertEqual((up["status"], up["error"], self.fb.published, len(self.fb.containers)), ("done", None, ["c1"], 1))

    def test_refused_for_time_and_stuck_goes_again_as_a_lighter_copy(self):
        path = self.real_video()
        with mock.patch.object(instagram, "COPY_VIDEO_RATE", 80_000):
            up = self.late(late=1, stuck=1, path=path)
        self.assertEqual((up["status"], up["error"], self.fb.published), ("done", None, ["c2"]))
        self.assertEqual(self.fb.containers["c1"]["bytes"], open(path, "rb").read(), "first the video itself")
        self.assertLess(len(self.fb.containers["c2"]["bytes"]), len(self.fb.containers["c1"]["bytes"]))

    def test_refused_for_time_every_time_gives_up_and_a_retry_sends_again(self):
        up = self.late(late=9, stuck=3)
        self.assertEqual((up["status"], up["session_url"], up["bytes_sent"], len(self.fb.containers)), ("failed", None, 0, 3))
        self.assertIn("ran out of time", up["error"])
        self.assertEqual(self.fb.published, [])
        self.fb.late = 0
        self.api.post(f"/api/platforms/uploads/{up['id']}/retry")
        self.run_queue()
        self.assertEqual((store.get_upload(up["id"])["status"], self.fb.published), ("done", ["c4"]))

    # ---------- a lighter copy for a video over Instagram's limits ----------

    def real_video(self):
        path = self.video(0)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=4", "-f", "lavfi", "-i",
                        "sine=d=4", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", path], check=True)
        return path

    def test_a_video_over_the_limit_is_sent_as_a_lighter_copy(self):
        self.connect()
        path = self.real_video()
        before = open(path, "rb").read()
        r = self.queue(self.page()["id"], file_path=path, description="Hi", when="now", instagram=True)
        with mock.patch.object(instagram, "MAX_VIDEO_RATE", 100_000), mock.patch.object(instagram, "COPY_VIDEO_RATE", 80_000), \
                self.assertLogs("platforms.instagram", "INFO") as said:
            self.run_queue()
        up = store.get_upload(r.json()["instagram_upload"]["id"])
        self.assertEqual((up["status"], up["bytes_sent"], up["error"]), ("done", up["file_size"], None))
        self.assertIn("lighter copy", said.output[0])
        sent = self.fb.containers["c1"]["bytes"]
        self.assertLess(len(sent), len(before))
        self.assertLess(sent.index(b"moov"), sent.index(b"mdat"), "the index is at the front")
        self.assertNotIn(b"elst", sent, "no edit lists")
        copy = Path(self.video(0))
        copy.write_bytes(sent)
        start = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=start_time", "-of",
                                "csv=p=0", str(copy)], capture_output=True, text=True, check=True).stdout
        self.assertEqual(float(start), 0, "the picture starts with the sound")
        self.assertEqual(open(path, "rb").read(), before, "the video itself isn't changed")

    def test_a_video_within_the_limits_is_sent_as_it_is(self):
        path = Path(self.real_video())
        with instagram._fitting(path, threading.Event()) as send:
            self.assertEqual(send, path)

    def test_the_copy_is_deleted_and_canceling_stops_it(self):
        path, stop = Path(self.real_video()), threading.Event()
        with mock.patch.object(instagram, "MAX_WIDTH", 160):
            with instagram._fitting(path, stop) as send:
                self.assertEqual(media.probe(send)["width"], 160)
            self.assertFalse(send.parent.exists())
            stop.set()
            with self.assertRaises(facebook.Canceled), instagram._fitting(path, stop):
                self.fail("sent although canceled")

    # ---------- its own caption and time, and stories ----------

    def test_its_own_caption_and_time_and_both_stories(self):
        self.connect()
        r = self.queue(self.page()["id"], file_path=self.video(), description="For Facebook", when="scheduled",
                       publish_at=self.at(3600), facebook_story=True, instagram=True, instagram_caption=" For Instagram #ig ",
                       instagram_when="scheduled", instagram_publish_at=self.at(7200), instagram_story=True)
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        fb_at, ig = d["publish_at"], store.get_upload(d["instagram_upload"]["id"])
        self.assertEqual(ig["description"], "For Instagram #ig")
        self.assertAlmostEqual(ig["publish_at"] - fb_at, 3600, delta=2)
        stories = {s["account_id"]: store.get_upload(s["id"]) for s in d["stories"]}
        fb_story, ig_story = stories[self.page()["id"]], stories[ig["account_id"]]
        self.assertEqual((fb_story["post_as"], fb_story["description"], fb_story["publish_at"]), ("story", "", fb_at))
        self.assertEqual((ig_story["post_as"], ig_story["publish_at"]), ("story", ig["publish_at"]))
        # now: Facebook schedules its reel itself; the Page story, and Instagram, wait
        self.run_queue()
        self.assertEqual(store.get_upload(d["id"])["status"], "done")
        self.assertEqual([store.get_upload(i)["status"] for i in (fb_story["id"], ig["id"], ig_story["id"])], ["queued"] * 3)
        self.assertEqual((self.fb.stories, self.fb.containers), ({}, {}))
        items = {i["upload_id"]: i for i in timesheet.sheet()["items"]}
        self.assertEqual((items[fb_story["id"]]["kind"], items[fb_story["id"]]["status"]), ("story", "scheduled"))
        self.assertEqual(items[ig_story["id"]]["platform"], "instagram")
        # the Page story goes at the reel's time, not before
        self.run_queue(fb_at - 60)
        self.assertEqual(self.fb.stories, {})
        self.run_queue(fb_at + 1)
        self.assertEqual(store.get_upload(fb_story["id"])["status"], "done")
        self.assertEqual(store.get_upload(fb_story["id"])["video_id"], "story1")
        self.assertEqual(self.fb.containers, {}, "Instagram's time is an hour later")
        # Instagram: both sent half an hour before its time, then posted at it
        self.run_queue(ig["publish_at"] - instagram.SEND_AHEAD + 60)
        self.assertEqual(len(self.fb.containers), 2)
        kinds = {c["media_type"]: c for c in self.fb.containers.values()}
        self.assertEqual(kinds["REELS"]["caption"], "For Instagram #ig")
        self.assertNotIn("caption", kinds["STORIES"], "a story has no caption")
        self.assertNotIn("share_to_feed", kinds["STORIES"])
        with store.connect() as c:
            c.execute("UPDATE uploads SET publish_at=? WHERE id IN (?, ?)", (time.time() - 1, ig["id"], ig_story["id"]))
        self.run_queue()
        self.assertEqual([store.get_upload(i)["status"] for i in (ig["id"], ig_story["id"])], ["done", "done"])
        self.assertEqual(len(self.fb.published), 2)
        items = {i["upload_id"]: i for i in timesheet.sheet()["items"]}
        self.assertEqual([items[i]["status"] for i in (fb_story["id"], ig["id"], ig_story["id"])], ["published"] * 3)
        # stories aren't counted as Facebook reels, and aren't on the map of where reels are
        self.assertEqual(facebook.posted_today(self.page()["id"]), 1)
        self.assertEqual(instagram.posted_today(ig["account_id"]), 2)
        self.assertNotIn(fb_story["id"], [u["upload_id"] for u in self.api.get("/api/platforms/map").json()["other"]])

    def test_a_draft_on_facebook_can_still_go_to_instagram(self):
        self.connect()
        pk, path = self.page()["id"], self.video()
        same = self.queue(pk, file_path=path, description="Draft", when="draft", instagram=True)
        self.assertEqual(same.status_code, 400, "Instagram has no drafts: it needs its own time")
        story = self.queue(pk, file_path=path, description="Draft", when="draft", facebook_story=True)
        self.assertEqual(story.status_code, 400)
        ok = self.queue(pk, file_path=path, description="Draft", when="draft", instagram=True, instagram_when="now")
        self.assertEqual(ok.status_code, 200, ok.text)
        self.run_queue()
        self.assertEqual(self.fb.posted[store.get_upload(ok.json()["id"])["video_id"]]["video_state"], "DRAFT")
        self.assertEqual((store.get_upload(ok.json()["instagram_upload"]["id"])["status"], len(self.fb.published)), ("done", 1))

    def test_what_a_story_wont_take(self):
        self.connect()
        pk, path = self.page()["id"], self.video()
        with mock.patch.object(routes.media, "probe", return_value={"duration_sec": 75.0}):
            long = self.api.post(f"/api/platforms/facebook/accounts/{pk}/uploads",
                                 json={"file_path": path, "description": "Hi", "facebook_story": True})
        self.assertEqual(long.status_code, 400)
        self.assertIn("60 seconds", long.json()["detail"])
        with mock.patch.object(instagram, "STORY_BYTES", 1000):
            big = self.queue(pk, file_path=path, description="Hi", instagram=True, instagram_story=True)
        self.assertEqual(big.status_code, 400)
        self.assertIn("100 MB", big.json()["detail"])
        alone = self.queue(pk, file_path=path, description="Hi", instagram_story=True)
        self.assertEqual(alone.status_code, 400)
        empty = self.queue(pk, file_path=path, description="Hi", instagram=True, instagram_caption="  ")
        self.assertEqual(empty.status_code, 400)
        self.assertEqual(store.all_uploads(), [])


if __name__ == "__main__":
    unittest.main()
