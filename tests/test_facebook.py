"""Facebook Pages: adding the Meta app, signing in, keeping a token per Page, removing one, and syncing a Page's
videos and reels into the app (with their daily numbers). Facebook is faked
(httpx.MockTransport), so nothing reaches Meta, and secrets go to a file in a scratch folder, never the Keychain.

    uv run python -m unittest tests.test_facebook -v
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="facebook-tests-"))  # never the real library
os.environ["PLATFORMS_SECRET_STORE"] = "file"  # never the Keychain
os.environ["PLATFORMS_OPEN_BROWSER"] = "0"

import httpx
from fastapi.testclient import TestClient

from app import main
from app.platforms import facebook, keychain, routes, store

APP_ID, SECRET = "1234567890", "0123456789abcdef0123456789abcdef"


def _scheduled(v: dict) -> bool:
    return not v.get("published") and bool(v.get("scheduled_publish_time"))


class FakeFacebook:
    def __init__(self):
        self.granted = list(facebook.SCOPES)
        self.pages = [
            {"id": "111", "name": "The Muslim Compass", "username": "muslimcompass", "link": "https://www.facebook.com/muslimcompass",
             "picture": {"data": {"url": "https://x/pic1.jpg"}}, "followers_count": 5400, "access_token": "PAGE-1"},
            {"id": "222", "name": "Daily Duas", "picture": {"data": {"url": "https://x/pic2.jpg"}}, "fan_count": 80,
             "access_token": "PAGE-2"},
        ]
        self.calls = []
        self.dead = set()  # page tokens Meta ended
        self.videos = {"111": [  # newest first, as Facebook lists them
            {"id": "v1", "description": "Patience in hardship\nA reminder #islam", "created_time": "2026-12-17T17:59:00+0000",
             "length": 31.9, "permalink_url": "/reel/v1/", "picture": "https://x/small1.jpg",
             "thumbnails": {"data": [{"uri": "https://x/big1.jpg", "is_preferred": True}]}, "published": True,
             "status": {"video_status": "ready", "publishing_phase": {"status": "complete", "publish_status": "published",
                                                                      "publish_time": "2026-12-17T18:00:04+0000"}},
             "views": 140, "likes": {"summary": {"total_count": 12}}, "comments": {"summary": {"total_count": 2}}},
            {"id": "v2", "title": "Friday talk", "created_time": "2026-12-16T10:00:00+0000", "length": 362.1,
             "permalink_url": "https://www.facebook.com/111/videos/v2/", "published": False,  # "Only me": Meta still
             "status": {"video_status": "ready", "publishing_phase": {"status": "complete", "publish_status": "published"}},
             "views": 0},  # says publish_status "published" for it, but it isn't on the Page
            {"id": "v3", "description": "Coming Friday", "created_time": "2026-12-18T08:00:00+0000", "published": False,
             "scheduled_publish_time": 1797800000, "status": {"video_status": "ready"}, "permalink_url": "/reel/v3/"},
            {"id": "v4", "description": "", "created_time": "2026-12-18T09:00:00+0000", "published": False,
             "status": {"video_status": "processing"}, "permalink_url": "/111/videos/v4/"},
        ]}
        self.reels = {"111": ["v1", "v3"]}
        self.most = 100  # the most videos Facebook gives in one page before it says "reduce the amount of data"
        self.scheduled_error = False
        self.sent = {}  # reel id -> bytes Facebook has
        self.posted = {}  # reel id -> the finish call's form
        self.cut_at = None  # bytes after which the connection drops once
        self.started = 0
        self.states = {}  # reel id -> its video_status once it is posted
        self.covers = {}  # reel id -> the cover call's raw body
        self.moves = []  # (id, form) of every change of a scheduled time
        self.move_error = {}  # id -> Meta's error when its time is changed
        self.slow = False  # it says yes, but goes on showing the old time
        self.cover_error = None  # (http status, Meta's error) for the cover call

    def rupload(self, r: httpx.Request) -> httpx.Response:
        vid = r.url.path.rsplit("/", 1)[-1]
        assert r.url.path.startswith(f"/video-upload/{facebook.VERSION}/"), r.url.path
        assert r.headers["authorization"] == "OAuth PAGE-1", "the Page token, in the header"
        offset, size = int(r.headers["offset"]), int(r.headers["file_size"])
        assert offset == len(self.sent.get(vid, b"")), "carries on from what Facebook has"
        data = r.read()
        self.calls.append(("POST", "rupload", {"offset": offset}, {}, None))
        if self.cut_at is not None:
            self.sent[vid] = self.sent.get(vid, b"") + data[:self.cut_at - offset]
            self.cut_at = None
            raise httpx.ReadError("connection reset")
        self.sent[vid] = self.sent.get(vid, b"") + data
        assert len(self.sent[vid]) == size
        return httpx.Response(200, json={"success": True})

    def __call__(self, r: httpx.Request) -> httpx.Response:
        if r.url.host == "rupload.facebook.com":
            return self.rupload(r)
        path = r.url.path.split("/", 2)[-1]
        if path.endswith("/thumbnails"):
            assert r.method == "POST" and r.headers["authorization"] == "Bearer PAGE-1" and r.url.params["appsecret_proof"]
            assert r.headers["content-type"].startswith("multipart/form-data")
            self.calls.append((r.method, path, {}, {}, None))
            if self.cover_error:
                return httpx.Response(self.cover_error[0], json={"error": self.cover_error[1]})
            self.covers[path.split("/")[0]] = r.content
            return httpx.Response(200, json={"success": True})
        body = parse_qs(r.content.decode()) if r.content else {}
        self.calls.append((r.method, path, dict(r.url.params), body, r.headers.get("authorization")))
        assert "client_secret" not in str(r.url) and "access_token=" not in str(r.url), "a secret in an address"
        if path == "oauth/access_token":
            assert r.method == "POST"
            grant = body.get("grant_type", [""])[0]
            if body["client_secret"] != [SECRET]:
                return httpx.Response(400, json={"error": {"message": "Error validating client secret.", "code": 1}})
            if grant == "client_credentials":
                return httpx.Response(200, json={"access_token": f"{APP_ID}|{SECRET}"})
            if grant == "fb_exchange_token":
                return httpx.Response(200, json={"access_token": "USER-LONG", "expires_in": 5183944})
            if body.get("code") == ["bad"]:
                return httpx.Response(400, json={"error": {"message": "This authorization code has expired.", "code": 100}})
            return httpx.Response(200, json={"access_token": "USER-SHORT", "expires_in": 3600})
        token = (r.headers.get("authorization") or "").removeprefix("Bearer ")
        assert r.url.params.get("appsecret_proof"), "every call carries appsecret_proof"
        if path == APP_ID:
            return httpx.Response(200, json={"name": "Reel poster"})
        if path == "me":
            assert token == "USER-LONG"
            return httpx.Response(200, json={"id": "999", "name": "Badr"})
        if path == "me/permissions":
            return httpx.Response(200, json={"data": [{"permission": p, "status": "granted"} for p in self.granted]})
        if path == "me/accounts":
            assert token == "USER-LONG"
            return httpx.Response(200, json={"data": self.pages})
        if path == "111/video_reels" and r.method == "POST":
            assert token == "PAGE-1"
            phase = body["upload_phase"][0]
            if phase == "start":
                self.started += 1
                vid = f"r{self.started}"
                return httpx.Response(200, json={"video_id": vid, "upload_url": f"https://rupload.facebook.com/video-upload/{vid}"})
            vid = body["video_id"][0]
            assert phase == "finish" and vid in self.sent
            self.posted[vid] = {k: v[0] for k, v in body.items()}
            return httpx.Response(200, json={"success": True})
        if path.startswith("r") and r.url.params.get("fields") == "status":
            vid = path
            if vid in self.states:
                return httpx.Response(200, json={"status": {"video_status": self.states[vid]}})
            if vid not in self.sent:
                return httpx.Response(400, json={"error": {"message": "Unsupported get request.", "code": 100}})
            return httpx.Response(200, json={"status": {"video_status": "uploading", "uploading_phase": {
                "status": "in_progress", "bytes_transfered": len(self.sent[vid])}}})
        ids = [v["id"] for vs in self.videos.values() for v in vs]
        if r.method == "POST" and (path in ids or "_p" in path):  # a new time, on the video or on its Page post
            assert token == "PAGE-1"
            self.moves.append((path, {k: v[0] for k, v in body.items()}))
            if path in self.move_error:
                return httpx.Response(400, json={"error": self.move_error[path]})
            v = next(v for vs in self.videos.values() for v in vs if v["id"] == path.rsplit("_p", 1)[-1])
            if not self.slow:
                v["scheduled_publish_time"] = int(body["scheduled_publish_time"][0])
            return httpx.Response(200, json={"success": True})
        if r.method == "GET" and path in ids:
            return httpx.Response(200, json=next(v for vs in self.videos.values() for v in vs if v["id"] == path))
        if r.method == "GET" and path == "gone":
            return httpx.Response(400, json={"error": {"message": "Unsupported get request.", "code": 100}})
        if path == "" and r.method == "POST":  # a batch of reads by id (the scheduled videos)
            import json as _json
            out = []
            for q in _json.loads(body["batch"][0]):
                vid, _, query = q["relative_url"].partition("?")
                assert q["method"] == "GET" and "fields=" in query
                v = next((v for vs in self.videos.values() for v in vs if v["id"] == vid), None)
                out.append({"code": 200, "body": _json.dumps(v)} if v else {"code": 404, "body": '{"error":{"code":100}}'})
            return httpx.Response(200, json=out)
        if path.endswith("/scheduled_posts"):
            page = path.split("/")[0]
            if self.scheduled_error:
                return httpx.Response(400, json={"error": {"message": "Unsupported get request.", "code": 100}})
            rows = [{"id": f"{page}_p{v['id']}", "attachments": {"data": [{"type": "video_inline", "target": {"id": v["id"]}}]}}
                    for v in self.videos.get(page, []) if _scheduled(v)]
            return httpx.Response(200, json={"data": rows})
        if path.endswith("/videos") or path.endswith("/video_reels"):
            page, edge = path.split("/")
            if token in self.dead:
                return httpx.Response(400, json={"error": {"message": "Session has expired", "code": 190}})
            # as on Facebook: the videos list leaves out the scheduled ones
            rows = [v for v in self.videos.get(page, []) if not _scheduled(v)] if edge == "videos" \
                else [{"id": i} for i in self.reels.get(page, [])]
            start = int(r.url.params.get("after") or 0)
            size = int(r.url.params["limit"])
            if edge == "videos" and size > self.most:
                return httpx.Response(500, json={"error": {"message": "Please reduce the amount of data you're asking for, then retry your request", "code": 1}})
            more = start + size < len(rows)
            return httpx.Response(200, json={"data": rows[start:start + size], "paging": {
                "cursors": {"after": str(start + size)}, **({"next": "https://graph.facebook.com/next"} if more else {})}})
        if path in ("111", "222"):
            if token in self.dead:
                return httpx.Response(400, json={"error": {"message": "Session has expired", "code": 190}})
            p = next(p for p in self.pages if p["id"] == path)
            return httpx.Response(200, json={**{k: v for k, v in p.items() if k != "access_token"}, "name": p["name"] + " (new)",
                                             "category": "Religious organization", "cover": {"source": "https://x/cover.jpg"}})
        if path == "999/permissions":
            assert r.method == "DELETE" and token == f"{APP_ID}|{SECRET}"
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404, json={"error": {"message": "unknown", "code": 803}})


class Facebook(unittest.TestCase):
    def setUp(self):
        store.init()
        with store.connect() as c:
            c.execute("DELETE FROM accounts")
        for name in (facebook.APP_KEY, "facebook-page-111", "facebook-page-222"):
            keychain.delete(name)
        self.fb = FakeFacebook()
        p = mock.patch.object(facebook, "transport", httpx.MockTransport(self.fb))
        p.start()
        self.addCleanup(p.stop)
        self.api = TestClient(main.app)  # not entered: the background workers don't start

    def add_app(self, **more):
        r = self.api.post("/api/platforms/facebook/app", json={"app_id": APP_ID, "app_secret": SECRET, **more})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["app"]

    def overview(self):
        return next(p for p in self.api.get("/api/platforms").json()["platforms"] if p["id"] == "facebook")

    def sign_in(self, code="abc"):
        url = self.api.post("/api/platforms/facebook/connect").json()["url"]
        q = parse_qs(urlsplit(url).query)
        return self.api.get("/api/platforms/facebook/callback", params={"state": q["state"][0], "code": code}), q

    def test_the_app_is_checked_and_its_secret_never_shown(self):
        self.assertIsNone(self.overview()["app"])
        bad = self.api.post("/api/platforms/facebook/app", json={"app_id": APP_ID, "app_secret": "f" * 32})
        self.assertEqual(bad.status_code, 400)
        self.assertIsNone(self.overview()["app"])
        self.assertEqual(self.add_app(), {"app_id": APP_ID, "name": "Reel poster", "config_id": None})
        self.assertNotIn(SECRET, self.api.get("/api/platforms").text)
        self.assertEqual(self.api.post("/api/platforms/facebook/app", json={"app_id": "abc", "app_secret": SECRET}).status_code, 400)
        self.api.delete("/api/platforms/facebook/app")
        self.assertIsNone(self.overview()["app"])

    def test_signing_in_connects_every_page_shared(self):
        self.add_app()
        o = self.overview()
        self.assertTrue(o["redirect_uri"].startswith("http://localhost:") and o["redirect_uri"].endswith("/api/platforms/facebook/callback"))
        r, q = self.sign_in()
        self.assertEqual(r.status_code, 200)
        self.assertIn("Connected 2 Pages", r.text)
        self.assertEqual(q["scope"], [",".join(facebook.SCOPES)])
        self.assertEqual(q["redirect_uri"], [o["redirect_uri"]])
        pages = {p["title"]: p for p in self.overview()["accounts"]}
        self.assertEqual(set(pages), {"The Muslim Compass", "Daily Duas"})
        self.assertEqual(pages["The Muslim Compass"]["followers"], 5400)
        self.assertEqual(pages["Daily Duas"]["followers"], 80)  # older Pages only have fan_count
        self.assertEqual(pages["The Muslim Compass"]["handle"], "@muslimcompass")
        self.assertEqual(pages["The Muslim Compass"]["email"], "Badr")  # who signed in
        self.assertIsNone(pages["Daily Duas"]["sign_in_ends"])  # Page tokens don't end on a date
        self.assertEqual(keychain.get("facebook-page-111"), {"page_token": "PAGE-1", "user_id": "999"})
        self.assertNotIn("PAGE-1", self.api.get("/api/platforms").text)
        # the short token was swapped for a long-lived one before asking for the Pages
        grants = [c[3].get("grant_type", [""])[0] for c in self.fb.calls if c[1] == "oauth/access_token"]
        self.assertEqual(grants[-2:], ["", "fb_exchange_token"])

    def test_a_sign_in_link_works_once(self):
        self.add_app()
        _, q = self.sign_in()
        again = self.api.get("/api/platforms/facebook/callback", params={"state": q["state"][0], "code": "abc"})
        self.assertEqual(again.status_code, 400)
        self.assertIn("old or wasn&#x27;t started here", again.text)

    def test_what_goes_wrong_is_said_plainly(self):
        self.add_app()
        self.assertIn("cancelled", self.api.get("/api/platforms/facebook/callback",
                                                params={"error": "access_denied", "error_reason": "user_denied"}).text)
        r, _ = self.sign_in(code="bad")
        self.assertIn("This authorization code has expired", r.text)
        self.fb.granted = ["pages_show_list"]
        r, _ = self.sign_in()
        self.assertIn("pages_read_engagement, pages_manage_posts", r.text)
        self.fb.granted = list(facebook.SCOPES)
        self.fb.pages = []
        r, _ = self.sign_in()
        self.assertIn("No Facebook Page came back", r.text)
        self.assertEqual(self.overview()["accounts"], [])

    def test_a_business_login_configuration_replaces_the_permissions(self):
        self.add_app(config_id="5550001")
        _, q = self.sign_in()
        self.assertEqual(q["config_id"], ["5550001"])
        self.assertNotIn("scope", q)

    def test_refresh_and_a_token_meta_ended(self):
        self.add_app()
        self.sign_in()
        pk = next(p["id"] for p in self.overview()["accounts"] if p["account_id"] == "111")
        r = self.api.post(f"/api/platforms/facebook/accounts/{pk}/refresh")
        self.assertEqual(r.json()["account"]["title"], "The Muslim Compass (new)")
        self.fb.dead.add("PAGE-1")
        r = self.api.post(f"/api/platforms/facebook/accounts/{pk}/refresh")
        self.assertEqual(r.status_code, 401)
        page = next(p for p in self.overview()["accounts"] if p["id"] == pk)
        self.assertEqual(page["status"], "expired")
        self.fb.dead.clear()
        self.sign_in()  # signing in again brings it back
        self.assertEqual(next(p for p in self.overview()["accounts"] if p["id"] == pk)["status"], "connected")

    def test_removing_pages(self):
        self.add_app()
        self.sign_in()
        pks = {p["account_id"]: p["id"] for p in self.overview()["accounts"]}
        self.api.post(f"/api/platforms/facebook/accounts/{pks['111']}/disconnect")
        self.assertEqual([p["account_id"] for p in self.overview()["accounts"]], ["222"])
        self.assertIsNone(keychain.get("facebook-page-111"))
        self.assertFalse(any(c[0] == "DELETE" for c in self.fb.calls))  # another Page of that person is still here
        self.api.post(f"/api/platforms/facebook/accounts/{pks['222']}/disconnect")
        self.assertEqual(self.overview()["accounts"], [])
        self.assertTrue(any(c[0] == "DELETE" and c[1] == "999/permissions" for c in self.fb.calls))  # the last one
        self.assertEqual(self.api.post(f"/api/platforms/facebook/accounts/{pks['222']}/refresh").status_code, 404)

    def test_facebook_pages_stay_out_of_youtube(self):
        self.add_app()
        self.sign_in()
        yt = next(p for p in self.api.get("/api/platforms").json()["platforms"] if p["id"] == "youtube")
        self.assertEqual(yt["accounts"], [])
        pk = self.overview()["accounts"][0]["id"]
        self.assertEqual(self.api.get(f"/api/platforms/youtube/accounts/{pk}").status_code, 404)
        # on the map of where each reel is, as Pages (they take reels now), never as YouTube channels
        self.assertEqual({c["platform"] for c in self.api.get("/api/platforms/map").json()["channels"]}, {"facebook"})
        self.assertEqual(self.api.post(f"/api/platforms/youtube/accounts/{pk}/uploads",
                                       json={"file_path": "/x.mp4", "title": "x"}).status_code, 404)


class MainPage(unittest.TestCase):
    setUp = Facebook.setUp
    add_app = Facebook.add_app
    sign_in = Facebook.sign_in
    overview = Facebook.overview

    def test_the_main_page_comes_first_and_stays_main(self):
        store.set_setting(facebook.MAIN_KEY, None)
        self.add_app()
        self.sign_in()
        pages = self.overview()["accounts"]
        self.assertEqual([p["title"] for p in pages], ["The Muslim Compass", "Daily Duas"])  # most followed first
        self.assertFalse(any(p["main"] for p in pages))
        duas = next(p for p in pages if p["title"] == "Daily Duas")
        r = self.api.put("/api/platforms/facebook/main", json={"account_pk": duas["id"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["main"], "222")
        pages = self.overview()["accounts"]
        self.assertEqual([(p["title"], p["main"]) for p in pages], [("Daily Duas", True), ("The Muslim Compass", False)])
        self.sign_in()  # signing in again keeps it main (it is kept by the Page's Facebook id)
        self.assertEqual(self.overview()["accounts"][0]["title"], "Daily Duas")
        self.assertEqual(self.api.put("/api/platforms/facebook/main", json={"account_pk": 9999}).status_code, 404)
        self.api.put("/api/platforms/facebook/main", json={"account_pk": None})
        self.assertEqual(self.overview()["accounts"][0]["title"], "The Muslim Compass")


class PageSync(unittest.TestCase):
    """A Page's sync: what it reads, how its videos are kept, and their daily numbers. It only reads from Facebook."""

    setUp = Facebook.setUp
    add_app = Facebook.add_app
    sign_in = Facebook.sign_in

    def connected(self):
        self.add_app()
        self.sign_in()
        return next(a for a in store.accounts("facebook") if a["account_id"] == "111")

    def sync(self, pk):
        with mock.patch.object(facebook, "PAGE_SIZE", 3):  # pages through the lists
            routes.syncer.run(pk)

    def library(self, pk):
        r = self.api.get(f"/api/platforms/facebook/accounts/{pk}/library")
        self.assertEqual(r.status_code, 200, r.text)
        return {v["id"]: v for v in r.json()["items"]}

    def test_a_sync_reads_the_page_its_videos_and_reels(self):
        page = self.connected()
        self.assertEqual(self.library(page["id"]), {})
        self.sync(page["id"])
        lib = self.library(page["id"])
        self.assertEqual(set(lib), {"v1", "v2", "v3", "v4"})
        v1 = lib["v1"]
        self.assertEqual((v1["kind"], v1["state"], v1["title"]), ("reel", "public", "Patience in hardship"))
        self.assertEqual(v1["description"], "Patience in hardship\nA reminder #islam")
        self.assertEqual((v1["views"], v1["likes"], v1["comments"], v1["duration"]), (140, 12, 2, 31.9))
        self.assertEqual(v1["published_at"], "2026-12-17T18:00:04Z")  # when it went public, as ISO UTC
        self.assertEqual(v1["thumbnail"], "https://x/big1.jpg")  # the large picture, not the small one
        self.assertEqual(v1["url"], "https://www.facebook.com/reel/v1/")
        self.assertEqual((lib["v2"]["kind"], lib["v2"]["state"], lib["v2"]["title"]), ("video", "private", "Friday talk"))
        self.assertEqual((lib["v3"]["kind"], lib["v3"]["state"]), ("reel", "scheduled"))
        self.assertTrue(lib["v3"]["publish_at"].endswith("Z"))
        self.assertEqual((lib["v4"]["state"], lib["v4"]["title"]), ("processing", None))
        a = store.get_account(page["id"])
        self.assertEqual((a["video_count"], a["views"], a["category"], a["cover"]), (4, 140, "Religious organization", "https://x/cover.jpg"))
        s = self.api.get(f"/api/platforms/facebook/accounts/{page['id']}/sync").json()
        self.assertIsNone(s["history"][0]["error"])
        self.assertEqual((s["history"][0]["result"]["reels"], s["history"][0]["result"]["first"]), (2, True))
        # the Page, its reels, the videos (the scheduled one isn't listed), its scheduled posts, those read by id
        self.assertEqual(s["history"][0]["calls"], 1 + 1 + 1 + 1 + 1)
        self.assertTrue(all(c[0] == "GET" for c in self.fb.calls if "videos" in c[1] or "reels" in c[1]))

    def test_the_next_sync_says_what_changed_and_keeps_daily_numbers(self):
        page = self.connected()
        self.sync(page["id"])
        self.fb.videos["111"][0]["views"] = 200
        self.fb.videos["111"][2].update(published=True, scheduled_publish_time=None, views=5)
        del self.fb.videos["111"][1]  # v2 deleted on Facebook
        self.sync(page["id"])
        lib = self.library(page["id"])
        self.assertNotIn("v2", lib)
        self.assertEqual(lib["v3"]["state"], "public")
        result = store.syncs(page["id"])[0]["result"]
        kinds = {(c["kind"], c["video_id"]) for c in result["changes"]}
        self.assertEqual(kinds, {("removed", "v2"), ("state", "v3")})
        self.assertEqual(result["views_gained"], 60 + 5)
        stats = self.api.get(f"/api/platforms/accounts/{page['id']}/stats").json()
        self.assertEqual([d["views"] for d in stats["days"]], [205])  # one row a day: the day's last sync
        # a week ago v1 had 50 views: it gained 150 since; v3 is new this week, so all of its views count
        with store.connect() as c:
            c.execute("INSERT INTO video_stats(account_id, video_id, day, views) VALUES(?, 'v1', date('now', 'localtime', '-8 days'), 50)",
                      (page["id"],))
            c.execute("UPDATE videos SET published_at=strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id='v3'")
        stats = self.api.get(f"/api/platforms/accounts/{page['id']}/stats").json()
        self.assertEqual(stats["gained"], {"v1": 150, "v3": 5})
        self.assertTrue(stats["measured"])

    def test_a_failed_sync_keeps_the_last_copy(self):
        page = self.connected()
        self.sync(page["id"])
        self.fb.dead.add("PAGE-1")
        self.sync(page["id"])
        last = store.syncs(page["id"])[0]
        self.assertEqual(last["error_kind"], "sign_in")
        self.assertEqual(store.get_account(page["id"])["status"], "expired")
        self.assertEqual(len(self.library(page["id"])), 4)
        self.assertEqual(self.api.post(f"/api/platforms/facebook/accounts/{page['id']}/sync").status_code, 409)

    def test_too_much_data_at_once_asks_for_less(self):
        page = self.connected()
        self.fb.videos["111"] += [{**self.fb.videos["111"][0], "id": f"x{i}"} for i in range(30)]
        self.fb.most = 10  # Facebook refuses bigger pages with all the numbers
        facebook._page_sizes.clear()
        self.addCleanup(facebook._page_sizes.clear)
        with mock.patch.object(facebook, "PAGE_SIZE", 100):
            routes.syncer.run(page["id"])
        self.assertIsNone(store.syncs(page["id"])[0]["error"])
        self.assertEqual(len(self.library(page["id"])), 34)
        sizes = [int(c[2]["limit"]) for c in self.fb.calls if c[1] == "111/videos"]
        self.assertEqual(sizes, [25, 12, 6, 6, 6, 6, 6, 6], "halved until Facebook takes it, then kept")

    def test_scheduled_reels_come_from_the_scheduled_posts(self):
        page = self.connected()
        self.sync(page["id"])
        v3 = self.library(page["id"])["v3"]
        self.assertEqual((v3["state"], v3["kind"], v3["title"]), ("scheduled", "reel", "Coming Friday"))
        self.assertEqual(v3["publish_at"], facebook._iso(1797800000))
        batch = [c for c in self.fb.calls if c[0] == "POST" and c[1] == ""]
        self.assertEqual(len(batch), 1)
        # once it is posted it is in the videos list, and still the same video here
        self.fb.videos["111"][2].update(published=True, scheduled_publish_time=None)
        self.sync(page["id"])
        self.assertEqual(self.library(page["id"])["v3"]["state"], "public")

    def test_unreadable_scheduled_posts_call_nothing_gone(self):
        page = self.connected()
        self.sync(page["id"])
        self.fb.scheduled_error = True
        self.fb.videos["111"].pop(0)  # v1 really is gone, but the list wasn't read whole
        self.sync(page["id"])
        last = store.syncs(page["id"])[0]
        self.assertIsNone(last["error"])
        lib = self.library(page["id"])
        self.assertEqual((lib["v1"]["state"], lib["v3"]["state"]), ("public", "scheduled"), "kept as they were")

    def test_removing_a_page_forgets_its_videos(self):
        page = self.connected()
        self.sync(page["id"])
        self.api.post(f"/api/platforms/facebook/accounts/{page['id']}/disconnect")
        self.assertEqual(store.videos(page["id"]), [])
        with store.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) n FROM video_stats WHERE account_id=?", (page["id"],)).fetchone()["n"], 0)
        self.assertEqual(self.api.get(f"/api/platforms/facebook/accounts/{page['id']}/library").status_code, 404)

    def test_facebook_times(self):
        self.assertEqual(facebook._iso("2026-12-17T18:00:04+0000"), "2026-12-17T18:00:04Z")
        self.assertEqual(facebook._iso("2026-12-17T23:00:04+0500"), "2026-12-17T18:00:04Z")
        self.assertEqual(facebook._iso(0), None)
        self.assertEqual(facebook._iso("soon"), None)
        self.assertEqual(facebook._iso(1797800000), "2026-12-20T20:53:20Z")


