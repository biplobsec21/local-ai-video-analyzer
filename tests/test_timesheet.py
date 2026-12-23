"""The Time Sheet: every video on every connected channel and Page, and the uploads from here no sync has found yet,
each at the time it went (or goes) public, with a status in one word. Read from this Mac's copy only.

    uv run python -m unittest tests.test_timesheet -v
"""

import os
import re
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="timesheet-tests-"))  # never the real library

from fastapi.testclient import TestClient

from app import main
from app.platforms import routes, store, timesheet

NOW = 1_800_000_000.0  # 15 Jan 2027
ISO = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))  # noqa: E731
PAGE_ID = "1234567890"


def video(pk, vid, **kw):
    row = {"account_id": pk, "id": vid, "title": vid, "privacy": "public", "published_at": ISO(NOW - 86400),
           "upload_status": "processed", "synced_at": NOW, **kw}
    with store.connect() as c:
        c.execute(f"INSERT INTO videos({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values()))


def synced(pk, at):
    with store.connect() as c:
        c.execute("INSERT INTO syncs(account_id, started_at, finished_at) VALUES(?,?,?)", (pk, at - 5, at))


def upload(pk, title, status="done", **kw):
    u = store.add_upload(pk, {"file_path": f"/{title}.mp4", "file_name": f"{title}.mp4", "file_size": 1, "title": title,
                              "privacy": kw.pop("privacy", "private"), "publish_at": kw.pop("publish_at", None)})
    store.update_upload(u, status=status, **kw)
    return u


class SheetTest(unittest.TestCase):
    def setUp(self):
        store.init()
        with store.connect() as c:
            for t in ("videos", "uploads", "syncs", "accounts"):
                c.execute(f"DELETE FROM {t}")
        self.yt = store.save_account("youtube", {"account_id": "UC" + "a" * 22, "handle": "@mine", "title": "Mine", "uploads_list": "UU1"})
        self.fb = store.save_account("facebook", {"account_id": PAGE_ID, "title": "Page"})
        self.gone = store.save_account("youtube", {"account_id": "UC" + "b" * 22, "title": "Gone", "uploads_list": "UU2"})
        with store.connect() as c:
            c.execute("UPDATE accounts SET status='disconnected' WHERE id=?", (self.gone,))

    def sheet(self):
        d = timesheet.sheet(NOW)
        return d, {i["key"]: i for i in d["items"]}

    def test_each_status_and_time(self):
        video(self.yt, "pub", published_at=ISO(NOW - 3600))
        video(self.yt, "sch", privacy="private", publish_at=ISO(NOW + 7200), published_at=ISO(NOW - 86400))
        video(self.yt, "late", privacy="private", publish_at=ISO(NOW - 7200))
        video(self.yt, "due", privacy="private", publish_at=ISO(NOW - 600))  # its time came after the last sync
        video(self.yt, "priv", privacy="private", published_at=ISO(NOW - 500))
        video(self.yt, "proc", privacy="private", publish_at=ISO(NOW + 600), upload_status="uploaded")
        video(self.yt, "gone", removed_at=NOW - 10)
        video(self.gone, "other")  # a channel that isn't connected any more
        synced(self.yt, NOW - 3600)
        d, by = self.sheet()
        st = {k.split(":")[1]: (i["status"], i["at"]) for k, i in by.items()}
        self.assertEqual(st, {"pub": ("published", NOW - 3600), "sch": ("scheduled", NOW + 7200), "late": ("late", NOW - 7200),
                              "due": ("due", NOW - 600),
                              "priv": ("private", NOW - 500), "proc": ("scheduled", NOW + 600)})
        self.assertEqual([i["at"] for i in d["items"]], sorted(i["at"] for i in d["items"]))
        self.assertEqual([a["id"] for a in d["accounts"]], [self.yt, self.fb])
        self.assertEqual(d["accounts"][0]["synced_at"], NOW - 3600)
        self.assertEqual(by[f"{self.yt}:sch"]["studio_url"], "https://studio.youtube.com/video/sch/edit")
        self.assertEqual(by[f"{self.yt}:pub"]["url"], "https://www.youtube.com/watch?v=pub")

    def test_uploads_no_sync_has_found(self):
        video(self.yt, "v1", privacy="private", publish_at=ISO(NOW + 9000))
        upload(self.yt, "synced", video_id="v1", publish_at=NOW + 3600, finished_at=NOW - 60)  # shown once: as the video
        upload(self.yt, "sent", video_id="v2", publish_at=NOW + 5000, finished_at=NOW - 60)
        upload(self.yt, "waiting", status="queued", publish_at=NOW + 8000)
        upload(self.yt, "broken", status="failed", error="quota", publish_at=NOW + 100)
        upload(self.yt, "stopped", status="canceled")
        _, by = self.sheet()
        rows = sorted((i["title"], i["status"], i["at"], i["video_id"]) for i in by.values())
        self.assertEqual(rows, [("broken", "failed", NOW + 100, None), ("sent", "scheduled", NOW + 5000, "v2"),
                                ("v1", "scheduled", NOW + 9000, "v1"), ("waiting", "queued", NOW + 8000, None)])
        sent = next(i for i in by.values() if i["title"] == "sent")
        self.assertEqual(sent["publish_at"], ISO(NOW + 5000))
        self.assertEqual(sent["file_name"], "sent.mp4")
        v1 = by[f"{self.yt}:v1"]
        self.assertEqual(v1["file_name"], "synced.mp4")  # the video knows the upload it came from

    def test_a_passed_time_is_late_only_once_a_sync_after_it_saw_it_private(self):
        video(self.yt, "v", privacy="private", publish_at=ISO(NOW - 3600))
        upload(self.yt, "sent", video_id="v9", publish_at=NOW - 3600, finished_at=NOW - 7200)  # no sync found it
        status = lambda: sorted((i["title"], i["status"]) for i in self.sheet()[1].values())  # noqa: E731
        self.assertEqual(status(), [("sent", "due"), ("v", "due")])  # never synced
        synced(self.yt, NOW - 3590)  # too soon after: YouTube may not have switched it yet
        self.assertEqual(status(), [("sent", "due"), ("v", "due")])
        synced(self.yt, NOW - 60)
        self.assertEqual(status(), [("sent", "late"), ("v", "late")])

    def test_facebook(self):
        video(self.fb, "r1", kind="reel", title=None, description="A reel\nwith two lines", url="https://www.facebook.com/reel/r1")
        video(self.fb, "r2", kind="reel", privacy="private", publish_at=ISO(NOW + 3600))
        _, by = self.sheet()
        r1, r2 = by[f"{self.fb}:r1"], by[f"{self.fb}:r2"]
        self.assertEqual((r1["title"], r1["status"], r1["url"]), ("A reel", "published", "https://www.facebook.com/reel/r1"))
        self.assertIn("published_posts", r1["studio_url"])
        self.assertEqual(r2["status"], "scheduled")
        self.assertEqual(r2["studio_url"], f"https://business.facebook.com/latest/edit_composer/?entry_point=biz_web_scheduled_posts&profile_id={PAGE_ID}&video_id={r2['video_id']}")

    def test_route(self):
        video(self.yt, "pub")
        d = TestClient(main.app).get("/api/platforms/timesheet").json()
        self.assertEqual([i["video_id"] for i in d["items"]], ["pub"])
        self.assertNotIn("email", d["accounts"][0])  # who signed in stays off the page


class Page(unittest.TestCase):
    """The page is in the menu, calls a real route, and imports only what exists."""
    ROOT = Path(__file__).resolve().parent.parent / "app" / "static"

    def test_page(self):
        self.assertEqual(TestClient(main.app).get("/time-sheet").status_code, 200)
        self.assertIn("id: 'time-sheet'", (self.ROOT / "tools" / "registry.js").read_text())
        js = (self.ROOT / "tools" / "time-sheet" / "time-sheet.js").read_text()
        have = {(m, re.sub(r"\{\w+\}", "{}", r.path)) for r in routes.router.routes for m in getattr(r, "methods", ())}
        self.assertIn(("GET", "/api/platforms/timesheet"), have)
        for p in re.findall(r"api\('([^']+)'\)", js) + re.findall(r"send\('([^']+)', 'POST'\)", js):
            self.assertTrue(any(r == "/api/platforms" + p for _, r in have), p)
        for names, mod in re.findall(r"import \{([^}]*)\} from '\.\./platforms/(\w+)\.js'", js):
            src = (self.ROOT / "tools" / "platforms" / f"{mod}.js").read_text()
            for name in (n.strip() for n in names.split(",") if n.strip()):
                self.assertRegex(src, rf"export (?:const|function|async function) {re.escape(name)}(?![\w$])", f"{mod}.js: {name}")


if __name__ == "__main__":
    unittest.main()
