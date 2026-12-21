"""Sync with YouTube: what is read, what is noticed as changed, and what happens when YouTube says no. YouTube is
faked (httpx.MockTransport), so nothing reaches Google; a request that isn't a read fails the test.

    uv run python -m unittest tests.test_platform_sync -v
"""

import os
import tempfile
import time
import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="sync-tests-"))  # never the real library

import httpx
from fastapi import HTTPException

from app.platforms import routes, store, sync, youtube


def video(vid, title="T", privacy="public", views=0, **status):
    return {"id": vid, "snippet": {"title": title, "publishedAt": "2026-12-10T10:00:00Z", "thumbnails": {}},
            "status": {"privacyStatus": privacy, "uploadStatus": "processed", **status},
            "statistics": {"viewCount": str(views), "likeCount": "1"}, "contentDetails": {"duration": "PT1M5S"}}


class FakeYouTube:
    """The reads a sync makes, over a list of videos and playlists."""

    def __init__(self, videos=()):
        self.videos = {v["id"]: v for v in videos}
        self.playlists = {}  # id -> (title, privacy, [video ids])
        self.channel = True
        self.no_playlist = False
        self.fail = None  # (path, status, reason) or "offline"
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.rsplit("/", 1)[-1]
        assert request.method == "GET", f"a sync must only read, not {request.method} {path}"
        q = request.url.params
        self.calls.append(path)
        if self.fail == "offline":
            raise httpx.ConnectError("no internet")
        if self.fail and self.fail[0] == path:
            return httpx.Response(self.fail[1], json={"error": {"message": "x", "errors": [{"reason": self.fail[2]}]}})
        if path == "channels":
            return httpx.Response(200, json={"items": [{
                "id": q["id"], "snippet": {"title": "My channel", "customUrl": "@mine"},
                "statistics": {"subscriberCount": "12", "videoCount": str(len(self.videos)), "viewCount": "900"},
                "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}] if self.channel else []})
        if path == "playlists":
            assert q["mine"] == "true"  # only then YouTube includes the private ones
            ids, at = list(self.playlists), int(q.get("pageToken") or 0)
            data = {"items": [{"id": i, "snippet": {"title": t}, "status": {"privacyStatus": p},
                               "contentDetails": {"itemCount": len(vids)}}
                              for i in ids[at:at + 50] for t, p, vids in [self.playlists[i]]]}
            if at + 50 < len(ids):
                data["nextPageToken"] = str(at + 50)
            return httpx.Response(200, json=data)
        if path == "playlistItems" and q["playlistId"] != "UU1":
            ids, at = self.playlists[q["playlistId"]][2], int(q.get("pageToken") or 0)
            data = {"items": [{"snippet": {"title": f"Title {i}", "videoOwnerChannelTitle": "Someone"},
                               "contentDetails": {"videoId": i}} for i in ids[at:at + 50]]}
            if at + 50 < len(ids):
                data["nextPageToken"] = str(at + 50)
            return httpx.Response(200, json=data)
        if path == "playlistItems":
            if self.no_playlist:
                return httpx.Response(404, json={"error": {"errors": [{"reason": "playlistNotFound"}]}})
            ids, at = list(self.videos), int(q.get("pageToken") or 0)
            data = {"items": [{"contentDetails": {"videoId": i}} for i in ids[at:at + 50]],
                    "pageInfo": {"totalResults": len(ids)}}
            if at + 50 < len(ids):
                data["nextPageToken"] = str(at + 50)
            return httpx.Response(200, json=data)
        if path == "videos":
            ids = q["id"].split(",")
            assert len(ids) <= 50
            return httpx.Response(200, json={"items": [self.videos[i] for i in ids if i in self.videos]})
        raise AssertionError(path)


class SyncTest(unittest.TestCase):
    def setUp(self):
        store.init()
        with store.connect() as c:
            for t in ("videos", "playlists", "syncs", "uploads", "accounts"):
                c.execute(f"DELETE FROM {t}")
        self.pk = store.save_account("youtube", {"account_id": "UC" + "a" * 22, "handle": "@mine", "followers": 10,
                                                 "uploads_list": "UU1"})
        self.yt = FakeYouTube()
        for p in (mock.patch.object(youtube, "transport", httpx.MockTransport(self.yt)),
                  mock.patch.object(youtube, "access_token", lambda *a, **k: "token")):
            p.start()
            self.addCleanup(p.stop)

    def sent(self, vid, title="T", privacy="private", hours_ago=24.0, publish_at=None, **more) -> int:
        up = store.add_upload(self.pk, {"file_path": "/x.mp4", "file_name": "x.mp4", "file_size": 1, "title": title,
                                        "privacy": privacy, "publish_at": publish_at, **more})
        store.update_upload(up, status="done", video_id=vid, finished_at=time.time() - hours_ago * 3600)
        return up

    def sync(self) -> dict:
        sync.SyncRunner().run(self.pk)
        return store.syncs(self.pk, 1)[0]

    def changes(self) -> list[tuple]:
        s = self.sync()
        self.assertIsNone(s["error"])
        return [(c["kind"], c["video_id"], c.get("from"), c.get("to")) for c in s["result"]["changes"]]

    def library(self) -> dict[str, dict]:
        return {v["id"]: v for v in routes.library(self.pk)["items"]}

    def put(self, *videos):
        self.yt.videos = {v["id"]: v for v in videos}

    # ---------- reading ----------

    def test_first_sync_reads_channel_and_videos(self):
        self.put(video("a", "One", views=7), video("b", "Two", "unlisted"))
        s = self.sync()
        self.assertEqual((s["error"], s["calls"], s["result"]["videos"], s["result"]["changes"]), (None, 4, 2, []))
        self.assertEqual(s["result"]["followers"], 2)
        a = store.get_account(self.pk)
        self.assertEqual((a["title"], a["followers"], a["video_count"], a["views"]), ("My channel", 12, 2, 900))
        lib = self.library()
        self.assertEqual((lib["a"]["state"], lib["a"]["views"], lib["a"]["duration"]), ("public", 7, 65))
        self.assertEqual(lib["b"]["state"], "unlisted")

    def test_reads_every_page_with_few_calls(self):
        self.put(*(video(f"v{i}") for i in range(120)))
        s = self.sync()
        self.assertEqual(s["result"]["videos"], 120)
        self.assertEqual(self.yt.calls, ["channels"] + ["playlistItems"] * 3 + ["videos"] * 3 + ["playlists"])
        self.assertEqual(s["calls"], 8)

    def test_channel_without_videos(self):
        self.yt.no_playlist = True
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.library(), {})

    # ---------- playlists ----------

    def test_playlists_with_their_videos_in_order(self):
        self.put(video("a"))
        self.assertIsNone(routes.library(self.pk)["playlists"])  # never read
        self.sync()
        self.assertEqual(routes.library(self.pk)["playlists"], [])  # read: there are none
        self.yt.playlists = {"PL1": ("Duas", "public", ["b", "a"]), "PL2": ("Empty", "private", [])}
        self.yt.calls.clear()
        self.sync()
        self.assertEqual(self.yt.calls.count("playlistItems"), 2)  # the uploads and PL1: nothing to read in an empty one
        one, two = routes.library(self.pk)["playlists"]
        self.assertEqual((one["title"], one["privacy"], [v["id"] for v in one["items"]], one["items"][0]["channel"]),
                         ("Duas", "public", ["b", "a"], "Someone"))
        self.assertEqual(one["url"], "https://www.youtube.com/playlist?list=PL1")
        self.assertEqual((two["title"], two["items"]), ("Empty", []))
        store.forget_videos(self.pk)
        self.assertIsNone(store.playlists(self.pk))

    def test_reads_every_page_of_playlists(self):
        self.yt.playlists = {f"PL{i}": (f"P{i}", "public", []) for i in range(60)}
        self.yt.playlists["PL0"] = ("Long", "public", [f"v{i}" for i in range(70)])
        self.sync()
        lists = store.playlists(self.pk)
        self.assertEqual((len(lists), len(lists[0]["items"])), (60, 70))

    def test_playlist_changes(self):
        self.yt.playlists = {"PL1": ("Duas", "public", ["a"]), "PL2": ("Old", "public", ["a"]), "PL4": ("Gone", "public", [])}
        self.assertEqual(self.sync()["result"]["changes"], [])  # the first time nothing is news
        self.yt.playlists = {"PL1": ("Duas", "public", ["b", "c"]), "PL2": ("New", "private", ["a"]), "PL3": ("Extra", "public", ["a"])}
        got = [(c["kind"], c["playlist_id"]) for c in self.sync()["result"]["changes"]]
        self.assertEqual(got, [("playlist_videos", "PL1"), ("playlist_title", "PL2"), ("playlist_state", "PL2"),
                               ("playlist_new", "PL3"), ("playlist_removed", "PL4")])
        self.assertEqual(self.sync()["result"]["changes"], [])

    def test_failure_in_playlists_keeps_the_last_copy(self):
        self.yt.playlists = {"PL1": ("Duas", "public", ["a"])}
        self.sync()
        self.yt.fail = ("playlists", 403, "quotaExceeded")
        self.put(video("new"))
        self.assertEqual(self.sync()["error_kind"], "quota")
        self.assertEqual([p["title"] for p in store.playlists(self.pk)], ["Duas"])
        self.assertEqual(self.library(), {})

    # ---------- what changed ----------

    def test_changes_since_last_sync(self):
        self.put(video("a", "One", "private", 5), video("b", "Two", views=10), video("c", "Three"))
        self.sync()
        self.put(video("a", "One", "public", 8), video("b", "Two, better", views=30), video("d", "Four"))
        self.assertEqual(sorted(self.changes()), [
            ("new", "d", None, "public"), ("removed", "c", "public", None), ("state", "a", "private", "public"),
            ("title", "b", "Two", "Two, better")])
        self.assertEqual(store.syncs(self.pk, 1)[0]["result"]["views_gained"], 23)
        self.assertNotIn("c", self.library())  # not uploaded from here: nothing to keep
        self.assertEqual(self.changes(), [])  # the same again is no news

    def test_first_sync_compares_uploads_with_what_was_sent(self):
        self.sent("a", "Sent", "private")
        self.sent("b", "Same", "private")
        self.put(video("a", "Sent", "public"), video("b", "Same", "private"), video("z", "Older"))
        self.assertEqual(self.changes(), [("state", "a", "private", "public")])

    def test_upload_removed_on_youtube_is_kept_and_marked(self):
        self.sent("a")
        self.assertEqual(self.changes(), [("removed", "a", "private", None)])
        self.assertEqual(self.library()["a"]["state"], "removed")
        self.assertEqual(self.changes(), [])  # said once
        self.put(video("a", privacy="private"))
        self.assertEqual(self.changes(), [("state", "a", "removed", "private")])

    def test_just_uploaded_video_is_not_called_removed(self):
        self.sent("a", hours_ago=0.01)
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.library(), {})

    def test_hidden_upload_still_counts_as_sent_from_here(self):
        store.delete_upload(self.sent("a"))  # taken off the list
        self.put(video("a", privacy="private"))
        self.assertEqual(self.changes(), [])

    def test_scheduled_then_public_or_late(self):
        past, future = time.time() - 3600, time.time() + 86400
        self.sent("late", publish_at=past)
        self.sent("out", publish_at=past)
        self.sent("next", publish_at=future)
        iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(future))
        self.put(video("late", privacy="private"), video("out"), video("next", privacy="private", publishAt=iso))
        self.assertEqual(sorted(self.changes()), [("state", "late", "scheduled", "private"),
                                                  ("state", "out", "scheduled", "public")])
        lib = self.library()
        self.assertEqual({k: (v["state"], v["late"]) for k, v in lib.items()},
                         {"late": ("private", True), "out": ("public", False), "next": ("scheduled", False)})
        self.put(video("late"), video("out"), video("next", privacy="private", publishAt="2030-01-01T00:00:00Z"))
        self.assertIn(("schedule", "next", None, "2030-01-01T00:00:00Z"), self.changes())

    def test_states(self):
        for status, want in (({"uploadStatus": "uploaded"}, "processing"), ({"uploadStatus": "rejected"}, "rejected"),
                             ({"uploadStatus": "failed"}, "rejected"), ({"privacyStatus": "unlisted"}, "unlisted"),
                             ({"privacyStatus": "private", "publishAt": "2030-01-01T00:00:00Z"}, "scheduled")):
            self.assertEqual(sync.state_of(youtube._video_info(video("a", **status))), want)
        info = youtube._video_info(video("a", uploadStatus="rejected", rejectionReason="duplicate"))
        self.assertEqual(info["problem"], "duplicate")

    def test_durations(self):
        for iso, want in (("PT15M51S", 951), ("PT1H", 3600), ("P1DT2S", 86402), ("P0D", None), (None, None), ("x", None)):
            self.assertEqual(youtube._seconds(iso), want)

    # ---------- when it doesn't work ----------

    def test_failed_sync_changes_nothing_and_says_why(self):
        self.sent("a")
        self.put(video("a", privacy="private"), video("b"))
        self.sync()
        good = store.synced_at(self.pk)
        before = self.library()
        self.put()
        for fail, kind, words in ((("videos", 403, "quotaExceeded"), "quota", "quota is used up"),
                                  (("playlistItems", 500, "backendError"), "other", "YouTube said"),
                                  (("channels", 401, "authError"), "sign_in", "Connect again"),
                                  ("offline", "offline", "internet")):
            self.yt.fail = fail
            s = self.sync()
            self.assertEqual(s["error_kind"], kind)
            self.assertIn(words, s["error"])
        self.assertEqual(self.library(), before)
        self.assertEqual(store.synced_at(self.pk), good)

    def test_closed_channel_doesnt_mark_videos_removed(self):
        self.put(video("a"))
        self.sync()
        self.yt.channel = False
        self.assertIn("doesn't have this channel", self.sync()["error"])
        self.assertEqual(self.library()["a"]["state"], "public")

    def test_last_good_sync_survives_many_failures(self):
        self.sync()
        good = store.synced_at(self.pk)
        self.yt.fail = "offline"
        for _ in range(store.KEEP_SYNCS + 5):
            self.sync()
        self.assertEqual(store.synced_at(self.pk), good)

    def test_disconnected_meanwhile_saves_nothing(self):
        self.put(video("a"))
        real = youtube.videos

        def then_disconnect(*a):
            store.set_account_status(self.pk, "disconnected")
            return real(*a)
        with mock.patch.object(youtube, "videos", then_disconnect):
            sync.SyncRunner().run(self.pk)
        self.assertEqual((store.videos(self.pk), store.syncs(self.pk)), ([], []))

    # ---------- the runner and the page's calls ----------

    def test_start_runs_in_the_background_once(self):
        self.put(video("a"))
        with mock.patch.object(routes, "syncer", sync.SyncRunner()):
            routes.start_sync(self.pk)
            routes.start_sync(self.pk)
            for _ in range(200):
                s = routes.sync_status(self.pk)
                if not s["running"]:
                    break
                time.sleep(0.02)
        self.assertIsNone(s["running"])
        self.assertIsNotNone(s["synced_at"])
        self.assertGreaterEqual(len(s["history"]), 1)

    def test_expired_sign_in_is_refused(self):
        store.set_account_status(self.pk, "expired", "Sign in again")
        for call in (lambda: routes.start_sync(self.pk), routes.start_sync_all):
            with self.assertRaises(HTTPException) as e:
                call()
            self.assertEqual(e.exception.status_code, 409)

    def test_scheduled_list_follows_youtube(self):
        soon = time.time() + 7200
        self.sent("moved", publish_at=soon)
        self.sent("gone", publish_at=soon)
        self.put(video("moved", "Moved", "private", publishAt="2030-01-01T00:00:00Z"),
                 video("studio", "From Studio", "private", publishAt="2030-02-01T00:00:00Z"))
        self.sync()
        items = routes.scheduled(self.pk)["items"]
        self.assertEqual([(i["title"], i["publish_at"]) for i in items],
                         [("Moved", sync.timestamp("2030-01-01T00:00:00Z")),
                          ("From Studio", sync.timestamp("2030-02-01T00:00:00Z"))])
        self.assertEqual([(i["video_id"], i["state"]) for i in items], [("moved", "scheduled"), ("studio", "scheduled")])

    def test_planner_works_around_the_channels_scheduled_shorts(self):
        soon = time.time() + 2 * 86400
        self.sent("a", publish_at=soon)
        self.put(video("a", "A", "private", publishAt=datetime.fromtimestamp(soon, ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.sync()
        free = routes.upload_plan("UTC", per_day=1)
        around = routes.upload_plan("UTC", per_day=1, account=self.pk)
        day = datetime.fromtimestamp(soon, ZoneInfo("UTC")).date().isoformat()
        slots = lambda p: next(d["slots"] for d in p["days"] if d["date"] == day)  # noqa: E731
        self.assertEqual(len(slots(free)), 1)
        self.assertEqual(slots(around), [])  # its one upload is the scheduled one
        self.assertEqual(len(slots(routes.upload_plan("UTC", per_day=1, account=999999))), 1)  # no such channel
        mine = routes.upload_plan("UTC", times="08:00,21:30", account=self.pk)
        self.assertEqual([x["time"] for x in slots(mine)], ["8:00 AM", "9:30 PM"])
        with self.assertRaises(HTTPException) as e:
            routes.upload_plan("UTC", times="8 o'clock")
        self.assertEqual(e.exception.status_code, 400)

    def test_scheduled_list_says_how_each_stands(self):
        past, soon = time.time() - 3600, time.time() + 7200
        self.sent("live", publish_at=past)
        self.sent("stuck", publish_at=past)
        self.put(video("live", "Live", "public"), video("stuck", "Stuck", "private"))
        self.sync()
        self.sent("new", publish_at=soon)  # not synced since it was sent
        failed = store.add_upload(self.pk, {"file_path": "/x.mp4", "file_name": "x.mp4", "file_size": 1, "title": "Failed",
                                            "privacy": "private", "publish_at": soon + 60})
        store.update_upload(failed, status="failed", error="No internet")
        got = {i["title"]: (i["state"], i["video_id"]) for i in routes.scheduled(self.pk)["items"]}
        self.assertEqual(got["Live"], ("public", "live"))
        self.assertEqual(got["Stuck"], ("late", "stuck"))
        self.assertEqual(got["Failed"], ("failed", None))
        self.assertEqual(got["T"], ("scheduled", None))

    def test_map_shows_the_real_state(self):
        self.sent("a", privacy="private", project_id=5)
        self.sent("b", privacy="private", project_id=5)
        self.put(video("a", privacy="public"))
        self.sync()
        with mock.patch.object(routes.reel_store, "MIGRATION_ERROR", None), \
                mock.patch.object(routes.reel_store, "list_projects", lambda: [{"id": 5, "name": "Reel"}]):
            reel = routes.reel_map()["reels"][0]
        self.assertEqual([(u["video_id"], u["state"]) for u in reel["uploads"]], [("a", "public")])
        self.assertEqual([u["video_id"] for u in reel["removed"]], ["b"])

    def test_map_says_when_a_reel_goes_public_and_its_views(self):
        soon = time.time() + 7200
        self.sent("a", project_id=5)
        self.sent("b", project_id=5)
        self.put(video("a", views=12), video("b", privacy="private", publishAt="2030-01-01T10:00:00Z"))
        self.sync()
        self.sent("new", project_id=5, publish_at=soon)  # not synced since it was sent
        with mock.patch.object(routes.reel_store, "MIGRATION_ERROR", None), \
                mock.patch.object(routes.reel_store, "list_projects", lambda: [{"id": 5, "name": "Reel"}]):
            ups = {u["video_id"]: u for u in routes.reel_map()["reels"][0]["uploads"]}
        self.assertEqual({k: (u["state"], u["publish_at"], u["views"]) for k, u in ups.items()},
                         {"a": ("public", None, 12), "b": ("scheduled", 1893492000.0, 0), "new": (None, soon, None)})


if __name__ == "__main__":
    unittest.main()