class MovingTheTime(unittest.TestCase):
    """Change time: a scheduled reel moved on Facebook from the panel (its video, else its Page post), read back, and
    nothing else touched."""

    setUp = Facebook.setUp
    add_app = Facebook.add_app
    sign_in = Facebook.sign_in
    connected = PageSync.connected

    def ready(self):
        import time as _time
        p = mock.patch.object(facebook, "READ_BACK", (0, 0))
        p.start()
        self.addCleanup(p.stop)
        self.page = self.connected()
        self.old = int(_time.time()) + 86400
        self.fb.videos["111"].insert(0, {"id": "s9", "title": "Patience", "description": "Patience", "length": 30.0,
                                         "published": False, "scheduled_publish_time": self.old,
                                         "status": {"video_status": "ready"}})
        with store.connect() as c:
            c.execute("INSERT OR REPLACE INTO videos(account_id, id, title, privacy, publish_at, upload_status, synced_at) "
                      "VALUES(?,?,?,?,?,?,?)", (self.page["id"], "s9", "Patience", "private", facebook._iso(self.old), "processed", _time.time()))

    def move(self, hours, vid="s9"):
        import time as _time
        from datetime import datetime, timezone
        self.at = int(_time.time() + hours * 3600)
        return self.api.put(f"/api/platforms/facebook/accounts/{self.page['id']}/videos/{vid}/publish-at",
                            json={"publish_at": datetime.fromtimestamp(self.at, timezone.utc).isoformat()})

    def kept(self):
        items = self.api.get(f"/api/platforms/facebook/accounts/{self.page['id']}/library").json()["items"]
        return next(i for i in items if i["id"] == "s9")

    def test_moves_it_and_only_its_time(self):
        self.ready()
        r = self.move(48)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["confirmed"])
        self.assertEqual(self.fb.moves, [("s9", {"scheduled_publish_time": str(self.at)})])
        self.assertEqual(self.kept()["publish_at"], facebook._iso(self.at))
        self.assertIn("video_id=s9", self.kept()["studio_url"])

    def test_its_page_post_when_the_video_says_no(self):
        self.ready()
        self.fb.move_error = {"s9": {"message": "(#100) No", "code": 100}}
        self.assertEqual(self.move(48).status_code, 200)
        self.assertEqual([m[0] for m in self.fb.moves], ["s9", "111_ps9"])
        self.assertEqual(self.kept()["publish_at"], facebook._iso(self.at))

    def test_a_refusal_changes_nothing(self):
        self.ready()
        no = {"message": "(#200) Not your app's post", "code": 200}
        self.fb.move_error = {"s9": no, "111_ps9": no}
        r = self.move(48)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Its time hasn't changed", r.json()["detail"])
        self.assertEqual(self.kept()["publish_at"], facebook._iso(self.old))
        self.assertEqual(store.get_account(self.page["id"])["status"], "connected")

    def test_not_shown_yet(self):
        self.ready()
        self.fb.slow = True
        r = self.move(48)
        self.assertEqual((r.status_code, r.json()["confirmed"]), (200, False))
        self.assertEqual(self.kept()["publish_at"], facebook._iso(self.old))  # until a sync says so

    def test_only_a_scheduled_reel_and_a_good_time(self):
        self.ready()
        for hours in (0.1, 24 * 30):
            self.assertEqual(self.move(hours).status_code, 400, hours)
        self.assertEqual(self.move(48, "gone").status_code, 409)
        self.fb.videos["111"][0]["published"] = True  # it was posted meanwhile
        r = self.move(48)
        self.assertEqual(r.status_code, 409)
        self.assertIn("isn't scheduled any more", r.json()["detail"])
        self.assertEqual(self.fb.moves, [])


