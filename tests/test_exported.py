"""Exported Items: which videos are listed, what makes two files the same item, and which channel and playlists an item
is on. Real (tiny) files in a temporary folder; nothing reaches YouTube.

    uv run python -m unittest tests.test_exported -v
"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="exported-tests-"))  # never the real library

from fastapi import HTTPException

from app import media
from app.exported import items, routes, scanner, store
from app.platforms import store as platform_store


class ExportedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.out = self.root / "Export"
        self.out.mkdir()
        self.exports = []
        platform_store.init()
        store.init()
        with platform_store.connect() as c:
            for t in ("videos", "playlists", "syncs", "uploads", "accounts"):
                c.execute(f"DELETE FROM {t}")
        with store.connect() as c:
            c.execute("DELETE FROM folders")
            c.execute("DELETE FROM files")
        self.pk = self.channel("a", "Main")
        for p in (mock.patch.object(scanner, "export_folder", lambda: self.out),
                  mock.patch.object(scanner.reel_store, "MIGRATION_ERROR", None),
                  mock.patch.object(scanner.reel_store, "list_exports", lambda *a: (self.exports, len(self.exports))),
                  mock.patch.object(media, "probe", lambda p: {"duration_sec": 5.0, "width": 9, "height": 16})):
            p.start()
            self.addCleanup(p.stop)

    def channel(self, letter, title):
        return platform_store.save_account("youtube", {"account_id": "UC" + letter * 22, "title": title, "handle": "@" + letter})

    def file(self, path, content="x"):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return p

    def upload(self, path, video="v1", account=None, **fields):
        p = Path(path)
        up = platform_store.add_upload(account or self.pk, {
            "file_path": str(p), "file_name": p.name, "file_size": p.stat().st_size, "fingerprint": media.fingerprint(p),
            "title": "Sent", "privacy": "private", "publish_at": fields.pop("publish_at", None)})
        platform_store.update_upload(up, **{"status": "done", "video_id": video, "finished_at": time.time(), **fields})
        return up

    def synced(self, account, videos=(), lists=()):
        chan = {k: None for k in ("handle", "title", "thumbnail", "followers", "video_count", "views", "uploads_list")}
        found = [{"id": v, "title": f"On YouTube {v}", "privacy": "public", "upload_status": "processed"} for v in videos]
        platform_store.save_sync(account, {**chan, "title": "Main"}, found, [], set(),
                                 [{"id": i, "title": t, "items": [{"id": v} for v in vids]} for i, t, vids in lists],
                                 time.time(), 1, {"playlists": len(lists), "changes": []})

    def items(self):
        routes.runner.run()
        return {i["name"]: i for i in items.listing()["items"]}

    # ---------- what is listed ----------

    def test_finds_videos_in_folders_and_subfolders(self):
        self.file("Export/one.mp4", "1")
        self.file("Export/more/two.mov", "2")
        self.file("Export/notes.txt")
        self.file("Export/.hidden.mp4")
        self.file("Elsewhere/three.mp4", "3")
        self.assertEqual(set(self.items()), {"one", "two"})
        fs = {f["name"]: f for f in items.listing()["folders"]}
        self.assertEqual((fs["Export"]["root"], fs["more"]["parent"], fs["more"]["root"]), (True, str(self.out), False))

    def test_the_folder_of_an_upload_is_searched_but_not_a_wide_one(self):
        up = self.file("Shorts/up.mp4", "1")
        self.file("Shorts/next to it.mp4", "2")
        loose = self.file("Downloads/loose.mp4", "3")
        self.file("Downloads/holiday.mp4", "4")
        self.upload(up, "v1")
        self.upload(loose, "v2")
        with mock.patch.object(scanner, "WIDE", {self.root / "Downloads"}):
            self.assertEqual(set(self.items()), {"up", "next to it", "loose"})

    def test_add_and_remove_a_folder(self):
        self.file("Mine/a.mp4")
        with mock.patch.object(routes.runner, "start"):
            routes.add_folder(routes.FolderBody(path=str(self.root / "Mine")))
            self.assertEqual(set(self.items()), {"a"})
            routes.remove_folder(routes.FolderBody(path=str(self.root / "Mine")))
            self.assertEqual(self.items(), {})
            for bad, code in ((str(Path.home()), 400), ("/", 400), (str(self.root / "nope"), 404), ("relative", 404)):
                with self.assertRaises(HTTPException) as e:
                    routes.add_folder(routes.FolderBody(path=bad))
                self.assertEqual(e.exception.status_code, code)
        self.assertTrue((self.root / "Mine/a.mp4").exists())

    def test_removed_subfolder_stays_out(self):
        self.file("Export/a.mp4", "1")
        self.file("Export/old/b.mp4", "2")
        store.set_folder(str(self.out / "old"), hidden=True)
        self.assertEqual(set(self.items()), {"a"})
        self.file("Export/old/keep/c.mp4", "3")
        store.set_folder(str(self.out / "old/keep"), hidden=False)  # the nearest one decides
        self.assertEqual(set(self.items()), {"a", "c"})
        store.set_folder(str(self.out), hidden=False)  # adding the folder itself brings everything in it back
        self.assertEqual(set(self.items()), {"a", "b", "c"})
        store.set_folder(str(self.out), hidden=True)
        self.assertEqual(self.items(), {})

    def test_only_new_and_changed_files_are_read_again(self):
        f = self.file("Export/a.mp4", "1")
        self.items()
        with mock.patch.object(media, "fingerprint", side_effect=AssertionError("read again")):
            self.items()
        f.write_text("changed")
        f2 = self.file("Export/b.mp4", "2")
        before = store.files_of(media.fingerprint(f))
        self.items()
        self.assertEqual((before, len(store.files_of(media.fingerprint(f)))), ([], 1))
        f2.unlink()
        self.assertEqual(set(self.items()), {"a"})

    # ---------- the checksum ----------

    def test_copies_are_one_item(self):
        self.file("Export/a.mp4", "same")
        self.file("Export/copy/renamed.mp4", "same")
        got = list(self.items().values())
        self.assertEqual(len(got), 1)
        self.assertEqual({Path(f["folder"]).name for f in got[0]["files"]}, {"Export", "copy"})

    def test_moved_and_renamed_file_keeps_its_upload(self):
        f = self.file("Export/a.mp4", "1")
        self.upload(f)
        f.rename(self.out / "new name.mp4")
        got = self.items()
        self.assertEqual(set(got), {"new name"})
        self.assertEqual([u["state"] for u in got["new name"]["uploads"]], ["private"])

    def test_file_made_again_says_an_older_version_is_up(self):
        f = self.file("Export/a.mp4", "1")
        self.upload(f)
        f.write_text("a new version")
        a = self.items()["a"]
        self.assertEqual((a["uploads"], len(a["older"])), ([], 1))

    def test_deleted_file_is_still_listed_by_its_upload(self):
        f = self.file("Export/a.mp4", "1")
        self.upload(f)
        self.assertFalse(items.listing()["items"][0]["gone"])  # not read yet, but it is there
        f.unlink()
        a = self.items()["a"]
        self.assertTrue(a["gone"])
        self.assertEqual(len(a["uploads"]), 1)

    # ---------- channels and playlists ----------

    def test_channels_and_playlists_of_an_item(self):
        other = self.channel("b", "Second")
        f = self.file("Export/a.mp4", "1")
        self.file("Export/b.mp4", "2")
        self.upload(f, "v1")
        self.upload(f, "v2", other)
        self.synced(self.pk, ["v1"], [("PL1", "Duas", ["v1", "x"]), ("PL2", "Other", ["x"])])
        got = self.items()
        ups = {u["account_id"]: u for u in got["a"]["uploads"]}
        self.assertEqual((ups[self.pk]["state"], ups[self.pk]["title"]), ("public", "On YouTube v1"))
        self.assertEqual([p["title"] for p in ups[self.pk]["playlists"]], ["Duas"])
        self.assertIsNone(ups[other]["playlists"])  # never synced: not known
        self.assertEqual(got["b"]["uploads"], [])

    def test_canceled_uploads_dont_count_and_failed_ones_say_so(self):
        f = self.file("Export/a.mp4", "1")
        self.upload(f, None, status="canceled")
        self.upload(f, None, status="failed", error="No")
        self.assertEqual([(u["state"], u["error"]) for u in self.items()["a"]["uploads"]], [("failed", "No")])

    def test_another_export_of_the_same_reel_is_mentioned(self):
        one, two = self.file("Export/one.mp4", "1"), self.file("Export/two.mp4", "2")
        self.exports = [{"project_id": 7, "project_name": "Reel", "file_path": str(p), "fingerprint": media.fingerprint(p)}
                        for p in (one, two)]
        self.upload(one)
        got = self.items()
        self.assertEqual([s["name"] for s in got["two"]["siblings"]], ["one"])
        self.assertEqual((got["one"]["siblings"], got["one"]["reel"]["name"]), ([], "Reel"))

    def test_only_listed_files_are_served(self):
        f = self.file("Export/a.mp4", "1")
        self.file("Secret/b.mp4", "2")
        self.items()
        self.assertEqual(Path(routes.video(media.fingerprint(f)).path), f)
        for call in (lambda: routes.video("nope"), lambda: routes.picture("../x"),
                     lambda: routes.reveal(routes.RevealBody(path=str(self.root / "Secret/b.mp4")))):
            with self.assertRaises(HTTPException):
                call()


if __name__ == "__main__":
    unittest.main()
