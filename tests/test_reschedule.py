"""Changing when a scheduled video goes public, from Platforms: only its status is sent to YouTube (videos.update), with
the fields YouTube would otherwise reset sent back as they were; it needs a sign-in that lets the app edit videos.
No network: YouTube is faked.

    uv run python -m unittest tests.test_reschedule -v
"""

import json
import os
import re
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="reschedule-tests-"))  # never the real library

import httpx
from fastapi.testclient import TestClient

from app import main
from app.platforms import routes, store, youtube

CHANNEL = "UC" + "r" * 22


class FakeYouTube:
    def __init__(self):
        self.status = {"privacyStatus": "private", "publishAt": "2027-01-02T10:00:00Z", "embeddable": False,
                       "publicStatsViewable": True, "license": "creativeCommon", "uploadStatus": "processed"}
        self.updates: list[tuple[dict, dict]] = []  # (query, body) of each videos.update
        self.deny = False  # the sign-in lacks the edit permission

    def __call__(self, r: httpx.Request) -> httpx.Response:
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(r.url)).query).items()}
        assert r.url.path == "/youtube/v3/videos", r.url.path
        if r.method == "GET":
            return httpx.Response(200, json={"items": [{"id": q["id"], "status": self.status}] if q["id"] == "v1" else []})
        assert r.method == "PUT"
        body = json.loads(r.content)
        if self.deny:
            return httpx.Response(403, json={"error": {"code": 403, "message": "Request had insufficient authentication scopes.",
                                                       "errors": [{"reason": "insufficientPermissions"}]}})
        self.updates.append((q, body))
        self.status = {**self.status, **body["status"]}
        return httpx.Response(200, json={"id": body["id"], "status": self.status})


def ahead(hours: float) -> str:
    return (datetime.now(UTC) + timedelta(hours=hours)).astimezone().isoformat(timespec="seconds")


class RescheduleTest(unittest.TestCase):
    def setUp(self):
        store.init()
        with store.connect() as c:
            for t in ("videos", "uploads", "accounts"):
                c.execute(f"DELETE FROM {t}")
        self.pk = store.save_account("youtube", {"account_id": CHANNEL, "handle": "@mine", "uploads_list": "UU1"})
        with store.connect() as c:
            c.execute("INSERT INTO videos(account_id, id, title, privacy, publish_at, upload_status, synced_at) "
                      "VALUES(?,?,?,?,?,?,?)", (self.pk, "v1", "Friday", "private", "2027-01-02T10:00:00Z", "processed", time.time()))
        self.up = store.add_upload(self.pk, {"file_path": "/x.mp4", "file_name": "x.mp4", "file_size": 1, "title": "Friday",
                                             "privacy": "private", "publish_at": 1798884000.0})
        store.update_upload(self.up, status="done", video_id="v1", finished_at=time.time())
        self.yt = FakeYouTube()
        for p in (mock.patch.object(youtube, "transport", httpx.MockTransport(self.yt)),
                  mock.patch.object(youtube, "access_token", lambda *a, **k: "token")):
            p.start()
            self.addCleanup(p.stop)
        self.api = TestClient(main.app)  # not entered: the background workers don't start

    def move(self, when: str, video: str = "v1"):
        return self.api.put(f"/api/platforms/youtube/accounts/{self.pk}/videos/{video}/publish-at", json={"publish_at": when})

    def test_moves_the_time_on_youtube(self):
        store.set_can_edit(self.pk, True)
        when = ahead(5)
        r = self.move(when)
        self.assertEqual(r.status_code, 200, r.text)
        utc = datetime.fromisoformat(when).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        (q, body), = self.yt.updates
        self.assertEqual(q, {"part": "status"})  # nothing but the status: the title and the rest stay as they are
        self.assertEqual(body, {"id": "v1", "status": {"privacyStatus": "private", "publishAt": utc, "embeddable": False,
                                                       "publicStatsViewable": True, "license": "creativeCommon"}})
        self.assertEqual(r.json()["publish_at"], utc)
        at = datetime.fromisoformat(when).timestamp()
        # here too, without waiting for a sync: the list and the planner's taken times; the upload keeps the time it
        # was sent with
        self.assertEqual(routes.library(self.pk)["items"][0]["publish_at"], utc)
        self.assertEqual(store.get_upload(self.up)["publish_at"], 1798884000.0)
        self.assertEqual([i["publish_at"] for i in routes._scheduled(self.pk)["items"]], [at])

    def test_a_video_no_sync_has_seen_yet(self):
        store.set_can_edit(self.pk, True)
        with store.connect() as c:
            c.execute("DELETE FROM videos")
        when = ahead(30)
        self.assertEqual(self.move(when).status_code, 200)
        at = datetime.fromisoformat(when).timestamp()
        self.assertEqual(store.get_upload(self.up)["publish_at"], at)  # the upload is all there is
        self.assertEqual([i["publish_at"] for i in routes._scheduled(self.pk)["items"]], [at])

    def test_needs_the_edit_permission(self):
        r = self.move(ahead(5))  # signed in before the app asked for it
        self.assertEqual(r.status_code, 403)
        self.assertIn("sign in to YouTube again", r.json()["detail"])
        self.assertEqual(self.yt.updates, [])
        store.set_can_edit(self.pk, True)
        self.yt.deny = True  # the box was unticked on Google's page
        r = self.move(ahead(5))
        self.assertEqual(r.status_code, 403)
        self.assertFalse(store.get_account(self.pk)["can_edit"])  # the page offers to sign in again
        self.assertEqual(routes.library(self.pk)["items"][0]["publish_at"], "2027-01-02T10:00:00Z")

    def test_only_a_scheduled_video_and_a_good_time(self):
        store.set_can_edit(self.pk, True)
        for bad in (ahead(0.1), ahead(24 * 200), "tomorrow"):
            self.assertEqual(self.move(bad).status_code, 400, bad)
        self.assertEqual(self.move(ahead(5), "gone").status_code, 409)  # deleted on YouTube
        self.yt.status = {"privacyStatus": "public", "embeddable": True}  # it went public meanwhile
        r = self.move(ahead(5))
        self.assertEqual(r.status_code, 409)
        self.assertIn("isn't scheduled any more", r.json()["detail"])
        self.assertEqual(self.yt.updates, [])