class Posting(unittest.TestCase):
    """Posting a reel to a Page: Meta's three steps (start, send the file, finish), carrying on after a cut, and
    Meta's limits (3 to 90 seconds, 15 minutes to 29 days ahead, 30 a day)."""

    setUp = Facebook.setUp
    add_app = Facebook.add_app
    sign_in = Facebook.sign_in
    connected = PageSync.connected

    def video(self, size=300_000):
        f = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False, dir=os.environ["ANALYZER_DATA_DIR"])
        f.write(os.urandom(size))
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def queue(self, pk, **body):
        with mock.patch.object(routes.media, "probe", return_value={"duration_sec": body.pop("length", 30.0), "width": 1080, "height": 1920}):
            return self.api.post(f"/api/platforms/facebook/accounts/{pk}/uploads", json=body)

    def run_queue(self):
        while up := store.claim_next_upload():
            routes.worker._run(up)

    def test_a_reel_is_sent_and_posted(self):
        page = self.connected()
        path = self.video()
        r = self.queue(page["id"], file_path=path, description="Patience\nA reminder #islam", when="now")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["title"], r.json()["privacy"], r.json()["status"]), ("Patience", "public", "queued"))
        self.run_queue()
        up = store.get_upload(r.json()["id"])
        self.assertEqual((up["status"], up["video_id"], up["error"]), ("done", "r1", None))
        self.assertEqual(self.fb.sent["r1"], open(path, "rb").read())
        self.assertEqual(self.fb.posted["r1"], {"upload_phase": "finish", "video_id": "r1", "video_state": "PUBLISHED",
                                                "description": "Patience\nA reminder #islam", "title": "Patience"})
        listed = self.api.get(f"/api/platforms/uploads?account_id={page['id']}").json()["items"][0]
        self.assertEqual(listed["url"], "https://www.facebook.com/reel/r1")
        self.assertIn("business.facebook.com", listed["studio_url"])
        self.assertNotIn("session_url", listed)

    def test_scheduled_and_draft(self):
        import time as _time
        from datetime import datetime, timezone
        page = self.connected()
        path = self.video(1000)
        at = datetime.fromtimestamp(_time.time() + 7200, timezone.utc).isoformat()
        r = self.queue(page["id"], file_path=path, description="Later", when="scheduled", publish_at=at)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["privacy"], "private")
        self.queue(page["id"], file_path=path, description="Draft", when="draft")
        self.run_queue()
        self.assertEqual(self.fb.posted["r1"]["video_state"], "SCHEDULED")
        self.assertEqual(int(self.fb.posted["r1"]["scheduled_publish_time"]), int(datetime.fromisoformat(at).timestamp()))
        self.assertEqual(self.fb.posted["r2"]["video_state"], "DRAFT")
        sched = self.api.get(f"/api/platforms/facebook/accounts/{page['id']}/scheduled").json()["items"]
        self.assertEqual([(i["title"], i["state"]) for i in sched], [("Later", "scheduled")])
        # Best times works around it
        plan = self.api.get(f"/api/platforms/schedule?tz=UTC&account={page['id']}").json()
        self.assertEqual(len(plan["days"]), 7)
        too_far = datetime.fromtimestamp(_time.time() + 31 * 86400, timezone.utc).isoformat()
        r = self.queue(page["id"], file_path=path, description="x", when="scheduled", publish_at=too_far)
        self.assertEqual(r.status_code, 400)
        self.assertIn("29 days", r.json()["detail"])

    def test_a_cut_off_upload_carries_on(self):
        page = self.connected()
        path = self.video(200_000)
        r = self.queue(page["id"], file_path=path, description="Cut", when="now")
        self.fb.cut_at = 50_000
        self.run_queue()
        up = store.get_upload(r.json()["id"])
        self.assertEqual(up["status"], "failed")
        self.assertIn("carries on", up["error"])
        self.assertEqual(self.api.post(f"/api/platforms/uploads/{up['id']}/retry").status_code, 200)
        self.run_queue()
        up = store.get_upload(r.json()["id"])
        self.assertEqual((up["status"], self.fb.started), ("done", 1))  # the same reel: no second start
        offsets = [c[2]["offset"] for c in self.fb.calls if c[1] == "rupload"]
        self.assertEqual(offsets, [0, 50_000])
        self.assertEqual(self.fb.sent["r1"], open(path, "rb").read())

    def with_cover(self, data=b"\xff\xd8\xffTHE COVER", **body):
        path = Path(self.video(1000))
        cover = path.with_name(path.stem + "-thumbnail.jpg")
        cover.write_bytes(data)
        self.addCleanup(cover.unlink)
        r = self.queue(self.page["id"], file_path=str(path), description="A reel", cover=True, **body)
        self.assertEqual(r.status_code, 200, r.text)
        self.run_queue()
        return r.json()["id"]

    def look(self, up_id):
        """The queue's next look at a waiting cover, as if its time had come."""
        store.update_upload(up_id, thumbnail_next=0)
        routes.worker._thumbnail(store.claim_due_thumbnail())
        return store.get_upload(up_id)

    def test_the_cover_goes_once_the_video_is_processed(self):
        import time as _time
        from datetime import datetime, timezone
        self.page = self.connected()
        at = datetime.fromtimestamp(_time.time() + 7200, timezone.utc).isoformat()
        for n, body in enumerate(({"when": "now"}, {"when": "scheduled", "publish_at": at}, {"when": "draft"}), 1):
            up = self.with_cover(**body)
            self.assertEqual(store.get_upload(up)["thumbnail_status"], "waiting")
            self.fb.states[f"r{n}"] = "processing"
            self.assertEqual(self.look(up)["thumbnail_status"], "waiting")
            self.assertNotIn(f"r{n}", self.fb.covers)
            self.fb.states[f"r{n}"] = "ready"
            self.assertEqual(self.look(up)["thumbnail_status"], "set")
            sent = self.fb.covers[f"r{n}"]
            self.assertIn(b"THE COVER", sent)
            self.assertIn(b'name="is_preferred"\r\n\r\ntrue', sent)
            self.assertIn(b'name="source"; filename="cover.jpg"', sent)

    def test_a_refused_cover_leaves_the_reel_and_can_go_again(self):
        self.page = self.connected()
        up = self.with_cover(when="now")
        self.fb.states["r1"] = "ready"
        self.fb.cover_error = (400, {"message": "(#200) Permissions error", "code": 200})
        row = self.look(up)
        self.assertEqual((row["status"], row["video_id"], row["thumbnail_status"]), ("done", "r1", "failed"))
        self.assertIn("The reel itself is fine", row["thumbnail_error"])
        self.assertEqual(store.get_account(self.page["id"])["status"], "connected")
        self.fb.cover_error = None
        self.assertEqual(self.api.post(f"/api/platforms/uploads/{up}/thumbnail").status_code, 200)
        self.assertEqual(self.look(up)["thumbnail_status"], "set")

    def test_trouble_that_passes_is_tried_again(self):
        self.page = self.connected()
        up = self.with_cover(when="now")
        self.fb.states["r1"] = "ready"
        self.fb.cover_error = (500, {"message": "Try later", "code": 2})
        self.assertEqual(self.look(up)["thumbnail_status"], "waiting")
        self.fb.cover_error = None
        self.assertEqual(self.look(up)["thumbnail_status"], "set")

    def test_no_cover_unless_asked_and_there_is_one(self):
        self.page = self.connected()
        up = self.queue(self.page["id"], file_path=self.video(1000), description="x", cover=True).json()["id"]
        path = Path(self.video(1000))
        cover = path.with_name(path.stem + "-thumbnail.jpg")
        cover.write_bytes(b"\xff\xd8\xffX")
        self.addCleanup(cover.unlink)
        off = self.queue(self.page["id"], file_path=str(path), description="y").json()["id"]
        self.run_queue()
        self.assertEqual([store.get_upload(i)["thumbnail_status"] for i in (up, off)], [None, None])

    def test_a_reel_sends_its_facebook_cover(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "thumbnail.jpg").write_bytes(b"\xff\xd8\xffYOUTUBE")
        (folder / "thumbnail-facebook.jpg").write_bytes(b"\xff\xd8\xffFACEBOOK")
        page = self.connected()
        yt = store.save_account("youtube", {"account_id": "yt-c", "title": "C", "handle": "@c", "thumbnail": None, "secret_key": "none"})
        with mock.patch.object(routes.reel_store, "thumbnail_get", return_value={"file_path": str(folder / "thumbnail.jpg")}), \
                mock.patch.object(routes.reel_store, "project_dir", return_value=folder):
            for account, want in ((page["id"], b"FACEBOOK"), (yt, b"YOUTUBE")):
                up = store.add_upload(account, {"file_path": "/x.mp4", "file_name": "x.mp4", "file_size": 1, "title": "x", "privacy": "private"})
                self.assertTrue(routes._queue_thumbnail(up, 7))
                self.assertIn(want, Path(store.get_upload(up)["thumbnail_path"]).read_bytes())
                store.update_upload(up, status="canceled")

    def test_meta_limits(self):
        page = self.connected()
        path = self.video(1000)
        r = self.queue(page["id"], file_path=path, description="Long", when="now", length=120.0)
        self.assertEqual(r.status_code, 400)
        self.assertIn("3 to 90 seconds", r.json()["detail"])
        self.assertEqual(self.queue(page["id"], file_path="/no/such.mp4", description="x").status_code, 400)
        self.assertEqual(self.queue(page["id"], file_path=path, description="x", when="soon").status_code, 400)
        import time as _time
        with store.connect() as c:
            for _ in range(facebook.POSTS_A_DAY):
                c.execute("INSERT INTO uploads(account_id, file_path, file_name, file_size, title, status, finished_at, "
                          "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                          (page["id"], path, "a.mp4", 1000, "a", "done", _time.time() - 60, _time.time(), _time.time()))
        r = self.queue(page["id"], file_path=path, description="One too many", when="now")
        self.assertEqual(r.status_code, 429)


class Matching(unittest.TestCase):
    """The reels already on a Page, posted some other way, are linked to their files on this Mac (match.py)."""

    setUp = Facebook.setUp
    add_app = Facebook.add_app
    sign_in = Facebook.sign_in
    connected = PageSync.connected
    sync = PageSync.sync
    library = PageSync.library

    def files(self, *rows):
        from app.exported import store as exported_store
        exported_store.init()
        with exported_store.connect() as c:
            c.execute("DELETE FROM files")
        for i, (name, length, *wide) in enumerate(rows):
            w, h = (1920, 1080) if wide else (1080, 1920)
            exported_store.save_file({"path": f"/Users/x/Export/{name}", "size": 1000 + i, "mtime": 1.0 + i,
                                      "checksum": f"sum{i}", "duration": length, "width": w, "height": h})

    def test_reels_are_linked_to_their_files(self):
        self.files(("patience-in-hardship-reminder.mp4", 31.87), ("patience-in-hardship-reminder-facebook.mp4", 31.9),
                   ("gratitude-every-day.mp4", 31.5), ("friday-talk-full.mp4", 362.1), ("coming-friday.mp4", 50.0))
        page = self.connected()
        self.sync(page["id"])
        lib = self.library(page["id"])
        v1 = lib["v1"]["file"]
        # the same length and shared words; of the two exports of that reel, the one made for Facebook
        self.assertEqual((v1["name"], v1["how"], v1["checksum"]), ("patience-in-hardship-reminder-facebook.mp4", "match", "sum1"))
        self.assertIsNone(lib["v2"]["file"])  # "Friday talk": two words in common are too few to be sure
        self.assertIsNone(lib["v3"]["file"])  # no length: nothing to go by
        # picked by hand: a later sync keeps it
        r = self.api.put(f"/api/platforms/facebook/accounts/{page['id']}/videos/v1/file", json={"checksum": "sum2"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["file"]["how"], "hand")
        names = [c["name"] for c in r.json()["items"]]
        # most words in common first, then the closest length
        self.assertEqual(names[:2], ["patience-in-hardship-reminder-facebook.mp4", "patience-in-hardship-reminder.mp4"])
        self.assertIn("gratitude-every-day.mp4", names)
        self.sync(page["id"])
        self.assertEqual(self.library(page["id"])["v1"]["file"]["name"], "gratitude-every-day.mp4")
        # none of them
        self.api.put(f"/api/platforms/facebook/accounts/{page['id']}/videos/v1/file", json={"checksum": None})
        self.assertEqual(self.library(page["id"])["v1"]["file"], {"how": "none"})
        self.assertEqual(self.api.put(f"/api/platforms/facebook/accounts/{page['id']}/videos/v1/file",
                                      json={"checksum": "nope"}).status_code, 404)
        self.assertEqual(self.api.put(f"/api/platforms/facebook/accounts/{page['id']}/videos/zz/file",
                                      json={"checksum": "sum0"}).status_code, 404)

    def test_two_different_files_that_fit_are_left_to_pick(self):
        self.files(("patience-in-hardship-reminder.mp4", 31.9), ("reminder-of-patience-hardship.mp4", 31.9))
        page = self.connected()
        self.sync(page["id"])
        self.assertIsNone(self.library(page["id"])["v1"]["file"])

    def test_a_reel_posted_twice_gets_its_file_both_times(self):
        self.files(("patience-in-hardship-reminder.mp4", 31.9))
        v1 = self.fb.videos["111"][0]
        self.fb.videos["111"].append({**v1, "id": "v5"})  # posted again as it was
        page = self.connected()
        self.sync(page["id"])
        name = "patience-in-hardship-reminder.mp4"
        lib = self.library(page["id"])
        self.assertEqual((lib["v1"]["file"]["name"], lib["v5"]["file"]["name"]), (name, name))
        self.fb.videos["111"] += [
            {**v1, "id": "v6", "description": "Be patient: a reminder about patience in hardship"},  # caption rewritten
            {**v1, "id": "v7", "description": ""},  # no caption at all
            {**v1, "id": "v8", "description": "", "length": 31.4},  # no caption, and not as long: another reel
        ]
        self.sync(page["id"])
        lib = self.library(page["id"])
        self.assertEqual((lib["v6"]["file"]["name"], lib["v7"]["file"]["name"], lib["v8"]["file"]), (name, name, None))
        self.assertEqual({lib[v]["file"]["how"] for v in ("v1", "v5", "v6", "v7")}, {"match"})

    def test_a_reel_gets_the_vertical_export(self):
        self.files(("patience-in-hardship-reminder.mp4", 31.9, "wide"), ("9_16-patience-in-hardship-reminder.mp4", 31.9))
        page = self.connected()
        self.sync(page["id"])
        self.assertEqual(self.library(page["id"])["v1"]["file"]["name"], "9_16-patience-in-hardship-reminder.mp4")

    def test_parts_of_a_series_dont_share_a_file(self):
        self.files(("who-was-abu-bakr-part-3.mp4", 422.5))
        v1 = self.fb.videos["111"][0]
        part3 = {**v1, "id": "p3", "title": "Who was Abu Bakr? Part 3", "description": "", "length": 422.5}
        part7 = {**part3, "id": "p7", "title": "Who was Abu Bakr? Part 7"}
        self.fb.videos["111"] += [part3, part7]
        page = self.connected()
        self.sync(page["id"])
        lib = self.library(page["id"])
        self.assertEqual((lib["p3"]["file"], lib["p7"]["file"]), (None, None))  # as long as each other: you say which
        part7["length"] = 422.0  # now part 3 fits better, and part 7 is no repost of it
        self.sync(page["id"])
        lib = self.library(page["id"])
        self.assertEqual((lib["p3"]["file"]["name"], lib["p7"]["file"]), ("who-was-abu-bakr-part-3.mp4", None))

    def test_found_reels_show_in_exported_items(self):
        self.files(("patience-in-hardship-reminder.mp4", 31.9))
        page = self.connected()
        self.sync(page["id"])
        items = self.api.get("/api/exported-items").json()
        it = next(i for i in items["items"] if i["checksum"] == "sum0")
        self.assertEqual([(u["account_id"], u["found"], u["url"], u["platform"]) for u in it["uploads"]],
                         [(page["id"], "match", "https://www.facebook.com/reel/v1/", "facebook")])
        self.assertIn(page["id"], [c["id"] for c in items["channels"]])
        # a disconnected Page forgets which file each video was
        self.api.post(f"/api/platforms/facebook/accounts/{page['id']}/disconnect")
        self.assertEqual(store.video_files(page["id"]), {})


if __name__ == "__main__":
    unittest.main()
