"""Facebook Pages: adding the Meta app, signing in, keeping a token per Page, removing one, and syncing a Page's
videos and reels into the app (with their daily numbers). Facebook is faked
(httpx.MockTransport), so nothing reaches Meta, and secrets go to a file in a scratch folder, never the Keychain.

    uv run python -m unittest tests.test_facebook -v
"""

import os
import tempfile
import unittest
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
             "permalink_url": "https://www.facebook.com/111/videos/v2/", "published": False,
             "status": {"video_status": "ready"}, "views": 0},
            {"id": "v3", "description": "Coming Friday", "created_time": "2026-12-18T08:00:00+0000", "published": False,
             "scheduled_publish_time": 1797800000, "status": {"video_status": "ready"}, "permalink_url": "/reel/v3/"},
            {"id": "v4", "description": "", "created_time": "2026-12-18T09:00:00+0000", "published": False,
             "status": {"video_status": "processing"}, "permalink_url": "/111/videos/v4/"},
        ]}
        self.reels = {"111": ["v1", "v3"]}

    def __call__(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path.split("/", 2)[-1]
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
        if path.endswith("/videos") or path.endswith("/video_reels"):
            page, edge = path.split("/")
            if token in self.dead:
                return httpx.Response(400, json={"error": {"message": "Session has expired", "code": 190}})
            rows = self.videos.get(page, []) if edge == "videos" else [{"id": i} for i in self.reels.get(page, [])]
            start = int(r.url.params.get("after") or 0)
            size = int(r.url.params["limit"])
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
        self.assertEqual(self.api.get("/api/platforms/map").json()["channels"], [])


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
        self.assertEqual((v1["views"], v1["likes"], v1["comments"], v1["duration"]), (140, 12, 2, 32))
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
        self.assertEqual(s["history"][0]["calls"], 1 + 1 + 2)  # the Page, its reels, two pages of videos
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


if __name__ == "__main__":
    unittest.main()