class SignInTest(unittest.TestCase):
    """The sign-in asks for the edit permission too, and keeps whether it was given; it still works without it."""

    def setUp(self):
        store.init()

    def sign_in(self, scopes: str) -> dict:
        def token(r: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": scopes})
        with mock.patch.object(youtube, "_client", lambda: {"client_id": "cid", "client_secret": "s"}), \
                mock.patch.object(youtube, "transport", httpx.MockTransport(token)), \
                mock.patch.object(youtube, "fetch_channel", lambda t: {"account_id": CHANNEL, "handle": "@mine", "uploads_list": "UU1"}), \
                mock.patch.object(youtube.keychain, "put"):
            url = youtube.start_sign_in("http://127.0.0.1/cb")
            asked = parse_qs(urlsplit(url).query)["scope"][0].split()
            self.assertIn(youtube.EDIT_SCOPE, asked)
            state = parse_qs(urlsplit(url).query)["state"][0]
            return youtube.finish_sign_in(state, "code")

    def test_keeps_whether_editing_was_allowed(self):
        both = " ".join(youtube.SCOPES)
        self.assertTrue(self.sign_in(f"{both} {youtube.EDIT_SCOPE}")["can_edit"])
        self.assertFalse(self.sign_in(both)["can_edit"])  # the box unticked: it still connects, and can't move times


class Page(unittest.TestCase):
    """retime.js (the editor in a video's side panel) calls a real route and imports only what exists."""
    HERE = Path(__file__).resolve().parent.parent / "app" / "static" / "tools" / "platforms"

    def test_calls_and_imports(self):
        js = (self.HERE / "retime.js").read_text()
        routes_ = {(m, re.sub(r"\{\w+\}", "{}", r.path)) for r in routes.router.routes for m in getattr(r, "methods", ())}
        calls = [(m, "/api/platforms" + re.sub(r"\$\{[^}]+\}", "{}", p)) for p, m in re.findall(r"send\(`([^`]+)`, '(\w+)'", js)]
        self.assertEqual(calls, [("PUT", "/api/platforms/facebook/accounts/{}/videos/{}/publish-at"),
                                 ("PUT", "/api/platforms/youtube/accounts/{}/videos/{}/publish-at")])
        self.assertLessEqual(set(calls), routes_)
        for page in ("retime.js", "library.js", "platforms.js", "facebook.js"):
            src = (self.HERE / page).read_text()
            for names, mod in re.findall(r"import \{([^}]*)\} from './(\w+)\.js'", src):
                have = (self.HERE / f"{mod}.js").read_text()
                for name in (n.strip() for n in names.split(",") if n.strip()):
                    self.assertRegex(have, rf"export (?:const|function|async function) {re.escape(name)}(?![\w$])", f"{page} → {mod}.js: {name}")


if __name__ == "__main__":
    unittest.main()
